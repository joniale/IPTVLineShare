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
import urllib.parse
import urllib.request

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from config_store import (
    DEFAULT_CONFIG_FILE,
    DEFAULT_LOG_FILE,
    load_config,
)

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


class OpenWebifClient:
    """Cliente ligero con sonda TCP rapida y cache offline para no colgar zappings."""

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

    def request(self, ip, path, port=80, user="", password="", timeout=1.5):
        if ip not in ("127.0.0.1", "localhost") and not self.is_reachable(ip, port):
            return None
        url = f"http://{ip}:{int(port)}{path}"
        req = urllib.request.Request(url)
        if user:
            token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
            req.add_header("Authorization", f"Basic {token}")
        try:
            return urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore")
        except Exception as e:
            LOG.debug("OpenWebif error %s%s: %s", ip, path, e)
            if ip not in ("127.0.0.1", "localhost"):
                with self._lock:
                    self._offline_until[ip] = time.time() + 15.0
            return None

    def get_state(self, ip, relay_port=8888, port=80, user="", password=""):
        ps = self.request(ip, "/web/powerstate", port, user, password)
        if not ps:
            return "offline", None
        m_st = re.search(r"<e2instandby>(.*?)</e2instandby>", ps, re.I)
        if m_st and m_st.group(1).strip().lower() == "true":
            return "standby", None

        cur = self.request(ip, "/web/getcurrent", port, user, password)
        if not cur:
            return "none", None
        m_ref = re.search(r"<e2servicereference>(.*?)</e2servicereference>", cur, re.S)
        if not m_ref:
            return "none", None

        # FIX CRITICO: decodificar %3A antes de comparar puertos/rutas
        raw_sref = m_ref.group(1).strip().replace("&amp;", "&")
        decoded_sref = urllib.parse.unquote(raw_sref)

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
            self.request(ip, f"/web/zap?sRef={urllib.parse.quote(STOP_SREF, safe='')}", port, user, password, timeout=1.5)
            time.sleep(0.2)
        encoded = urllib.parse.quote(sref, safe="")
        return self.request(ip, f"/web/zap?sRef={encoded}", port, user, password, timeout=2.0)


