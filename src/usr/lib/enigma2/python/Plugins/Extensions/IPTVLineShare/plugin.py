# -*- coding: utf-8 -*-
import os
import sys

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
if PLUGIN_DIR not in sys.path:
    sys.path.insert(0, PLUGIN_DIR)

from Plugins.Plugin import PluginDescriptor
from Screens.Screen import Screen
from Screens.MessageBox import MessageBox
from Components.ActionMap import ActionMap
from Components.Label import Label
from Components.MenuList import MenuList
from Components.Sources.StaticText import StaticText
from enigma import eTimer
from __init__ import PLUGIN_NAME, PLUGIN_VERSION, PLUGIN_DESC
from config_store import load_config, save_config, is_suspicious_vpn_ip
from service_control import (
    is_daemon_running,
    get_live_status,
    service_cmd,
    reload_enigma2_bouquets,
)
from bouquet_watcher import BouquetWatcher
from config_screen import IPTVLineShareConfigScreen
from bouquet_screen import IPTVLineShareBouquetsScreen
from slave_push_screen import IPTVLineShareSlavePushScreen
from log_screen import IPTVLineShareLogScreen


class EnigmaBouquetWatcherController:
    """Runs BouquetWatcher polling safely inside Enigma2's main thread."""

    def __init__(self):
        self.watcher = None
        self.timer = None
        self.running = False

    def start(self):
        if self.running:
            return
        if self.watcher is None:
            self.watcher = BouquetWatcher(
                on_reload_enigma2=reload_enigma2_bouquets,
                run_async=True,
                check_on_startup=True,
            )
        if self.timer is None:
            self.timer = eTimer()
            self.timer.callback.append(self._on_tick)
        self.timer.start(2000, False)
        self.running = True

    def stop(self):
        if self.timer is not None:
            try:
                self.timer.stop()
            except Exception:
                pass
        self.running = False

    def notify_config_changed(self):
        if self.watcher is not None:
            self.watcher.invalidate_config()

    def _on_tick(self):
        if self.watcher is not None:
            self.watcher.poll()


WATCHER_CONTROLLER = EnigmaBouquetWatcherController()


