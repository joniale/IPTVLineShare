# -*- coding: utf-8 -*-
import json
import os
import re
import socket
import subprocess

DEFAULT_CONFIG_DIR = "/etc/enigma2/iptvlineshare"
DEFAULT_CONFIG_FILE = os.path.join(DEFAULT_CONFIG_DIR, "config.json")
DEFAULT_MAP_FILE = os.path.join(DEFAULT_CONFIG_DIR, "channel_map.json")
DEFAULT_BACKUP_DIR = os.path.join(DEFAULT_CONFIG_DIR, "backups")
DEFAULT_LOG_FILE = "/tmp/iptvlineshare.log"

VPN_IFACE_PREFIXES = ("tun", "tap", "wg", "ppp", "vpn", "nord", "proton", "mullvad")


def parse_linux_interfaces(ip_addr_output):
    """Parse ip -4 -o addr show output into (lan_ips, vpn_ips)."""
    lan_entries = []
    vpn_ips = set()
    for line in ip_addr_output.splitlines():
        m = re.match(r"\d+:\s+([^\s:]+)\s+inet\s+(\d+\.\d+\.\d+\.\d+)/", line.strip())
        if not m:
            continue
        iface, ip = m.group(1).lower(), m.group(2)
        if iface == "lo" or ip.startswith("127."):
            continue
        if iface.startswith(VPN_IFACE_PREFIXES):
            vpn_ips.add(ip)
        else:
            priority = 0 if iface.startswith(("eth", "en")) else 1
            if not ip.startswith("192.168."):
                priority += 2
            lan_entries.append((priority, ip))

    lan_entries.sort(key=lambda x: x[0])
    return [ip for _, ip in lan_entries], vpn_ips


def get_network_interfaces():
    """Return (lan_ips, vpn_ips) on Linux, ignoring VPN tunnels when possible."""
    if os.name != "nt":
        try:
            out = subprocess.check_output(
                ["ip", "-4", "-o", "addr", "show"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=2,
            )
            return parse_linux_interfaces(out)
        except Exception:
            pass
    return [], set()


def detect_lan_ip():
    """Detect local LAN IP while explicitly ignoring VPN interfaces."""
    lan_ips, _ = get_network_interfaces()
    if lan_ips:
        return lan_ips[0]

    for target in ("192.168.1.1", "192.168.0.1", "10.0.0.1"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.3)
            s.connect((target, 80))
            ip = s.getsockname()[0]
            s.close()
            if ip and not ip.startswith("127."):
                return ip
        except Exception:
            pass
    return "192.168.1.169"


def is_suspicious_vpn_ip(ip):
    """Return True if IP belongs to an active VPN tunnel or loopback."""
    ip = (ip or "").strip()
    if not ip or ip.startswith("127."):
        return True
    _, vpn_ips = get_network_interfaces()
    if ip in vpn_ips:
        return True
    return False


def default_config():
    return {
        "enabled": True,
        "port": 8888,
        "master_lan_ip": detect_lan_ip(),
        "master_owif_port": 80,
        "master_owif_user": "",
        "master_owif_pass": "",
        "engine": "ffmpeg",
        "upstream_mode": "ffmpeg",
        "prefer_ts_upstream": True,
        "upstream_release_delay": 1.2,
        "zap_guard_sec": 6.0,
        "audio_codec": "copy",
        "watchdog_sec": 18,
        "idle_stop_sec": 5,
        "sync_policy": "bidirectional",
        "mirror_channel_name": "MIRROR LIVING ROOM (Master)",
        "mirror_watch_sat": True,
        "auto_convert_bmx": True,
        "bouquet_debounce_sec": 10,
        "auto_sync_slaves_mode": "off",
        "managed_bouquets": [],
        "excluded_bouquets": [],
        "channel_map_file": DEFAULT_MAP_FILE,
        "slaves": [
            {
                "enabled": True,
                "name": "Bedroom Duo",
                "ip": "192.168.1.184",
                "owif_port": 80,
                "owif_user": "",
                "owif_pass": "",
                "ftp_port": 21,
                "ftp_user": "root",
                "ftp_pass": "",
                "type": "enigma2",
                "allow_zap_master": True,
                "mirror_mode": "mirror_or_sync",
            },
            {
                "enabled": False,
                "name": "Slave Device 2",
                "ip": "",
                "owif_port": 80,
                "owif_user": "",
                "owif_pass": "",
                "ftp_port": 21,
                "ftp_user": "root",
                "ftp_pass": "",
                "type": "enigma2",
                "allow_zap_master": False,
                "mirror_mode": "mirror_or_sync",
            },
            {
                "enabled": False,
                "name": "Slave Device 3",
                "ip": "",
                "owif_port": 80,
                "owif_user": "",
                "owif_pass": "",
                "ftp_port": 21,
                "ftp_user": "root",
                "ftp_pass": "",
                "type": "passive",
                "allow_zap_master": False,
                "mirror_mode": "mirror_only",
            },
        ],
    }


def load_config(path=DEFAULT_CONFIG_FILE):
    cfg = default_config()
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            for k, v in loaded.items():
                if k != "slaves":
                    cfg[k] = v
            if not isinstance(cfg.get("managed_bouquets"), list):
                cfg["managed_bouquets"] = []
            if not isinstance(cfg.get("excluded_bouquets"), list):
                cfg["excluded_bouquets"] = []
            if isinstance(loaded.get("slaves"), list):
                for idx in range(min(3, len(loaded["slaves"]))):
                    if isinstance(loaded["slaves"][idx], dict):
                        cfg["slaves"][idx].update(loaded["slaves"][idx])
        except Exception:
            pass
    return cfg


def save_config(cfg, path=DEFAULT_CONFIG_FILE):
    parent = os.path.dirname(path)
    if parent and not os.path.exists(parent):
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)