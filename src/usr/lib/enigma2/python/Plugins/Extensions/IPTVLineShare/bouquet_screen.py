# -*- coding: utf-8 -*-
from Screens.Screen import Screen
from Screens.MessageBox import MessageBox
from Components.ActionMap import ActionMap
from Components.MenuList import MenuList
from Components.Sources.StaticText import StaticText
from config_store import load_config, DEFAULT_BACKUP_DIR
from bouquet_manager import list_iptv_bouquets, enable_relay_for_bouquets, restore_direct_bouquets
from service_control import reload_enigma2_bouquets, reload_daemon_config


class IPTVLineShareBouquetsScreen(Screen):
    skin = """
    <screen name="IPTVLineShareBouquetsScreen" position="center,center" size="980,580" title="IPTVLineShare - Bouquet Manager">
        <widget name="list" position="20,20" size="940,460" scrollbarMode="showOnDemand" itemHeight="36" />
        <widget source="key_red" render="Label" position="20,510" size="220,40" font="Regular;21" foregroundColor="#ff4444" halign="center" />
        <widget source="key_green" render="Label" position="260,510" size="260,40" font="Regular;21" foregroundColor="#44ff44" halign="center" />
        <widget source="key_yellow" render="Label" position="540,510" size="260,40" font="Regular;21" foregroundColor="#ffff44" halign="center" />
    </screen>
    """

    def __init__(self, session):
        Screen.__init__(self, session)
        self.cfg = load_config()
        self["key_red"] = StaticText("Close")
        self["key_green"] = StaticText("Switch to Relay Mode")
        self["key_yellow"] = StaticText("Restore Direct Mode")
        self["list"] = MenuList([])
        self.bouquets = []
        self._refresh()

        self["actions"] = ActionMap(["OkCancelActions", "ColorActions"], {
            "cancel": self.close,
            "red": self.close,
            "green": self.convert_selected,
            "yellow": self.restore_selected,
        }, -2)

    def _refresh(self):
        self.bouquets = list_iptv_bouquets()
        items = []
        for b in self.bouquets:
            tag = "[RELAY]" if b["is_relay"] else "[DIRECT]"
            items.append((f"{tag}  {b['name']}  ({b['file']})", b))
        if not items:
            items.append(("No IPTV bouquets found in /etc/enigma2", None))
        self["list"].setList(items)

    def convert_selected(self):
        cur = self["list"].getCurrent()
        if not cur or not cur[1]:
            return
        b = cur[1]
        conv, total = enable_relay_for_bouquets(
            [b["path"]],
            int(self.cfg.get("port", 8888)),
            self.cfg.get("master_lan_ip", "127.0.0.1"),
            self.cfg.get("channel_map_file"),
            DEFAULT_BACKUP_DIR,
        )
        reload_enigma2_bouquets()
        reload_daemon_config(int(self.cfg.get("port", 8888)))
        self._refresh()
        self.session.open(
            MessageBox,
            f"Bouquet switched to Relay mode ({conv} updated, {total} channels mapped).",
            MessageBox.TYPE_INFO,
            timeout=3,
        )

    def restore_selected(self):
        cur = self["list"].getCurrent()
        if not cur or not cur[1]:
            return
        b = cur[1]
        res = restore_direct_bouquets([b["path"]], self.cfg.get("channel_map_file"), DEFAULT_BACKUP_DIR)
        reload_enigma2_bouquets()
        self._refresh()
        self.session.open(
            MessageBox,
            f"Bouquet restored to Direct mode ({res}).",
            MessageBox.TYPE_INFO,
            timeout=3,
        )