class StreamManager:
    def __init__(self, config_path=DEFAULT_CONFIG_FILE):
        self.config_path = config_path
        self.cfg = load_config(config_path)
        self.owif = OpenWebifClient()
        self.cond = threading.Condition()
        self.current_id = None
        self.last_master_sat_ref = None
        self.proc = None
        self.clients = {}  # cid -> {"queue": deque, "ip": str, "role": str, "is_mirror": bool}
        self.id_gen = itertools.count(1)
        self.ring_buffer = collections.deque(maxlen=32)
        self.stop_timer = None
        self.channel_map = {}
        self.bytes_total = 0
        self.last_chunk_ts = 0.0
        self.load_map()

    def reload(self):
        with self.cond:
            self.cfg = load_config(self.config_path)
            self.load_map()
        LOG.info("Configuracion y mapa recargados.")

    def load_map(self):
        map_file = self.cfg.get("channel_map_file", "")
        paths = [map_file, "/etc/enigma2/iptv_sync_map.json"]
        for p in paths:
            if p and os.path.exists(p):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        self.channel_map = json.load(f)
                    LOG.info("Mapa cargado desde %s (%d canales)", p, len(self.channel_map))
                    return
                except Exception as e:
                    LOG.error("Error leyendo mapa %s: %s", p, e)

    def build_mirror_sref(self):
        ip = self.cfg.get("master_lan_ip", "127.0.0.1")
        port = int(self.cfg.get("port", 8888))
        name = self.cfg.get("mirror_channel_name", "ESPEJO SALON (Master)")
        return f"4097:0:1:0:9999:9999:0:0:0:0:http%3A//{ip}%3A{port}/mirror.ts:{name}"

    def _kill_proc(self):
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
        self.ring_buffer.clear()

    def _resolve_upstream_url(self, stream_id):
        info = self.channel_map.get(str(stream_id), {})
        if isinstance(info, dict) and info.get("url"):
            return info["url"]
        return None

    def _start_stream_proc(self, stream_id):
        url = self._resolve_upstream_url(stream_id)
        if not url:
            LOG.error("Canal %s no encontrado en channel_map.json", stream_id)
            return False

        audio = self.cfg.get("audio_codec", "copy")
        rw_us = str(int(self.cfg.get("watchdog_sec", 8)) * 1000000)
        LOG.info("Abriendo upstream unico para canal %s", stream_id)
        cmd = [
            "ffmpeg", "-loglevel", "error",
            "-rw_timeout", rw_us,
            "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "2",
            "-fflags", "+genpts+discardcorrupt",
            "-probesize", "1000000", "-analyzeduration", "1500000",
            "-i", url,
            "-map", "0:v:0", "-map", "0:a:0?",
            "-c:v", "copy", "-c:a", audio,
            "-f", "mpegts", "pipe:1"
        ]
        try:
            self.proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                start_new_session=True,
            )
        except Exception as e:
            LOG.error("Fallo arrancando ffmpeg: %s", e)
            self.proc = None
            return False

        self.last_chunk_ts = time.time()
        threading.Thread(
            target=self._reader_loop, args=(self.proc, stream_id), daemon=True
        ).start()
        return True

    def _reader_loop(self, proc, stream_id):
        watchdog = float(self.cfg.get("watchdog_sec", 8))
        try:
            while True:
                if os.name != "nt":
                    ready, _, _ = select.select([proc.stdout], [], [], watchdog)
                    if not ready:
                        LOG.warning("Watchdog: %ss sin datos en canal %s. Matando ffmpeg.", watchdog, stream_id)
                        break
                chunk = proc.stdout.read(32768)
                if not chunk:
                    err = ""
                    try:
                        err = proc.stderr.read(512).decode("utf-8", "ignore").strip()
                    except Exception:
                        pass
                    if err:
                        LOG.warning("FFmpeg termino en canal %s: %s", stream_id, err)
                    break

                with self.cond:
                    if self.proc is not proc or self.current_id != stream_id:
                        break
                    self.bytes_total += len(chunk)
                    self.last_chunk_ts = time.time()
                    self.ring_buffer.append(chunk)
                    for cid, cinfo in list(self.clients.items()):
                        q = cinfo["queue"]
                        q.append(chunk)
                        if len(q) > 256:
                            q.popleft()
                    self.cond.notify_all()
        except Exception as e:
            LOG.error("Error en _reader_loop: %s", e)
        finally:
            # FIX CRITICO: nunca dejar current_id ni clientes colgados si ffmpeg muere
            with self.cond:
                if self.proc is proc:
                    LOG.info("Limpiando stream muerto de canal %s", stream_id)
                    self._kill_proc()
                    self.current_id = None
                    self.clients.clear()
                    self.cond.notify_all()

    def _find_slave_by_ip(self, ip):
        for idx, sl in enumerate(self.cfg.get("slaves", [])):
            if sl.get("enabled") and sl.get("ip") == ip:
                return idx, sl
        return None, None

    def _can_requester_change_channel(self, client_ip, is_mirror):
        if is_mirror or client_ip in ("127.0.0.1", "::1", self.cfg.get("master_lan_ip")):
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

    def _sync_devices_async(self, origin_ip, new_stream_id):
        relay_port = int(self.cfg.get("port", 8888))
        info = self.channel_map.get(str(new_stream_id), {})
        master_ip = self.cfg.get("master_lan_ip", "")

        # 1. Si el zapping vino de un Esclavo, sincronizar el Master (si esta despierto viendo IPTV)
        if origin_ip not in ("127.0.0.1", "::1", master_ip):
            m_port = int(self.cfg.get("master_owif_port", 80))
            m_user = self.cfg.get("master_owif_user", "")
            m_pass = self.cfg.get("master_owif_pass", "")
            m_state, m_val = self.owif.get_state("127.0.0.1", relay_port, m_port, m_user, m_pass)
            solo_sref = info.get("solo")
            if m_state == "iptv" and str(m_val) != str(new_stream_id) and solo_sref:
                LOG.info("Esclavo %s cambio canal -> sincronizando Master a %s", origin_ip, new_stream_id)
                self.owif.zap("127.0.0.1", solo_sref, m_port, m_user, m_pass)

        # 2. Sincronizar todos los esclavos Enigma2 habilitados (distintos al que origino el zap)
        mirror_sref = self.build_mirror_sref()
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
            if st == "mirror":
                LOG.info("Re-zapeando Espejo en %s al nuevo canal %s", sl.get("name"), new_stream_id)
                self.owif.zap(sip, mirror_sref, sport, suser, spass, force_stop_first=True)
            elif st == "iptv" and str(val) != str(new_stream_id):
                target_sref = self._make_slave_sref(new_stream_id, info)
                if target_sref:
                    LOG.info("Sincronizando %s al canal %s", sl.get("name"), new_stream_id)
                    self.owif.zap(sip, target_sref, sport, suser, spass)

    def _make_slave_sref(self, stream_id, info):
        ip = self.cfg.get("master_lan_ip", "127.0.0.1")
        port = int(self.cfg.get("port", 8888))
        name = info.get("name") or f"Canal {stream_id}"
        if info.get("duo"):
            # Reemplazar IP/puerto dinamicamente por el configurado
            return re.sub(r"http%3A//[^%]+%3A\d+", f"http%3A//{ip}%3A{port}", info["duo"], flags=re.I)
        return f"4097:0:1:0:0:{stream_id}:0:0:0:0:http%3A//{ip}%3A{port}/live/{stream_id}.ts:{name}"

    def register_client(self, stream_id, client_ip, is_mirror=False):
        stream_id = str(stream_id)
        with self.cond:
            if self.stop_timer:
                self.stop_timer.cancel()
                self.stop_timer = None

            proc_alive = self.proc is not None and self.proc.poll() is None
            if self.current_id == stream_id and proc_alive:
                q = collections.deque(self.ring_buffer)
                cid = next(self.id_gen)
                self.clients[cid] = {"queue": q, "ip": client_ip, "is_mirror": is_mirror}
                return cid, q, None

            allowed, role = self._can_requester_change_channel(client_ip, is_mirror)
            if not allowed and proc_alive and self.current_id:
                return None, None, "Master tiene prioridad (solo Master puede cambiar de canal)"

            # Cambio de canal limpio: cerrar proc anterior y notificar clientes anteriores
            self._kill_proc()
            self.clients.clear()
            self.current_id = stream_id
            if not self._start_stream_proc(stream_id):
                self.current_id = None
                return None, None, "No se pudo abrir el stream del proveedor"

            q = collections.deque()
            cid = next(self.id_gen)
            self.clients[cid] = {"queue": q, "ip": client_ip, "is_mirror": is_mirror}
            self.cond.notify_all()

        if not is_mirror:
            threading.Thread(
                target=self._sync_devices_async, args=(client_ip, stream_id), daemon=True
            ).start()
        return cid, q, None

    def register_mirror_client(self, client_ip):
        with self.cond:
            proc_alive = self.proc is not None and self.proc.poll() is None
            if self.current_id and proc_alive:
                q = collections.deque(self.ring_buffer)
                cid = next(self.id_gen)
                self.clients[cid] = {"queue": q, "ip": client_ip, "is_mirror": True}
                return "iptv", cid, q

        relay_port = int(self.cfg.get("port", 8888))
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
        return m_state, None, None

    def unregister_client(self, cid):
        with self.cond:
            self.clients.pop(cid, None)
            if not self.clients and self.proc:
                if self.stop_timer:
                    self.stop_timer.cancel()
                delay = float(self.cfg.get("idle_stop_sec", 5))
                self.stop_timer = threading.Timer(delay, self._delayed_stop)
                self.stop_timer.start()

    def _delayed_stop(self):
        with self.cond:
            if not self.clients and self.proc:
                LOG.info("Sin clientes activos tras espera, liberando linea del proveedor.")
                self._kill_proc()
                self.current_id = None
                self.cond.notify_all()

    def master_sat_watcher_loop(self):
        """Si el Master cambia entre Satelite e IPTV, actualiza Espejos Enigma2."""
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
                mirror_sref = self.build_mirror_sref()
                for sl in self.cfg.get("slaves", []):
                    if sl.get("enabled") and sl.get("type") == "enigma2" and sl.get("ip"):
                        sst, _ = self.owif.get_state(
                            sl["ip"], relay_port, int(sl.get("owif_port", 80)),
                            sl.get("owif_user", ""), sl.get("owif_pass", "")
                        )
                        if sst == "mirror":
                            LOG.info("Master cambio de satelite -> re-zapeando espejo en %s", sl.get("name"))
                            self.owif.zap(
                                sl["ip"], mirror_sref, int(sl.get("owif_port", 80)),
                                sl.get("owif_user", ""), sl.get("owif_pass", ""),
                                force_stop_first=True
                            )
            elif st != "sat":
                self.last_master_sat_ref = None

    def get_status(self):
        with self.cond:
            proc_alive = self.proc is not None and self.proc.poll() is None
            clients = [
                {"cid": cid, "ip": c["ip"], "mirror": c["is_mirror"]}
                for cid, c in self.clients.items()
            ]
            return {
                "running": True,
                "current_channel_id": self.current_id,
                "ffmpeg_alive": proc_alive,
                "bytes_total": self.bytes_total,
                "clients": clients,
                "map_channels": len(self.channel_map),
            }

    def export_slave_bouquet(self):
        ip = self.cfg.get("master_lan_ip", "127.0.0.1")
        port = int(self.cfg.get("port", 8888))
        lines = [
            "#NAME IPTVLineShare (Esclavo)",
            f"#SERVICE {self.build_mirror_sref()}",
        ]
        for sid, info in self.channel_map.items():
            name = (info.get("name") or "").strip()
            if not name and info.get("solo"):
                name = info["solo"].rsplit(":", 1)[-1]
            name = name or f"Canal {sid}"
            lines.append(
                f"#SERVICE 4097:0:1:0:0:{sid}:0:0:0:0:http%3A//{ip}%3A{port}/live/{sid}.ts:{name}"
            )
        return "\n".join(lines) + "\n"

    def export_slave_m3u(self):
        ip = self.cfg.get("master_lan_ip", "127.0.0.1")
        port = int(self.cfg.get("port", 8888))
        mname = self.cfg.get("mirror_channel_name", "ESPEJO SALON (Master)")
        lines = [
            "#EXTM3U",
            f"#EXTINF:-1,{mname}",
            f"http://{ip}:{port}/mirror.ts",
        ]
        for sid, info in self.channel_map.items():
            name = (info.get("name") or "").strip()
            if not name and info.get("solo"):
                name = info["solo"].rsplit(":", 1)[-1]
            name = name or f"Canal {sid}"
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
                LOG.info("Espejo conectado (%s) -> IPTV %s", client_ip, MANAGER.current_id)
                self.send_response(200)
                self.send_header("Content-Type", "video/mp2t")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.flush()
                self._stream_queue(cid_or_sref, q)
                return
            elif kind == "sat" and cid_or_sref:
                LOG.info("Espejo conectado (%s) -> Satelite %s", client_ip, cid_or_sref)
                try:
                    sat_stream = urllib.request.urlopen(f"http://127.0.0.1:8001/{cid_or_sref}", timeout=5)
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp2t")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.flush()
                    while True:
                        chunk = sat_stream.read(32768)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        self.wfile.flush()
                except Exception:
                    pass
                return
            self.send_error(503, "Master en standby o sin canal activo")
            return

        stream_id = self._extract_id()
        if not stream_id:
            self.send_error(404)
            return

        cid, q, err = MANAGER.register_client(stream_id, client_ip)
        if cid is None:
            self.send_error(503, err or "No disponible")
            return

        LOG.info("Cliente conectado (%s) -> Canal %s", client_ip, stream_id)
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
    LOG.info("IPTVLineShare daemon escuchando en puerto %d...", port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        MANAGER._kill_proc()
        server.server_close()


if __name__ == "__main__":
    main()