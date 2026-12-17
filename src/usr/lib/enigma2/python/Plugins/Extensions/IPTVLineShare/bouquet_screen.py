# -*- coding: utf-8 -*-
from Screens.Screen import Screen
from Screens.MessageBox import MessageBox
from Components.ActionMap import ActionMap
from Components.MenuList import MenuList
from Components.Sources.StaticText import StaticText
from config_store import load_config, save_config, DEFAULT_BACKUP_DIR
from bouquet_manager import list_iptv_bouquets, enable_relay_for_bouquets, restore_direct_bouquets
from bouquet_watcher import sync_epg_channels_xml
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
        self.cfg = load_config()
        port = int(self.cfg.get("port", 8888))
        self.bouquets = list_iptv_bouquets(relay_port=port)
        items = []
        for b in self.bouquets:
            tag = "[RELAY]" if b["is_relay"] else "[DIRECT]"
            items.append((f"{tag}  {b['name']}  ({b['file']})", b))
        if not items:
            items.append(("No IPTV bouquets found in /etc/enigma2", None))
        self["list"].setList(items)

    def _mark_bouquet_mode(self, filename, relay_enabled):
        managed = list(self.cfg.get("managed_bouquets") or [])
        excluded = list(self.cfg.get("excluded_bouquets") or [])
        if relay_enabled:
            if filename not in managed:
                managed.append(filename)
            excluded = [x for x in excluded if x != filename]
        else:
            managed = [x for x in managed if x != filename]
            if filename not in excluded:
                excluded.append(filename)
        self.cfg["managed_bouquets"] = managed
        self.cfg["excluded_bouquets"] = excluded
        save_config(self.cfg)

    def convert_selected(self):
        cur = self["list"].getCurrent()
        if not cur or not cur[1]:
            return
        b = cur[1]
        port = int(self.cfg.get("port", 8888))
        map_file = self.cfg.get("channel_map_file")
        self._mark_bouquet_mode(b["file"], relay_enabled=True)
        conv, total = enable_relay_for_bouquets(
            [b["path"]],
            port,
            self.cfg.get("master_lan_ip", "127.0.0.1"),
            map_file,
            DEFAULT_BACKUP_DIR,
        )
        sync_epg_channels_xml(map_file, relay_port=port)
        reload_enigma2_bouquets()
        reload_daemon_config(port)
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
        self._mark_bouquet_mode(b["file"], relay_enabled=False)
        res = restore_direct_bouquets([b["path"]], self.cfg.get("channel_map_file"), DEFAULT_BACKUP_DIR)
        reload_enigma2_bouquets()
        self._refresh()
        self.session.open(
            MessageBox,
            f"Bouquet restored to Direct mode ({res}).",
            MessageBox.TYPE_INFO,
            timeout=3,
        )