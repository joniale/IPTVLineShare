# -*- coding: utf-8 -*-
from Screens.Screen import Screen
from Screens.MessageBox import MessageBox
from Components.ActionMap import ActionMap
from Components.ConfigList import ConfigListScreen
from Components.Label import Label
from Components.Sources.StaticText import StaticText
from Components.config import (
    getConfigListEntry,
    ConfigYesNo,
    ConfigText,
    ConfigInteger,
    ConfigSelection,
)
try:
    from Components.config import ConfigPassword
except ImportError:
    ConfigPassword = ConfigText

from config_store import (
    load_config,
    save_config,
    detect_lan_ip,
    is_suspicious_vpn_ip,
)
from service_control import reload_daemon_config, is_daemon_running, service_cmd


class IPTVLineShareConfigScreen(ConfigListScreen, Screen):
    skin = """
    <screen name="IPTVLineShareConfigScreen" position="center,center" size="1020,660" title="IPTVLineShare - Settings">
        <widget name="hint" position="20,12" size="980,68" font="Regular;19" foregroundColor="#ffcc44" valign="center" />
        <widget name="config" position="20,88" size="980,490" scrollbarMode="showOnDemand" itemHeight="34" />
        <widget source="key_red" render="Label" position="20,595" size="220,40" font="Regular;22" foregroundColor="#ff4444" halign="center" valign="center" />
        <widget source="key_green" render="Label" position="260,595" size="220,40" font="Regular;22" foregroundColor="#44ff44" halign="center" valign="center" />
        <widget source="key_blue" render="Label" position="500,595" size="340,40" font="Regular;22" foregroundColor="#4499ff" halign="center" valign="center" />
    </screen>
    """

    def __init__(self, session):
        Screen.__init__(self, session)
        self.cfg = load_config()
        self["hint"] = Label(
            "IMPORTANT: 'Master LAN IP' MUST be your local router IP (e.g. 192.168.1.169), "
            "NEVER your VPN tunnel IP (e.g. 172.20.x.x / tun0), otherwise slave devices cannot connect!"
        )
        self["key_red"] = StaticText("Cancel")
        self["key_green"] = StaticText("Save")
        self["key_blue"] = StaticText("Auto-Detect LAN IP")

        self.c_enabled = ConfigYesNo(default=bool(self.cfg.get("enabled", True)))
        self.c_port = ConfigInteger(default=int(self.cfg.get("port", 8888)), limits=(1024, 65535))
        self.c_master_ip = ConfigText(default=str(self.cfg.get("master_lan_ip", "192.168.1.169")), fixed_size=False)
        self.c_policy = ConfigSelection(
            default=self.cfg.get("sync_policy", "bidirectional"),
            choices=[
                ("bidirectional", "Bidirectional (all devices can zap)"),
                ("slave_when_standby", "Slaves zap only when Master is in Standby"),
                ("master_only", "Master only (strict mirror)"),
            ],
        )
        self.c_audio = ConfigSelection(
            default=self.cfg.get("audio_codec", "copy"),
            choices=[("copy", "copy (original)"), ("aac", "aac (transcode)")],
        )
        self.c_watchdog = ConfigInteger(default=int(self.cfg.get("watchdog_sec", 18)), limits=(3, 60))
        self.c_mirror_name = ConfigText(default=str(self.cfg.get("mirror_channel_name", "MIRROR LIVING ROOM (Master)")), fixed_size=False)
        self.c_watch_sat = ConfigYesNo(default=bool(self.cfg.get("mirror_watch_sat", True)))
        self.c_auto_bmx = ConfigYesNo(default=bool(self.cfg.get("auto_convert_bmx", True)))
        self.c_debounce = ConfigInteger(default=int(self.cfg.get("bouquet_debounce_sec", 10)), limits=(5, 60))
        self.c_auto_slave_push = ConfigSelection(
            default=self.cfg.get("auto_sync_slaves_mode", "off"),
            choices=[
                ("off", "Off (update Master only)"),
                ("mirror_only", "Push Mirror Only"),
                ("mirror_and_iptv", "Push Mirror + IPTV Bouquets"),
            ],
        )

        self.slave_widgets = []
        for idx, sl in enumerate(self.cfg["slaves"]):
            self.slave_widgets.append({
                "enabled": ConfigYesNo(default=bool(sl.get("enabled", False))),
                "name": ConfigText(default=str(sl.get("name", f"Slave {idx+1}")), fixed_size=False),
                "ip": ConfigText(default=str(sl.get("ip", "")), fixed_size=False),
                "type": ConfigSelection(
                    default=sl.get("type", "enigma2"),
                    choices=[("enigma2", "Enigma2 (OpenWebif)"), ("passive", "Passive (VLC / Smart TV)")],
                ),
                "zap_master": ConfigYesNo(default=bool(sl.get("allow_zap_master", False))),
                "ftp_user": ConfigText(default=str(sl.get("ftp_user", "root")), fixed_size=False),
                "ftp_pass": ConfigPassword(default=str(sl.get("ftp_pass", "")), fixed_size=False),
            })

        self.list = []
        ConfigListScreen.__init__(self, self.list, session=self.session)
        self._build_list()

        self["actions"] = ActionMap(["SetupActions", "ColorActions"], {
            "red": self.close,
            "cancel": self.close,
            "green": self.save_all,
            "blue": self.auto_detect_ip,
        }, -2)

    def _build_list(self):
        self.list = [
            getConfigListEntry("Enable Relay Service", self.c_enabled),
            getConfigListEntry("Relay HTTP Port", self.c_port),
            getConfigListEntry("Master LAN IP (Local Router IP, NOT VPN!)", self.c_master_ip),
            getConfigListEntry("Sync Policy", self.c_policy),
            getConfigListEntry("FFmpeg Audio Codec", self.c_audio),
            getConfigListEntry("Watchdog Freeze Timeout (seconds)", self.c_watchdog),
            getConfigListEntry("Mirror Channel Name", self.c_mirror_name),
            getConfigListEntry("Sync Mirror when Master watches Satellite", self.c_watch_sat),
            getConfigListEntry("Auto-Convert Updated IPTV Bouquets (BMX)", self.c_auto_bmx),
            getConfigListEntry("Bouquet Settle Delay (seconds)", self.c_debounce),
            getConfigListEntry("Auto-Push Bouquets to Slaves on Update", self.c_auto_slave_push),
        ]
        for idx, sw in enumerate(self.slave_widgets):
            n = idx + 1
            self.list.extend([
                getConfigListEntry(f"--- Slave {n}: Enabled ---", sw["enabled"]),
                getConfigListEntry(f"Slave {n}: Name", sw["name"]),
                getConfigListEntry(f"Slave {n}: LAN IP Address", sw["ip"]),
                getConfigListEntry(f"Slave {n}: Device Type", sw["type"]),
                getConfigListEntry(f"Slave {n}: Allow Zap Master", sw["zap_master"]),
                getConfigListEntry(f"Slave {n}: FTP User", sw["ftp_user"]),
                getConfigListEntry(f"Slave {n}: FTP Password", sw["ftp_pass"]),
            ])
        self["config"].l.setList(self.list)

    def auto_detect_ip(self):
        detected = detect_lan_ip()
        self.c_master_ip.value = detected
        self._build_list()
        self.session.open(
            MessageBox,
            f"Detected local LAN IP (ignoring VPN tunnels): {detected}\nVerify it matches your home router subnet (e.g. 192.168.x.x).",
            MessageBox.TYPE_INFO,
            timeout=4,
        )

    def save_all(self):
        chosen_ip = self.c_master_ip.value.strip()
        if is_suspicious_vpn_ip(chosen_ip):
            self.session.openWithCallback(
                self._confirm_save_anyway,
                MessageBox,
                f"WARNING: '{chosen_ip}' looks like a VPN tunnel or loopback IP, NOT your home router LAN IP!\n\n"
                f"Slave boxes will NOT reach the mirror stream if a VPN IP is used.\nSave anyway?",
                MessageBox.TYPE_YESNO,
                default=False,
            )
            return
        self._commit_save()

    def _confirm_save_anyway(self, confirmed):
        if confirmed:
            self._commit_save()

    def _commit_save(self):
        self.cfg["enabled"] = bool(self.c_enabled.value)
        self.cfg["port"] = int(self.c_port.value)
        self.cfg["master_lan_ip"] = self.c_master_ip.value.strip()
        self.cfg["sync_policy"] = self.c_policy.value
        self.cfg["audio_codec"] = self.c_audio.value
        self.cfg["watchdog_sec"] = int(self.c_watchdog.value)
        self.cfg["mirror_channel_name"] = self.c_mirror_name.value.strip()
        self.cfg["mirror_watch_sat"] = bool(self.c_watch_sat.value)
        self.cfg["auto_convert_bmx"] = bool(self.c_auto_bmx.value)
        self.cfg["bouquet_debounce_sec"] = int(self.c_debounce.value)
        self.cfg["auto_sync_slaves_mode"] = self.c_auto_slave_push.value

        for idx, sw in enumerate(self.slave_widgets):
            self.cfg["slaves"][idx]["enabled"] = bool(sw["enabled"].value)
            self.cfg["slaves"][idx]["name"] = sw["name"].value.strip()
            self.cfg["slaves"][idx]["ip"] = sw["ip"].value.strip()
            self.cfg["slaves"][idx]["type"] = sw["type"].value
            self.cfg["slaves"][idx]["allow_zap_master"] = bool(sw["zap_master"].value)
            self.cfg["slaves"][idx]["ftp_user"] = sw["ftp_user"].value.strip() or "root"
            self.cfg["slaves"][idx]["ftp_pass"] = sw["ftp_pass"].value

        save_config(self.cfg)
        if self.cfg["enabled"]:
            if is_daemon_running():
                reload_daemon_config(self.cfg["port"])
            else:
                service_cmd("start")
        else:
            service_cmd("stop")

        self.session.open(MessageBox, "Settings saved successfully.", MessageBox.TYPE_INFO, timeout=2)
        self.close()