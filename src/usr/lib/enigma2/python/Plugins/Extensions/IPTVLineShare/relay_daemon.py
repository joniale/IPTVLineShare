#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import base64
import collections
import http.server
import itertools
import json
import logging
import logging.handlers
import os
import re
import select
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from config_store import DEFAULT_CONFIG_FILE, DEFAULT_LOG_FILE, load_config

STOP_SREF = "1:0:0:0:0:0:0:0:0:0:"


def setup_logger(log_file=DEFAULT_LOG_FILE):
    logger = logging.getLogger("IPTVLineShare")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        fmt = logging.Formatter("[%(asctime)s] %(levelname)s: %(message)s", "%H:%M:%S")
        try:
            fh = logging.handlers.RotatingFileHandler(
                log_file, maxBytes=524288, backupCount=2, encoding="utf-8"
            )
            fh.setFormatter(fmt)
            logger.addHandler(fh)
        except Exception:
            pass
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        logger.addHandler(sh)
    return logger


LOG = setup_logger()


def unquote_iterative(value, max_passes=4):
    cur = value or ""
    for _ in range(max_passes):
        nxt = urllib.parse.unquote(cur)
        if nxt == cur:
            break
        cur = nxt
    return cur


class OpenWebifClient:
    """Lightweight OpenWebif client with fast TCP probe and offline cache."""

    def __init__(self):
        self._offline_until = {}
        self._lock = threading.Lock()

    def is_reachable(self, ip, port=80):
        if not ip:
            return False
        now = time.time()
        with self._lock:
            if now < self._offline_until.get(ip, 0.0):
                return False
        try:
            s = socket.create_connection((ip, int(port)), timeout=0.3)
            s.close()
            return True
        except Exception:
            with self._lock:
                self._offline_until[ip] = time.time() + 20.0
            return False

    def request(self, ip, path, port=80, user="", password="", timeout=2.5):
        if ip not in ("127.0.0.1", "localhost") and not self.is_reachable(ip, port):
            return None
        url = f"http://{ip}:{int(port)}{path}"
        req = urllib.request.Request(url)
        if user:
            token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
            req.add_header("Authorization", f"Basic {token}")
        try:
            return urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore")
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as e:
            LOG.warning("OpenWebif request failed %s%s: %s", ip, path, e)
            if ip not in ("127.0.0.1", "localhost") and not self.is_reachable(ip, port):
                with self._lock:
                    self._offline_until[ip] = time.time() + 15.0
            return None

    def get_state(self, ip, relay_port=8888, port=80, user="", password=""):
        ps = self.request(ip, "/web/powerstate", port, user, password)
        if not ps:
            return "offline", None
        m_st = re.search(r"<e2instandby>(.*?)</e2instandby>", ps, re.I | re.S)
        if m_st and m_st.group(1).strip().lower() == "true":
            return "standby", None

        cur = self.request(ip, "/web/getcurrent", port, user, password)
        if not cur:
            return "none", None
        m_ref = re.search(r"<e2servicereference>(.*?)</e2servicereference>", cur, re.S)
        if not m_ref:
            return "none", None

        raw_sref = m_ref.group(1).strip().replace("&amp;", "&")
        if not raw_sref:
            return "none", None
        decoded_sref = unquote_iterative(raw_sref)

        if f":{relay_port}/mirror.ts" in decoded_sref:
            return "mirror", raw_sref
        m_live = re.search(rf":{relay_port}/live/(\d+)", decoded_sref)
        if m_live:
            return "iptv", m_live.group(1)
        if decoded_sref.startswith("1:0:") and "http" not in decoded_sref.lower():
            return "sat", raw_sref
        return "none", raw_sref

    def zap(self, ip, sref, port=80, user="", password="", force_stop_first=False):
        if force_stop_first:
            self.request(
                ip,
                f"/web/zap?sRef={urllib.parse.quote(STOP_SREF, safe='')}",
                port, user, password, timeout=12.0
            )
            time.sleep(0.5)
        encoded = urllib.parse.quote(sref, safe="")
        return self.request(ip, f"/web/zap?sRef={encoded}", port, user, password, timeout=12.0)


