# -*- coding: utf-8 -*-
import os
import threading
import time

from bouquet_manager import (
    ENIGMA2_DIR,
    bouquet_needs_relay,
    enable_relay_for_bouquets,
)
from config_store import (
    DEFAULT_BACKUP_DIR,
    DEFAULT_CONFIG_FILE,
    DEFAULT_LOG_FILE,
    load_config,
)
from service_control import reload_daemon_config
from slave_sync import push_master_bouquets


class BouquetWatcher:
    """
    Watches /etc/enigma2 bouquets for external updates (e.g. BouquetMakerXtream),
    waits for a quiet settle window (debounce), converts eligible IPTV bouquets
    to local relay mode atomically, and schedules Enigma2/daemon reloads.
    """

    def __init__(
        self,
        enigma2_dir=ENIGMA2_DIR,
        config_path=DEFAULT_CONFIG_FILE,
        backup_dir=DEFAULT_BACKUP_DIR,
        log_file=DEFAULT_LOG_FILE,
        on_reload_enigma2=None,
        on_reload_daemon=None,
        on_sync_slaves=None,
        now_fn=None,
        run_async=True,
        check_on_startup=True,
    ):
        self.enigma2_dir = enigma2_dir
        self.config_path = config_path
        self.backup_dir = backup_dir
        self.log_file = log_file
        self.on_reload_enigma2 = on_reload_enigma2
        self.on_reload_daemon = on_reload_daemon or reload_daemon_config
        self.on_sync_slaves = on_sync_slaves or self._default_sync_slaves
        self.now_fn = now_fn or time.monotonic
        self.run_async = run_async

        self._state_lock = threading.Lock()
        self._work_lock = threading.Lock()
        self._log_lock = threading.Lock()

        self._cfg_mtime_ns = None
        self._cfg = load_config(self.config_path)
        self._last_snapshot = self._scan_stat()
        self._pending_change_ts = None
        self._logged_pending = False
        self._worker_running = False
        self._reload_enigma_pending = False

        if check_on_startup and self._cfg.get("enabled", True) and self._cfg.get("auto_convert_bmx", True):
            if self._find_eligible_bouquets(self._cfg):
                self._pending_change_ts = self.now_fn()
                self._logged_pending = True
                self._log("Detected unconverted IPTV bouquets on startup; scheduling settle check.")

    def _log(self, msg, level="INFO"):
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {level}: [Watcher] {msg}\n"
        try:
            with self._log_lock:
                with open(self.log_file, "a", encoding="utf-8") as f:
                    f.write(line)
        except Exception:
            pass

    def invalidate_config(self):
        with self._state_lock:
            self._cfg_mtime_ns = None

    def _refresh_config_if_needed(self):
        try:
            st = os.stat(self.config_path)
            mtime_ns = st.st_mtime_ns
        except OSError:
            mtime_ns = None

        if mtime_ns != self._cfg_mtime_ns:
            self._cfg = load_config(self.config_path)
            self._cfg_mtime_ns = mtime_ns
        return self._cfg

    def _stat_file(self, path):
        try:
            st = os.stat(path)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _scan_stat(self):
        snapshot = {}
        if not os.path.isdir(self.enigma2_dir):
            return snapshot
        try:
            with os.scandir(self.enigma2_dir) as it:
                for entry in it:
                    name = entry.name
                    if name == "bouquets.tv" or (name.startswith("userbouquet.") and name.endswith(".tv")):
                        try:
                            st = entry.stat()
                            snapshot[name] = (st.st_mtime_ns, st.st_size)
                        except OSError:
                            pass
        except OSError:
            pass
        return snapshot

    def _is_eligible_filename(self, fname, cfg):
        excluded = set(cfg.get("excluded_bouquets") or [])
        if fname in excluded:
            return False
        managed = set(cfg.get("managed_bouquets") or [])
        if fname in managed:
            return True
        if cfg.get("auto_convert_bmx", True) and fname.startswith("userbouquet.bouquetmakerxtream_") and fname.endswith(".tv"):
            return True
        return False

    def _find_eligible_bouquets(self, cfg):
        relay_port = int(cfg.get("port", 8888))
        candidates = []
        if not os.path.isdir(self.enigma2_dir):
            return candidates
        for fname in sorted(os.listdir(self.enigma2_dir)):
            if not (fname.startswith("userbouquet.") and fname.endswith(".tv")):
                continue
            if not self._is_eligible_filename(fname, cfg):
                continue
            fpath = os.path.join(self.enigma2_dir, fname)
            if bouquet_needs_relay(fpath, relay_port):
                candidates.append(fpath)
        return candidates

    def _default_sync_slaves(self, cfg, push_mode):
        for sl in cfg.get("slaves", []):
            if not sl.get("enabled") or sl.get("type") != "enigma2" or not sl.get("ip"):
                continue
            if not sl.get("ftp_pass"):
                continue
            try:
                res = push_master_bouquets(cfg, sl, push_mode=push_mode, enigma2_dir=self.enigma2_dir)
                self._log(
                    f"Auto-pushed ({push_mode}) {len(res.get('bouquets_pushed', []))} bouquets to slave {sl.get('name')} ({sl.get('ip')})."
                )
            except Exception as e:
                self._log(f"Auto-push to slave {sl.get('name')} failed: {e}", level="WARNING")

    def _run_conversion_job(self, cfg):
        with self._work_lock:
            try:
                candidates = self._find_eligible_bouquets(cfg)
                if not candidates:
                    return

                relay_port = int(cfg.get("port", 8888))
                master_ip = cfg.get("master_lan_ip", "127.0.0.1")
                map_file = cfg.get("channel_map_file")

                conv, total = enable_relay_for_bouquets(
                    candidates,
                    relay_port,
                    master_ip,
                    map_file,
                    self.backup_dir,
                )

                # Update snapshot only for the files we touched so any concurrent external
                # writes to other bouquets will still be detected on the next poll.
                with self._state_lock:
                    for bpath in candidates:
                        bname = os.path.basename(bpath)
                        st_tuple = self._stat_file(bpath)
                        if st_tuple is not None:
                            self._last_snapshot[bname] = st_tuple

                if conv > 0:
                    self._log(
                        f"Auto-converted {conv} bouquet(s) to Relay mode ({total} total channels mapped)."
                    )
                    reloaded = self.on_reload_daemon(relay_port)
                    if not reloaded:
                        time.sleep(1.5)
                        reloaded = self.on_reload_daemon(relay_port)
                    self._log(f"Daemon channel map reload: {'OK' if reloaded else 'FAILED/OFFLINE'}")

                    slave_mode = cfg.get("auto_sync_slaves_mode", "off")
                    if slave_mode in ("mirror_only", "mirror_and_iptv"):
                        self.on_sync_slaves(cfg, slave_mode)

                    with self._state_lock:
                        self._reload_enigma_pending = True
            except Exception as e:
                self._log(f"Auto-conversion failed: {e}", level="ERROR")
            finally:
                with self._state_lock:
                    self._worker_running = False

    def poll(self):
        """
        Called periodically on the Enigma2 main thread (via eTimer) or in tests.
        Returns True if an Enigma2 bouquet reload was invoked on this tick.
        """
        reloaded_enigma = False
        with self._state_lock:
            if self._reload_enigma_pending:
                self._reload_enigma_pending = False
                reloaded_enigma = True

        if reloaded_enigma and self.on_reload_enigma2:
            try:
                self.on_reload_enigma2()
                self._log("Enigma2 bouquets reloaded in main thread.")
            except Exception as e:
                self._log(f"Enigma2 bouquet reload failed: {e}", level="ERROR")

        cfg = self._refresh_config_if_needed()
        if not cfg.get("enabled", True) or not cfg.get("auto_convert_bmx", True):
            with self._state_lock:
                self._pending_change_ts = None
                self._logged_pending = False
                self._last_snapshot = self._scan_stat()
            return reloaded_enigma

        with self._state_lock:
            if self._worker_running:
                return reloaded_enigma

        now = self.now_fn()
        cur_snapshot = self._scan_stat()
        debounce_sec = max(3.0, float(cfg.get("bouquet_debounce_sec", 10)))

        start_job = False
        with self._state_lock:
            if cur_snapshot != self._last_snapshot:
                self._last_snapshot = cur_snapshot
                self._pending_change_ts = now
                if not self._logged_pending:
                    self._logged_pending = True
                    self._log(f"Bouquet change detected; waiting {int(debounce_sec)}s settle time.")
                return reloaded_enigma

            if self._pending_change_ts is not None and (now - self._pending_change_ts) >= debounce_sec:
                self._pending_change_ts = None
                self._logged_pending = False
                self._worker_running = True
                start_job = True

        if start_job:
            if self.run_async:
                threading.Thread(
                    target=self._run_conversion_job,
                    args=(dict(cfg),),
                    daemon=True,
                ).start()
            else:
                self._run_conversion_job(dict(cfg))
                with self._state_lock:
                    if self._reload_enigma_pending:
                        self._reload_enigma_pending = False
                        reloaded_enigma = True
                if reloaded_enigma and self.on_reload_enigma2:
                    self.on_reload_enigma2()

        return reloaded_enigma