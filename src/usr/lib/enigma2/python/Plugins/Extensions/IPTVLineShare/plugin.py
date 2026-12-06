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
from config_store import load_config, save_config
from service_control import is_daemon_running, get_live_status, service_cmd
from config_screen import IPTVLineShareConfigScreen
from bouquet_screen import IPTVLineShareBouquetsScreen
from log_screen import IPTVLineShareLogScreen


class IPTVLineShareMainScreen(Screen):
    skin = """
    <screen name="IPTVLineShareMainScreen" position="center,center" size="980,580" title="IPTVLineShare - Panel de Control">
        <widget name="status" position="25,20" size="930,140" font="Regular;22" />
        <widget name="menu" position="25,180" size="930,320" itemHeight="40" scrollbarMode="showOnDemand" />
        <widget source="key_red" render="Label" position="30,520" size="200,40" font="Regular;21" foregroundColor="#ff4444" halign="center" />
        <widget source="key_green" render="Label" position="260,520" size="220,40" font="Regular;21" foregroundColor="#44ff44" halign="center" />
    </screen>
    """

    def __init__(self, session):
        Screen.__init__(self, session)
        self["status"] = Label("Cargando estado...")
        self["key_red"] = StaticText("Salir")
        self["key_green"] = StaticText("Configuracion")
        self["menu"] = MenuList([
            ("Activar / Desactivar Relay ahora", "toggle"),
            ("Reiniciar demonio Relay", "restart"),
            ("Configurar Dispositivos (Esclavos 1-3) y Sincronizacion", "config"),
            ("Gestionar Bouquets (Pasar a Relay / Restaurar Directo)", "bouquets"),
            ("Ver registro de actividad (Log en vivo)", "log"),
            ("Ver URLs para Esclavos (Bouquet / M3U)", "urls"),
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
        running = is_daemon_running()
        st = get_live_status(port) if running else None
        if st:
            ch = st.get("current_channel_id") or "Ninguno (linea libre)"
            cls = len(st.get("clients", []))
            mb = round(st.get("bytes_total", 0) / 1048576.0, 2)
            txt = (
                f"{PLUGIN_NAME} v{PLUGIN_VERSION} | Estado: ACTIVO (Puerto {port})\n"
                f"Canal actual: {ch} | Clientes conectados: {cls} | Trafico: {mb} MB\n"
                f"Politica: {cfg.get('sync_policy')} | Canales mapeados: {st.get('map_channels', 0)}"
            )
        else:
            txt = f"{PLUGIN_NAME} v{PLUGIN_VERSION} | Estado: DETENIDO\nHabilitado al arranque: {'Si' if cfg.get('enabled') else 'No'}"
        self["status"].setText(txt)

    def open_config(self):
        self.session.openWithCallback(lambda *_: self.update_status(), IPTVLineShareConfigScreen)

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
            self.update_status()
        elif act == "restart":
            service_cmd("restart")
            self.update_status()
        elif act == "config":
            self.open_config()
        elif act == "bouquets":
            self.session.open(IPTVLineShareBouquetsScreen)
        elif act == "log":
            self.session.open(IPTVLineShareLogScreen)
        elif act == "urls":
            ip = cfg.get("master_lan_ip", "127.0.0.1")
            port = int(cfg.get("port", 8888))
            msg = (
                f"URLs generadas automaticamente para tus esclavos:\n\n"
                f"- Espejo directo: http://{ip}:{port}/mirror.ts\n"
                f"- Lista M3U (VLC/SmartTV): http://{ip}:{port}/slave.m3u\n"
                f"- Bouquet Enigma2 (.tv): http://{ip}:{port}/slave/bouquet.tv"
            )
            self.session.open(MessageBox, msg, MessageBox.TYPE_INFO)


def autostart(reason, **kwargs):
    if reason == 0:
        cfg = load_config()
        if cfg.get("enabled", True) and not is_daemon_running():
            service_cmd("start")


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
            where=PluginDescriptor.WHERE_AUTOSTART,
            fnc=autostart,
        ),
    ]