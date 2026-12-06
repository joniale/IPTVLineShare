# -*- coding: utf-8 -*-
from Screens.Screen import Screen
from Screens.MessageBox import MessageBox
from Components.ActionMap import ActionMap
from Components.ConfigList import ConfigListScreen
from Components.Sources.StaticText import StaticText
from Components.config import (
    getConfigListEntry,
    ConfigYesNo,
    ConfigText,
    ConfigInteger,
    ConfigSelection,
)

from config_store import load_config, save_config
from service_control import reload_daemon_config, is_daemon_running, service_cmd


class IPTVLineShareConfigScreen(ConfigListScreen, Screen):
    skin = """
    <screen name="IPTVLineShareConfigScreen" position="center,center" size="980,620" title="IPTVLineShare - Configuracion">
        <widget name="config" position="20,20" size="940,510" scrollbarMode="showOnDemand" itemHeight="34" />
        <widget source="key_red" render="Label" position="30,555" size="200,40" font="Regular;22" foregroundColor="#ff4444" halign="center" valign="center" />
        <widget source="key_green" render="Label" position="260,555" size="200,40" font="Regular;22" foregroundColor="#44ff44" halign="center" valign="center" />
    </screen>
    """

    def __init__(self, session):
        Screen.__init__(self, session)
        self.cfg = load_config()
        self["key_red"] = StaticText("Cancelar")
        self["key_green"] = StaticText("Guardar")

        self.c_enabled = ConfigYesNo(default=bool(self.cfg.get("enabled", True)))
        self.c_port = ConfigInteger(default=int(self.cfg.get("port", 8888)), limits=(1024, 65535))
        self.c_master_ip = ConfigText(default=str(self.cfg.get("master_lan_ip", "192.168.1.100")), fixed_size=False)
        self.c_policy = ConfigSelection(
            default=self.cfg.get("sync_policy", "bidirectional"),
            choices=[
                ("bidirectional", "Bidireccional (todos pueden zapear)"),
                ("slave_when_standby", "Esclavos solo si Master en Standby"),
                ("master_only", "Solo Master manda (Espejo estricto)"),
            ],
        )
        self.c_audio = ConfigSelection(default=self.cfg.get("audio_codec", "copy"), choices=[("copy", "copy (original)"), ("aac", "aac (recodificar)")])
        self.c_watchdog = ConfigInteger(default=int(self.cfg.get("watchdog_sec", 8)), limits=(3, 60))
        self.c_mirror_name = ConfigText(default=str(self.cfg.get("mirror_channel_name", "ESPEJO SALON (Master)")), fixed_size=False)
        self.c_watch_sat = ConfigYesNo(default=bool(self.cfg.get("mirror_watch_sat", True)))

        self.slave_widgets = []
        for idx, sl in enumerate(self.cfg["slaves"]):
            self.slave_widgets.append({
                "enabled": ConfigYesNo(default=bool(sl.get("enabled", False))),
                "name": ConfigText(default=str(sl.get("name", f"Esclavo {idx+1}")), fixed_size=False),
                "ip": ConfigText(default=str(sl.get("ip", "")), fixed_size=False),
                "type": ConfigSelection(default=sl.get("type", "enigma2"), choices=[("enigma2", "Enigma2 (OpenWebif)"), ("passive", "Pasivo (VLC / Smart TV)")]),
                "zap_master": ConfigYesNo(default=bool(sl.get("allow_zap_master", False))),
            })

        self.list = []
        ConfigListScreen.__init__(self, self.list, session=self.session)
        self._build_list()

        self["actions"] = ActionMap(["SetupActions", "ColorActions"], {
            "red": self.close,
            "cancel": self.close,
            "green": self.save_all,
        }, -2)

    def _build_list(self):
        self.list = [
            getConfigListEntry("Activar servicio Relay", self.c_enabled),
            getConfigListEntry("Puerto HTTP del Relay", self.c_port),
            getConfigListEntry("IP LAN de este receptor (Master)", self.c_master_ip),
            getConfigListEntry("Politica de sincronizacion", self.c_policy),
            getConfigListEntry("Codec de audio FFmpeg", self.c_audio),
            getConfigListEntry("Watchdog anticuielgues (segundos)", self.c_watchdog),
            getConfigListEntry("Nombre del canal Espejo", self.c_mirror_name),
            getConfigListEntry("Sincronizar Espejo si Master ve Satelite", self.c_watch_sat),
        ]
        for idx, sw in enumerate(self.slave_widgets):
            n = idx + 1
            self.list.extend([
                getConfigListEntry(f"--- Esclavo {n}: Activo ---", sw["enabled"]),
                getConfigListEntry(f"Esclavo {n}: Nombre", sw["name"]),
                getConfigListEntry(f"Esclavo {n}: Direccion IP", sw["ip"]),
                getConfigListEntry(f"Esclavo {n}: Tipo dispositivo", sw["type"]),
                getConfigListEntry(f"Esclavo {n}: Permitir zapear al Master", sw["zap_master"]),
            ])
        self["config"].list = self.list
        self["config"].l.setList(self.list)

    def save_all(self):
        self.cfg["enabled"] = bool(self.c_enabled.value)
        self.cfg["port"] = int(self.c_port.value)
        self.cfg["master_lan_ip"] = self.c_master_ip.value.strip()
        self.cfg["sync_policy"] = self.c_policy.value
        self.cfg["audio_codec"] = self.c_audio.value
        self.cfg["watchdog_sec"] = int(self.c_watchdog.value)
        self.cfg["mirror_channel_name"] = self.c_mirror_name.value.strip()
        self.cfg["mirror_watch_sat"] = bool(self.c_watch_sat.value)

        for idx, sw in enumerate(self.slave_widgets):
            self.cfg["slaves"][idx]["enabled"] = bool(sw["enabled"].value)
            self.cfg["slaves"][idx]["name"] = sw["name"].value.strip()
            self.cfg["slaves"][idx]["ip"] = sw["ip"].value.strip()
            self.cfg["slaves"][idx]["type"] = sw["type"].value
            self.cfg["slaves"][idx]["allow_zap_master"] = bool(sw["zap_master"].value)

        save_config(self.cfg)
        if self.cfg["enabled"]:
            if is_daemon_running():
                reload_daemon_config(self.cfg["port"])
            else:
                service_cmd("start")
        else:
            service_cmd("stop")

        self.session.open(MessageBox, "Configuracion guardada correctamente.", MessageBox.TYPE_INFO, timeout=2)
        self.close()