class StreamManager:
    def __init__(self, config_path=DEFAULT_CONFIG_FILE):
        self.config_path = config_path
        self.cfg = load_config(config_path)
        self.owif = OpenWebifClient()
        self.cond = threading.Condition()
        self.switch_lock = threading.Lock()
        self._zapping_lock = threading.Lock()
        self._zapping_slaves = set()
        self.current_id = None
        self.last_master_sat_ref = None
        self.proc = None
        self.upstream_resp = None
        self.generation = 0
        self.clients = {}
        self.active_sat_mirrors = {}
        self.recent_mirror_ips = {}
        self.id_gen = itertools.count(1)
        self.ring_buffer = collections.deque(maxlen=32)
        self.stop_timer = None
        self.zap_guard_target = None
        self.zap_guard_until = 0.0
        self.master_zap_old_id = None
        self.master_zap_until = 0.0
        self.channel_map = {}
        self.bytes_total = 0
        self.last_chunk_ts = 0.0
        self.load_map()

    def reload(self):
        with self.cond:
            self.cfg = load_config(self.config_path)
            self.load_map()
        LOG.info("Configuration and channel map reloaded.")

    def load_map(self):
        map_file = self.cfg.get("channel_map_file", "")
        paths = [map_file, "/etc/enigma2/iptv_sync_map.json"]
        for p in paths:
            if p and os.path.exists(p):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        self.channel_map = json.load(f)
                    LOG.info("Loaded channel map from %s (%d channels)", p, len(self.channel_map))
                    return
                except Exception as e:
                    LOG.error("Failed reading channel map %s: %s", p, e)

    def build_mirror_sref(self):
        ip = self.cfg.get("master_lan_ip", "127.0.0.1")
        port = int(self.cfg.get("port", 8888))
        name = self.cfg.get("mirror_channel_name", "MIRROR LIVING ROOM (Master)")
        return f"4097:0:1:0:9999:9999:0:0:0:0:http%3A//{ip}%3A{port}/mirror.ts:{name}"

    def _mark_mirror_disconnected_locked(self, client_ip):
        if client_ip:
            self.recent_mirror_ips[client_ip] = time.monotonic()

    def _snapshot_mirror_ips_locked(self, max_age=20.0):
        now = time.monotonic()
        ips = {c["ip"] for c in self.clients.values() if c.get("is_mirror")}
        ips.update(self.active_sat_mirrors.values())
        for ip, ts in list(self.recent_mirror_ips.items()):
            if now - ts <= max_age:
                ips.add(ip)
            else:
                self.recent_mirror_ips.pop(ip, None)
        return ips

    def _is_upstream_alive_locked(self):
        if self.proc is not None and self.proc.poll() is None:
            return True
        if self.upstream_resp is not None:
            return True
        return False

    def _stop_upstream_locked(self):
        for c in self.clients.values():
            if c.get("is_mirror"):
                self._mark_mirror_disconnected_locked(c.get("ip"))
        if self.proc:
            proc = self.proc
            self.proc = None
            try:
                if hasattr(os, "killpg"):
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                else:
                    proc.kill()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if self.upstream_resp:
            resp = self.upstream_resp
            self.upstream_resp = None
            try:
                resp.close()
            except Exception:
                pass
        self.ring_buffer.clear()

    def _kill_proc(self):
        with self.cond:
            self.generation += 1
            self._stop_upstream_locked()

    def _resolve_upstream_url(self, stream_id):
        info = self.channel_map.get(str(stream_id), {})
        if isinstance(info, dict) and info.get("url"):
            url = info["url"]
            if self.cfg.get("prefer_ts_upstream", True) or self.cfg.get("upstream_mode") == "direct_http":
                url = re.sub(r"\.m3u8(\?.*)?$", r".ts\1", url)
            return url
        return None

    def _stderr_reader_loop(self, proc, stream_id):
        try:
            for raw_line in iter(proc.stderr.readline, b""):
                line = raw_line.decode("utf-8", "replace").strip()
                if line:
                    LOG.warning("ffmpeg [%s]: %s", stream_id, line)
        except Exception:
            pass
        finally:
            try:
                proc.stderr.close()
            except Exception:
                pass

    def _start_stream_upstream(self, stream_id, my_gen):
        url = self._resolve_upstream_url(stream_id)
        if not url:
            LOG.error("Channel %s not found in channel_map.json", stream_id)
            return False

        mode = self.cfg.get("upstream_mode", "ffmpeg")
        if mode == "direct_http":
            return self._start_direct_http(stream_id, url, my_gen)
        return self._start_ffmpeg_proc(stream_id, url, my_gen)

    def _start_direct_http(self, stream_id, url, my_gen):
        watchdog = float(self.cfg.get("watchdog_sec", 18))
        LOG.info("Opening direct HTTP upstream for channel %s (%s)", stream_id, url.rsplit("/", 1)[-1])
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Lavf/62.12.102"})
            resp = urllib.request.urlopen(req, timeout=watchdog)
        except Exception as e:
            LOG.error("Failed opening direct HTTP stream %s: %s", stream_id, e)
            return False

        with self.cond:
            if self.generation != my_gen:
                try:
                    resp.close()
                except Exception:
                    pass
                return False
            self.upstream_resp = resp
            self.last_chunk_ts = time.time()

        threading.Thread(
            target=self._http_reader_loop, args=(resp, stream_id, my_gen), daemon=True
        ).start()
        return True

    def _http_reader_loop(self, resp, stream_id, my_gen):
        try:
            while True:
                chunk = resp.read(32768)
                if not chunk:
                    LOG.warning("Direct HTTP upstream EOF on channel %s", stream_id)
                    break
                with self.cond:
                    if self.generation != my_gen or self.upstream_resp is not resp:
                        break
                    self.bytes_total += len(chunk)
                    self.last_chunk_ts = time.time()
                    self.ring_buffer.append(chunk)
                    for cinfo in list(self.clients.values()):
                        q = cinfo["queue"]
                        q.append(chunk)
                        if len(q) > 256:
                            q.popleft()
                    self.cond.notify_all()
        except Exception as e:
            with self.cond:
                active = (self.generation == my_gen and self.upstream_resp is resp)
            if active:
                LOG.warning("Direct HTTP reader error on channel %s: %s", stream_id, e)
        finally:
            with self.cond:
                if self.generation == my_gen and self.upstream_resp is resp:
                    LOG.info("Cleaning up dead HTTP stream for channel %s", stream_id)
                    self._stop_upstream_locked()
                    self.current_id = None
                    self.clients.clear()
                    self.cond.notify_all()

    def _start_ffmpeg_proc(self, stream_id, url, my_gen):
        audio = self.cfg.get("audio_codec", "copy")
        rw_us = str(int(self.cfg.get("watchdog_sec", 18)) * 1000000)
        LOG.info("Opening single upstream connection for channel %s (%s)", stream_id, url.rsplit("/", 1)[-1])
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "warning",
            "-rw_timeout", rw_us,
            "-reconnect", "1", "-reconnect_streamed", "1",
            "-reconnect_on_network_error", "1",
            "-reconnect_delay_max", "2",
            "-fflags", "+genpts+discardcorrupt",
            "-probesize", "2000000", "-analyzeduration", "2500000",
            "-i", url,
            "-map", "0:v:0", "-map", "0:a:0?",
            "-c:v", "copy", "-c:a", audio,
            "-f", "mpegts", "pipe:1",
        ]
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                start_new_session=True,
            )
        except Exception as e:
            LOG.error("Failed launching ffmpeg: %s", e)
            return False

        with self.cond:
            if self.generation != my_gen:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except Exception:
                    pass
                return False
            self.proc = proc
            self.last_chunk_ts = time.time()

        threading.Thread(
            target=self._stderr_reader_loop, args=(proc, stream_id), daemon=True
        ).start()
        threading.Thread(
            target=self._reader_loop, args=(proc, stream_id, my_gen), daemon=True
        ).start()
        return True

    def _reader_loop(self, proc, stream_id, my_gen):
        watchdog = float(self.cfg.get("watchdog_sec", 18))
        try:
            while True:
                if os.name != "nt":
                    ready, _, _ = select.select([proc.stdout], [], [], watchdog)
                    if not ready:
                        LOG.warning("Watchdog triggered: no data for %ss on channel %s", watchdog, stream_id)
                        break
                chunk = proc.stdout.read(32768)
                if not chunk:
                    break

                with self.cond:
                    if self.generation != my_gen or self.proc is not proc:
                        break
                    self.bytes_total += len(chunk)
                    self.last_chunk_ts = time.time()
                    self.ring_buffer.append(chunk)
                    for cinfo in list(self.clients.values()):
                        q = cinfo["queue"]
                        q.append(chunk)
                        if len(q) > 256:
                            q.popleft()
                    self.cond.notify_all()
        except Exception as e:
            LOG.error("Reader loop exception: %s", e)
        finally:
            rc = proc.poll()
            with self.cond:
                if self.generation == my_gen and self.proc is proc:
                    LOG.info("Cleaning up dead stream for channel %s (ffmpeg rc=%s)", stream_id, rc)
                    self._stop_upstream_locked()
                    self.current_id = None
                    self.clients.clear()
                    self.cond.notify_all()

    def _is_master_ip(self, ip):
        return ip in ("127.0.0.1", "::1", self.cfg.get("master_lan_ip"))

    def _find_slave_by_ip(self, ip):
        for idx, sl in enumerate(self.cfg.get("slaves", [])):
            if sl.get("enabled") and sl.get("ip") == ip:
                return idx, sl
        return None, None

    def _can_requester_change_channel(self, client_ip, is_mirror):
        if is_mirror or self._is_master_ip(client_ip):
            return True, "master"
        idx, slave = self._find_slave_by_ip(client_ip)
        policy = self.cfg.get("sync_policy", "bidirectional")
        if policy == "master_only":
            return False, f"slave_{idx}"
        if slave and not slave.get("allow_zap_master", False):
            return False, f"slave_{idx}"
        if policy == "slave_when_standby":
            m_state, _ = self.owif.get_state(
                "127.0.0.1",
                relay_port=int(self.cfg.get("port", 8888)),
                port=int(self.cfg.get("master_owif_port", 80)),
                user=self.cfg.get("master_owif_user", ""),
                password=self.cfg.get("master_owif_pass", ""),
            )
            if m_state in ("iptv", "sat"):
                return False, f"slave_{idx}"
        return True, (slave.get("name") if slave else client_ip)

    def _zap_master_to_channel(self, origin_ip, new_stream_id):
        relay_port = int(self.cfg.get("port", 8888))
        info = self.channel_map.get(str(new_stream_id), {})
        m_port = int(self.cfg.get("master_owif_port", 80))
        m_user = self.cfg.get("master_owif_user", "")
        m_pass = self.cfg.get("master_owif_pass", "")
        m_state, m_val = self.owif.get_state("127.0.0.1", relay_port, m_port, m_user, m_pass)
        solo_sref = info.get("solo")
        if m_state == "iptv" and str(m_val) != str(new_stream_id) and solo_sref:
            LOG.info("Slave %s triggered zap -> syncing Master to %s (was %s)", origin_ip, new_stream_id, m_val)
            res = self.owif.zap("127.0.0.1", solo_sref, m_port, m_user, m_pass)
            LOG.info("Master OpenWebif zap response: %s", "OK" if res and "True" in res else (res or "None"))
            return True
        return False

    def _rezap_mirror_slave(self, sl, mirror_sref, reason_label):
        sip = sl.get("ip", "").strip()
        with self._zapping_lock:
            if sip in self._zapping_slaves:
                LOG.info("Mirror re-zap already in progress for %s; skipping duplicate STOP", sl.get("name"))
                return
            self._zapping_slaves.add(sip)
        try:
            sport = int(sl.get("owif_port", 80))
            suser = sl.get("owif_user", "")
            spass = sl.get("owif_pass", "")
            LOG.info("Re-zapping Mirror on %s (%s)", sl.get("name"), reason_label)
            res = self.owif.zap(sip, mirror_sref, sport, suser, spass, force_stop_first=True)
            LOG.info("Mirror re-zap response on %s: %s", sl.get("name"), "OK" if res and "True" in res else (res or "FAILED"))
        finally:
            with self._zapping_lock:
                self._zapping_slaves.discard(sip)

    def _sync_slaves_async(self, origin_ip, new_stream_id, active_mirror_ips=None):
        relay_port = int(self.cfg.get("port", 8888))
        info = self.channel_map.get(str(new_stream_id), {})
        mirror_sref = self.build_mirror_sref()
        active_mirror_ips = active_mirror_ips or set()

        for sl in self.cfg.get("slaves", []):
            if not sl.get("enabled") or sl.get("type") != "enigma2":
                continue
            sip = sl.get("ip", "").strip()
            if not sip or sip == origin_ip:
                continue
            sport = int(sl.get("owif_port", 80))
            suser = sl.get("owif_user", "")
            spass = sl.get("owif_pass", "")
            st, val = self.owif.get_state(sip, relay_port, sport, suser, spass)
            if st == "mirror" or (st == "none" and sip in active_mirror_ips):
                threading.Thread(
                    target=self._rezap_mirror_slave,
                    args=(sl, mirror_sref, f"channel {new_stream_id}"),
                    daemon=True,
                ).start()
            elif st == "iptv" and str(val) != str(new_stream_id):
                target_sref = self._make_slave_sref(new_stream_id, info)
                if target_sref:
                    LOG.info("Syncing %s to channel %s", sl.get("name"), new_stream_id)
                    self.owif.zap(sip, target_sref, sport, suser, spass)

    def _make_slave_sref(self, stream_id, info):
        ip = self.cfg.get("master_lan_ip", "127.0.0.1")
        port = int(self.cfg.get("port", 8888))
        name = info.get("name") or f"Channel {stream_id}"
        if info.get("duo"):
            return re.sub(
                r"http(?:%3A|:)//[^/:%]+(?:%3A|:)\d+",
                f"http%3A//{ip}%3A{port}",
                info["duo"],
                flags=re.I,
            )
        return f"4097:0:1:0:0:{stream_id}:0:0:0:0:http%3A//{ip}%3A{port}/live/{stream_id}.ts:{name}"

    def _attach_existing_locked(self, client_ip, is_mirror):
        q = collections.deque(self.ring_buffer)
        cid = next(self.id_gen)
        self.clients[cid] = {"queue": q, "ip": client_ip, "is_mirror": is_mirror}
        if is_mirror:
            self.recent_mirror_ips.pop(client_ip, None)
        return cid, q

    def register_client(self, stream_id, client_ip, is_mirror=False):
        stream_id = str(stream_id)
        with self.cond:
            if self.stop_timer:
                self.stop_timer.cancel()
                self.stop_timer = None
            if self.current_id == stream_id and self._is_upstream_alive_locked():
                if self._is_master_ip(client_ip) and self.zap_guard_target == stream_id:
                    self.zap_guard_target = None
                    self.zap_guard_until = 0.0
                cid, q = self._attach_existing_locked(client_ip, is_mirror)
                return cid, q, None

        with self.switch_lock:
            with self.cond:
                if self.stop_timer:
                    self.stop_timer.cancel()
                    self.stop_timer = None
                if self.current_id == stream_id and self._is_upstream_alive_locked():
                    if self._is_master_ip(client_ip) and self.zap_guard_target == stream_id:
                        self.zap_guard_target = None
                        self.zap_guard_until = 0.0
                    cid, q = self._attach_existing_locked(client_ip, is_mirror)
                    return cid, q, None

                guard_target = self.zap_guard_target
                guard_until = self.zap_guard_until
                m_old_id = self.master_zap_old_id
                m_guard_until = self.master_zap_until
                alive = self._is_upstream_alive_locked()
                active_id = self.current_id

            if (
                not is_mirror
                and self._is_master_ip(client_ip)
                and guard_target
                and time.monotonic() < guard_until
                and stream_id != guard_target
            ):
                m_state, m_val = self.owif.get_state(
                    "127.0.0.1",
                    int(self.cfg.get("port", 8888)),
                    int(self.cfg.get("master_owif_port", 80)),
                    self.cfg.get("master_owif_user", ""),
                    self.cfg.get("master_owif_pass", ""),
                )
                if m_state == "iptv" and str(m_val) == stream_id:
                    with self.cond:
                        self.zap_guard_target = None
                        self.zap_guard_until = 0.0
                else:
                    LOG.info(
                        "Ignoring stale Master retry to %s while zapping to %s",
                        stream_id, guard_target,
                    )
                    return None, None, "Master zap transition in progress"

            if (
                not is_mirror
                and not self._is_master_ip(client_ip)
                and m_old_id
                and time.monotonic() < m_guard_until
                and stream_id == m_old_id
            ):
                LOG.info(
                    "Ignoring stale Slave (%s) retry to old channel %s after Master zap",
                    client_ip, stream_id,
                )
                return None, None, "Master recently switched channel"

            allowed, _ = self._can_requester_change_channel(client_ip, is_mirror)
            if not allowed and alive and active_id:
                return None, None, "Master priority active (only Master can switch channels)"

            if not is_mirror and not self._is_master_ip(client_ip):
                with self.cond:
                    self.zap_guard_target = stream_id
                    self.zap_guard_until = time.monotonic() + float(self.cfg.get("zap_guard_sec", 6.0))
                threading.Thread(
                    target=self._zap_master_to_channel, args=(client_ip, stream_id), daemon=True
                ).start()
            elif not is_mirror and self._is_master_ip(client_ip) and active_id and active_id != stream_id:
                with self.cond:
                    self.master_zap_old_id = active_id
                    self.master_zap_until = time.monotonic() + 4.0

            with self.cond:
                active_mirror_ips = self._snapshot_mirror_ips_locked()
                had_upstream = self._is_upstream_alive_locked()
                self.generation += 1
                my_gen = self.generation
                self._stop_upstream_locked()
                self.clients.clear()
                self.current_id = stream_id

            release_delay = float(self.cfg.get("upstream_release_delay", 1.2))
            if had_upstream and release_delay > 0:
                time.sleep(release_delay)

            if not self._start_stream_upstream(stream_id, my_gen):
                with self.cond:
                    if self.generation == my_gen:
                        self.current_id = None
                return None, None, "Failed to open upstream provider stream"

            with self.cond:
                if self.generation != my_gen:
                    return None, None, "Superseded by newer channel switch"
                q = collections.deque()
                cid = next(self.id_gen)
                self.clients[cid] = {"queue": q, "ip": client_ip, "is_mirror": is_mirror}
                if is_mirror:
                    self.recent_mirror_ips.pop(client_ip, None)
                self.cond.notify_all()

        if not is_mirror:
            threading.Thread(
                target=self._sync_slaves_async,
                args=(client_ip, stream_id, active_mirror_ips),
                daemon=True,
            ).start()
        return cid, q, None

    def register_mirror_client(self, client_ip):
        deadline = time.monotonic() + 3.0
        with self.cond:
            while self.current_id and not self._is_upstream_alive_locked() and time.monotonic() < deadline:
                self.cond.wait(timeout=0.3)
            if self.current_id and self._is_upstream_alive_locked():
                cid, q = self._attach_existing_locked(client_ip, is_mirror=True)
                return "iptv", cid, q

        relay_port = int(self.cfg.get("port", 8888))
        m_state = "none"
        for attempt in range(2):
            m_state, m_val = self.owif.get_state(
                "127.0.0.1",
                relay_port,
                int(self.cfg.get("master_owif_port", 80)),
                self.cfg.get("master_owif_user", ""),
                self.cfg.get("master_owif_pass", ""),
            )
            if m_state == "iptv" and m_val:
                cid, q, _ = self.register_client(m_val, client_ip, is_mirror=True)
                if cid:
                    return "iptv", cid, q
            elif m_state == "sat" and m_val:
                return "sat", m_val, None
            elif m_state == "none" and attempt == 0:
                time.sleep(0.8)
            else:
                break
        return m_state, None, None

    def unregister_client(self, cid):
        with self.cond:
            cinfo = self.clients.pop(cid, None)
            if cinfo and cinfo.get("is_mirror"):
                self._mark_mirror_disconnected_locked(cinfo.get("ip"))
            if not self.clients and self._is_upstream_alive_locked():
                if self.stop_timer:
                    self.stop_timer.cancel()
                delay = float(self.cfg.get("idle_stop_sec", 5))
                self.stop_timer = threading.Timer(delay, self._delayed_stop)
                self.stop_timer.start()

    def _delayed_stop(self):
        with self.cond:
            if not self.clients and self._is_upstream_alive_locked():
                LOG.info("No active clients left; closing upstream provider connection.")
                self.generation += 1
                self._stop_upstream_locked()
                self.current_id = None
                self.cond.notify_all()

    def master_sat_watcher_loop(self):
        """Monitor Master satellite channel switches so Mirror slaves stay in sync."""
        while True:
            time.sleep(3.0)
            if not self.cfg.get("mirror_watch_sat", True):
                continue
            has_enigma_mirror = any(
                s.get("enabled") and s.get("type") == "enigma2"
                for s in self.cfg.get("slaves", [])
            )
            if not has_enigma_mirror:
                continue
            relay_port = int(self.cfg.get("port", 8888))
            st, val = self.owif.get_state(
                "127.0.0.1",
                relay_port,
                int(self.cfg.get("master_owif_port", 80)),
                self.cfg.get("master_owif_user", ""),
                self.cfg.get("master_owif_pass", ""),
            )
            if st == "sat" and val != self.last_master_sat_ref:
                self.last_master_sat_ref = val
                with self.cond:
                    active_mirrors = self._snapshot_mirror_ips_locked()
                    if self._is_upstream_alive_locked():
                        LOG.info("Master switched IPTV -> Satellite; stopping old IPTV upstream")
                        self.generation += 1
                        self._stop_upstream_locked()
                        self.current_id = None
                        self.clients.clear()
                        self.cond.notify_all()
                mirror_sref = self.build_mirror_sref()
                for sl in self.cfg.get("slaves", []):
                    if sl.get("enabled") and sl.get("type") == "enigma2" and sl.get("ip"):
                        sip = sl["ip"].strip()
                        sst, _ = self.owif.get_state(
                            sip, relay_port, int(sl.get("owif_port", 80)),
                            sl.get("owif_user", ""), sl.get("owif_pass", "")
                        )
                        if sst == "mirror" or (sst == "none" and sip in active_mirrors):
                            threading.Thread(
                                target=self._rezap_mirror_slave,
                                args=(sl, mirror_sref, "satellite switch"),
                                daemon=True,
                            ).start()
            elif st != "sat":
                self.last_master_sat_ref = None

    def get_status(self):
        with self.cond:
            alive = self._is_upstream_alive_locked()
            clients = [
                {"cid": cid, "ip": c["ip"], "mirror": c["is_mirror"]}
                for cid, c in self.clients.items()
            ]
            return {
                "running": True,
                "current_channel_id": self.current_id,
                "ffmpeg_alive": alive,
                "bytes_total": self.bytes_total,
                "clients": clients,
                "map_channels": len(self.channel_map),
            }

    def _is_playable_channel(self, info):
        if not isinstance(info, dict) or not info.get("url"):
            return False
        solo = (info.get("solo") or "").strip()
        if solo.startswith("1:64:"):
            return False
        return True

    def export_slave_bouquet(self):
        ip = self.cfg.get("master_lan_ip", "127.0.0.1")
        port = int(self.cfg.get("port", 8888))
        lines = [
            "#NAME IPTVLineShare (Slave)",
            f"#SERVICE {self.build_mirror_sref()}",
        ]
        for sid, info in self.channel_map.items():
            if not self._is_playable_channel(info):
                continue
            name = (info.get("name") or "").strip()
            if not name and info.get("solo"):
                name = info["solo"].rsplit(":", 1)[-1]
            name = name or f"Channel {sid}"
            lines.append(
                f"#SERVICE 4097:0:1:0:0:{sid}:0:0:0:0:http%3A//{ip}%3A{port}/live/{sid}.ts:{name}"
            )
        return "\n".join(lines) + "\n"

    def export_slave_m3u(self):
        ip = self.cfg.get("master_lan_ip", "127.0.0.1")
        port = int(self.cfg.get("port", 8888))
        mname = self.cfg.get("mirror_channel_name", "MIRROR LIVING ROOM (Master)")
        lines = [
            "#EXTM3U",
            f"#EXTINF:-1,{mname}",
            f"http://{ip}:{port}/mirror.ts",
        ]
        for sid, info in self.channel_map.items():
            if not self._is_playable_channel(info):
                continue
            name = (info.get("name") or "").strip()
            if not name and info.get("solo"):
                name = info["solo"].rsplit(":", 1)[-1]
            name = name or f"Channel {sid}"
            lines.append(f"#EXTINF:-1,{name}")
            lines.append(f"http://{ip}:{port}/live/{sid}.ts")
        return "\n".join(lines) + "\n"


