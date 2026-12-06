# -*- coding: utf-8 -*-
from Screens.Screen import Screen
from Screens.MessageBox import MessageBox
from Screens.ChoiceBox import ChoiceBox
from Components.ActionMap import ActionMap
from Components.Label import Label
from Components.MenuList import MenuList
from Components.Sources.StaticText import StaticText
from config_store import load_config
from slave_sync import clean_slave_bouquets, push_master_bouquets


class IPTVLineShareSlavePushScreen(Screen):
    skin = """
    <screen name="IPTVLineShareSlavePushScreen" position="center,center" size="980,600" title="IPTVLineShare - Slave Bouquet Sync (FTP + OpenWebif)">
        <widget name="info" position="25,18" size="930,90" font="Regular;20" foregroundColor="#ffcc44" />
        <widget name="list" position="25,120" size="930,375" scrollbarMode="showOnDemand" itemHeight="40" />
        <widget source="key_red" render="Label" position="20,525" size="180,42" font="Regular;20" foregroundColor="#ff4444" halign="center" />
        <widget source="key_green" render="Label" position="210,525" size="230,42" font="Regular;20" foregroundColor="#44ff44" halign="center" />
        <widget source="key_yellow" render="Label" position="455,525" size="255,42" font="Regular;20" foregroundColor="#ffff44" halign="center" />
        <widget source="key_blue" render="Label" position="725,525" size="235,42" font="Regular;20" foregroundColor="#4499ff" halign="center" />
    </screen>
    """

    def __init__(self, session):
        Screen.__init__(self, session)
        self.cfg = load_config()
        self["info"] = Label(
            "Select an Enigma2 Slave box below. Cleaning old bouquets and pushing Master bouquets "
            "are separate actions (configure Slave FTP Password in Settings first)."
        )
        self["key_red"] = StaticText("Close")
        self["key_green"] = StaticText("Push Mirror Only")
        self["key_yellow"] = StaticText("Push Mirror + IPTV")
        self["key_blue"] = StaticText("Clean Slave Bouquets")
        self["list"] = MenuList([])
        self._refresh()

        self["actions"] = ActionMap(["OkCancelActions", "ColorActions"], {
            "cancel": self.close,
            "red": self.close,
            "green": self.push_mirror_only,
            "yellow": self.push_mirror_and_iptv,
            "blue": self.ask_clean_mode,
        }, -2)

    def _refresh(self):
        self.cfg = load_config()
        items = []
        for idx, sl in enumerate(self.cfg.get("slaves", [])):
            if sl.get("type") == "enigma2" and sl.get("ip"):
                st = "ENABLED" if sl.get("enabled") else "DISABLED"
                pw_ok = "FTP Pass set" if sl.get("ftp_pass") else "NO FTP Pass"
                items.append((f"[{st}] Slave {idx+1}: {sl.get('name')} ({sl.get('ip')}) | {pw_ok}", sl))
        if not items:
            items.append(("No Enigma2 slaves with IP configured in Settings", None))
        self["list"].setList(items)

    def _selected_slave(self):
        cur = self["list"].getCurrent()
        if not cur or not cur[1]:
            return None
        return cur[1]

    def push_mirror_only(self):
        sl = self._selected_slave()
        if not sl:
            return
        try:
            res = push_master_bouquets(self.cfg, sl, push_mode="mirror_only")
            self.session.open(
                MessageBox,
                f"Mirror bouquet pushed to {sl.get('name')} ({sl.get('ip')})!\n"
                f"Files: {', '.join(res['bouquets_pushed'])}",
                MessageBox.TYPE_INFO,
                timeout=4,
            )
        except Exception as e:
            self.session.open(MessageBox, f"Push failed: {e}", MessageBox.TYPE_ERROR)

    def push_mirror_and_iptv(self):
        sl = self._selected_slave()
        if not sl:
            return
        try:
            res = push_master_bouquets(self.cfg, sl, push_mode="mirror_and_iptv")
            self.session.open(
                MessageBox,
                f"Mirror + Master IPTV bouquets pushed to {sl.get('name')}!\n"
                f"Bouquets: {len(res['bouquets_pushed'])} | Channels: {res['channels']}",
                MessageBox.TYPE_INFO,
                timeout=4,
            )
        except Exception as e:
            self.session.open(MessageBox, f"Push failed: {e}", MessageBox.TYPE_ERROR)

    def ask_clean_mode(self):
        sl = self._selected_slave()
        if not sl:
            return
        choices = [
            ("Clean ONLY IPTV / Mirror / Remote bouquets (keep local Sat)", "iptv_remote"),
            ("Clean ALL bouquets (leave only empty Favourites)", "all"),
            ("Cancel", None),
        ]
        self.session.openWithCallback(
            lambda choice: self._confirm_clean(sl, choice),
            ChoiceBox,
            title=f"Clean bouquets on {sl.get('name')} ({sl.get('ip')})? Backup will be saved.",
            list=choices,
        )

    def _confirm_clean(self, sl, choice):
        if not choice or not choice[1]:
            return
        mode = choice[1]
        label = "ALL bouquets" if mode == "all" else "IPTV/Remote bouquets"
        self.session.openWithCallback(
            lambda ok: self._do_clean(sl, mode) if ok else None,
            MessageBox,
            f"Confirm deleting {label} on {sl.get('name')} ({sl.get('ip')})?\n"
            f"A backup will be stored in /etc/enigma2/iptvlineshare_backup/ on the slave.",
            MessageBox.TYPE_YESNO,
            default=False,
        )

    def _do_clean(self, sl, mode):
        try:
            res = clean_slave_bouquets(sl, clean_mode=mode, backup=True)
            self.session.open(
                MessageBox,
                f"Cleaned {len(res['deleted'])} bouquets on {sl.get('name')}.\n"
                f"Backup saved in: {res['backup_dir']}",
                MessageBox.TYPE_INFO,
                timeout=5,
            )
        except Exception as e:
            self.session.open(MessageBox, f"Clean failed: {e}", MessageBox.TYPE_ERROR)