class IPTVLineShareMainScreen(Screen):
    skin = """
    <screen name="IPTVLineShareMainScreen" position="center,center" size="980,600" title="IPTVLineShare - Control Panel">
        <widget name="status" position="25,18" size="930,165" font="Regular;21" />
        <widget name="menu" position="25,195" size="930,315" itemHeight="40" scrollbarMode="showOnDemand" />
        <widget source="key_red" render="Label" position="30,530" size="200,40" font="Regular;21" foregroundColor="#ff4444" halign="center" />
        <widget source="key_green" render="Label" position="260,530" size="220,40" font="Regular;21" foregroundColor="#44ff44" halign="center" />
    </screen>
    """

    def __init__(self, session):
        Screen.__init__(self, session)
        self["status"] = Label("Loading status...")
        self["key_red"] = StaticText("Exit")
        self["key_green"] = StaticText("Settings")
        self["menu"] = MenuList([
            ("Enable / Disable Relay now", "toggle"),
            ("Restart Relay daemon", "restart"),
            ("Configure Devices (Slaves 1-3) & Sync Policy", "config"),
            ("Manage Bouquets (Switch Relay / Restore Direct)", "bouquets"),
            ("Push / Clean Slave Bouquets (Enigma2)", "slave_push"),
            ("View Live Activity Log", "log"),
            ("Show Slave URLs (Mirror / Bouquet / M3U)", "urls"),
        ])

        self.timer = eTimer()
        self.timer.callback.append(self.update_status)
        self.timer.start(2500, False)

        self["actions"] = ActionMap(["OkCancelActions", "ColorActions"], {
            "cancel": self.close_screen,
            "red": self.close_screen,
            "green": self.open_config,
            "ok": self.run_selected,
        }, -2)
        self.onLayoutFinish.append(self.update_status)

    def close_screen(self):
        self.timer.stop()
        self.close()

    def update_status(self):
        cfg = load_config()
        port = int(cfg.get("port", 8888))
        master_ip = cfg.get("master_lan_ip", "")
        running = is_daemon_running()
        st = get_live_status(port) if running else None
        warn = "\nWARNING: Master IP looks like a VPN/loopback IP! Fix it in Settings." if is_suspicious_vpn_ip(master_ip) else ""
        bmx_auto = f"ON ({int(cfg.get('bouquet_debounce_sec', 10))}s)" if cfg.get("auto_convert_bmx", True) else "OFF"

        if st:
            ch = st.get("current_channel_id") or "Idle (line free)"
            cls = len(st.get("clients", []))
            mb = round(st.get("bytes_total", 0) / 1048576.0, 2)
            txt = (
                f"{PLUGIN_NAME} v{PLUGIN_VERSION} | Status: RUNNING (Port {port})\n"
                f"Master LAN IP: {master_ip} | Active channel: {ch} | Clients: {cls} | Traffic: {mb} MB\n"
                f"Policy: {cfg.get('sync_policy')} | Auto-BMX: {bmx_auto} | Mapped channels: {st.get('map_channels', 0)}{warn}"
            )
        else:
            txt = (
                f"{PLUGIN_NAME} v{PLUGIN_VERSION} | Status: STOPPED\n"
                f"Master LAN IP: {master_ip} | Auto-start: {'Yes' if cfg.get('enabled') else 'No'} | Auto-BMX: {bmx_auto}{warn}"
            )
        self["status"].setText(txt)

    def open_config(self):
        self.session.openWithCallback(self._on_config_closed, IPTVLineShareConfigScreen)

    def _on_config_closed(self, *args):
        WATCHER_CONTROLLER.notify_config_changed()
        self.update_status()

    def run_selected(self):
        cur = self["menu"].getCurrent()
        if not cur:
            return
        act = cur[1]
        cfg = load_config()
        if act == "toggle":
            if is_daemon_running():
                cfg["enabled"] = False
                save_config(cfg)
                service_cmd("stop")
            else:
                cfg["enabled"] = True
                save_config(cfg)
                service_cmd("start")
            WATCHER_CONTROLLER.notify_config_changed()
            self.update_status()
        elif act == "restart":
            service_cmd("restart")
            self.update_status()
        elif act == "config":
            self.open_config()
        elif act == "bouquets":
            self.session.openWithCallback(
                lambda *_: WATCHER_CONTROLLER.notify_config_changed(),
                IPTVLineShareBouquetsScreen,
            )
        elif act == "slave_push":
            self.session.open(IPTVLineShareSlavePushScreen)
        elif act == "log":
            self.session.open(IPTVLineShareLogScreen)
        elif act == "urls":
            ip = cfg.get("master_lan_ip", "127.0.0.1")
            port = int(cfg.get("port", 8888))
            msg = (
                f"Auto-generated URLs for your slave devices:\n\n"
                f"- Direct Mirror: http://{ip}:{port}/mirror.ts\n"
                f"- M3U Playlist (VLC / Smart TV): http://{ip}:{port}/slave.m3u\n"
                f"- Enigma2 Bouquet (.tv): http://{ip}:{port}/slave/bouquet.tv\n\n"
                f"Note: Make sure '{ip}' is your local router IP, NOT a VPN IP."
            )
            self.session.open(MessageBox, msg, MessageBox.TYPE_INFO)


def autostart(reason, **kwargs):
    if reason == 0:
        cfg = load_config()
        if cfg.get("enabled", True) and not is_daemon_running():
            service_cmd("start")
        if kwargs.get("session") is not None:
            WATCHER_CONTROLLER.start()
    elif reason == 1:
        WATCHER_CONTROLLER.stop()


def main(session, **kwargs):
    session.open(IPTVLineShareMainScreen)


def Plugins(**kwargs):
    return [
        PluginDescriptor(
            name=PLUGIN_NAME,
            description=PLUGIN_DESC,
            where=PluginDescriptor.WHERE_PLUGINMENU,
            fnc=main,
        ),
        PluginDescriptor(
            where=[PluginDescriptor.WHERE_AUTOSTART, PluginDescriptor.WHERE_SESSIONSTART],
            fnc=autostart,
        ),
    ]