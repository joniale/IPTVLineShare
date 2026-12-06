# -*- coding: utf-8 -*-
import json
import os
import subprocess
import urllib.request

INIT_SCRIPT = "/etc/init.d/iptvlineshare"


def service_cmd(action):
    if os.path.exists(INIT_SCRIPT):
        return subprocess.run([INIT_SCRIPT, action], capture_output=True, text=True)
    return None


def is_daemon_running():
    res = subprocess.run(["pgrep", "-f", "IPTVLineShare/relay_daemon.py"], capture_output=True)
    return res.returncode == 0


def get_live_status(port=8888):
    try:
        raw = urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/status", timeout=1.0).read().decode("utf-8")
        return json.loads(raw)
    except Exception:
        return None


def reload_daemon_config(port=8888):
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/control/reload", timeout=1.0).read()
        return True
    except Exception:
        return False


def reload_enigma2_bouquets():
    try:
        from enigma import eDVBDB
        eDVBDB.getInstance().reloadBouquets()
        return True
    except Exception:
        return False