MANAGER = None


class RelayHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _extract_id(self):
        path = self.path.split("?")[0]
        m = re.match(r"^/live/(\d+)(?:\.ts)?$", path)
        return m.group(1) if m else None

    def do_HEAD(self):
        if self.path.startswith("/mirror.ts") or self._extract_id():
            self.send_response(200)
            self.send_header("Content-Type", "video/mp2t")
            self.end_headers()
            self.wfile.flush()
            return
        self.send_error(404)

    def _stream_queue(self, cid, q):
        try:
            while True:
                chunks = []
                with MANAGER.cond:
                    while not q and cid in MANAGER.clients:
                        MANAGER.cond.wait(timeout=1.0)
                    if cid not in MANAGER.clients:
                        break
                    while q:
                        chunks.append(q.popleft())
                if chunks:
                    self.wfile.write(b"".join(chunks))
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            MANAGER.unregister_client(cid)

    def do_GET(self):
        path = self.path.split("?")[0]

        if path == "/status":
            data = json.dumps(MANAGER.get_status(), ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            self.wfile.flush()
            return

        if path == "/control/reload":
            MANAGER.reload()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"OK")
            self.wfile.flush()
            return

        if path == "/slave/bouquet.tv":
            data = MANAGER.export_slave_bouquet().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            self.wfile.flush()
            return

        if path == "/slave.m3u":
            data = MANAGER.export_slave_m3u().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "audio/x-mpegurl; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            self.wfile.flush()
            return

        client_ip = self.client_address[0]

        if path == "/mirror.ts":
            kind, cid_or_sref, q = MANAGER.register_mirror_client(client_ip)
            if kind == "iptv" and cid_or_sref is not None:
                LOG.info("Mirror client connected (%s) -> IPTV %s", client_ip, MANAGER.current_id)
                self.send_response(200)
                self.send_header("Content-Type", "video/mp2t")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.flush()
                self._stream_queue(cid_or_sref, q)
                return
            elif kind == "sat" and cid_or_sref:
                LOG.info("Mirror client connected (%s) -> Satellite %s", client_ip, cid_or_sref)
                try:
                    sat_stream = urllib.request.urlopen(f"http://127.0.0.1:8001/{cid_or_sref}", timeout=5)
                except Exception as e:
                    LOG.warning("Failed opening satellite stream 8001/%s: %s", cid_or_sref, e)
                    self.send_error(503, "Satellite stream unavailable")
                    return
                with MANAGER.cond:
                    sat_cid = next(MANAGER.id_gen)
                    MANAGER.active_sat_mirrors[sat_cid] = client_ip
                    MANAGER.recent_mirror_ips.pop(client_ip, None)
                self.send_response(200)
                self.send_header("Content-Type", "video/mp2t")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.flush()
                try:
                    while True:
                        chunk = sat_stream.read(32768)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    with MANAGER.cond:
                        MANAGER.active_sat_mirrors.pop(sat_cid, None)
                        MANAGER._mark_mirror_disconnected_locked(client_ip)
                    try:
                        sat_stream.close()
                    except Exception:
                        pass
                return
            self.send_error(503, "Master is in standby or has no active channel")
            return

        stream_id = self._extract_id()
        if not stream_id:
            self.send_error(404)
            return

        cid, q, err = MANAGER.register_client(stream_id, client_ip)
        if cid is None:
            self.send_error(503, err or "Unavailable")
            return

        LOG.info("Client connected (%s) -> Channel %s", client_ip, stream_id)
        self.send_response(200)
        self.send_header("Content-Type", "video/mp2t")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.flush()
        self._stream_queue(cid, q)


class RelayServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    global MANAGER
    MANAGER = StreamManager()
    port = int(MANAGER.cfg.get("port", 8888))
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, lambda *_: MANAGER.reload())
    threading.Thread(target=MANAGER.master_sat_watcher_loop, daemon=True).start()
    server = RelayServer(("0.0.0.0", port), RelayHandler)
    LOG.info("IPTVLineShare daemon listening on port %d...", port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        MANAGER._kill_proc()
        server.server_close()


if __name__ == "__main__":
    main()