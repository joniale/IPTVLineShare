# -*- coding: utf-8 -*-
import json
import os
import socket

DEFAULT_CONFIG_DIR = "/etc/enigma2/iptvlineshare"
DEFAULT_CONFIG_FILE = os.path.join(DEFAULT_CONFIG_DIR, "config.json")
DEFAULT_MAP_FILE = os.path.join(DEFAULT_CONFIG_DIR, "channel_map.json")
DEFAULT_BACKUP_DIR = os.path.join(DEFAULT_CONFIG_DIR, "backups")
DEFAULT_LOG_FILE = "/tmp/iptvlineshare.log"


def detect_lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "192.168.1.100"


def default_config():
    return {
        "enabled": True,
        "port": 8888,
        "master_lan_ip": detect_lan_ip(),
        "master_owif_port": 80,
        "master_owif_user": "",
        "master_owif_pass": "",
        "engine": "ffmpeg",          # "ffmpeg" o "direct_http"
        "audio_codec": "copy",       # "copy" o "aac"
        "watchdog_sec": 8,
        "idle_stop_sec": 5,
        "sync_policy": "bidirectional",  # "bidirectional", "slave_when_standby", "master_only"
        "mirror_channel_name": "ESPEJO SALON (Master)",
        "mirror_watch_sat": True,
        "channel_map_file": DEFAULT_MAP_FILE,
        "slaves": [
            {
                "enabled": True,
                "name": "Dormitorio Duo",
                "ip": "192.168.1.184",
                "owif_port": 80,
                "owif_user": "",
                "owif_pass": "",
                "type": "enigma2",       # "enigma2" o "passive"
                "allow_zap_master": True,
                "mirror_mode": "mirror_or_sync"
            },
            {
                "enabled": False,
                "name": "Dispositivo 2",
                "ip": "",
                "owif_port": 80,
                "owif_user": "",
                "owif_pass": "",
                "type": "enigma2",
                "allow_zap_master": False,
                "mirror_mode": "mirror_or_sync"
            },
            {
                "enabled": False,
                "name": "Dispositivo 3",
                "ip": "",
                "owif_port": 80,
                "owif_user": "",
                "owif_pass": "",
                "type": "passive",
                "allow_zap_master": False,
                "mirror_mode": "mirror_only"
            }
        ]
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