# -*- coding: utf-8 -*-
import os
from Screens.Screen import Screen
from Components.ActionMap import ActionMap
from Components.ScrollLabel import ScrollLabel
from Components.Sources.StaticText import StaticText
from config_store import DEFAULT_LOG_FILE


class IPTVLineShareLogScreen(Screen):
    skin = """
    <screen name="IPTVLineShareLogScreen" position="center,center" size="1060,600" title="IPTVLineShare - Registro en vivo">
        <widget name="logtext" position="20,20" size="1020,500" font="Console;18" />
        <widget source="key_red" render="Label" position="30,540" size="200,40" font="Regular;22" foregroundColor="#ff4444" halign="center" />
        <widget source="key_green" render="Label" position="260,540" size="220,40" font="Regular;22" foregroundColor="#44ff44" halign="center" />
    </screen>
    """

    def __init__(self, session):
        Screen.__init__(self, session)
        self["key_red"] = StaticText("Cerrar")
        self["key_green"] = StaticText("Actualizar")
        self["logtext"] = ScrollLabel(self._read_log())
        self["actions"] = ActionMap(["OkCancelActions", "ColorActions", "DirectionActions"], {
            "cancel": self.close,
            "red": self.close,
            "green": self._reload,
            "up": self["logtext"].pageUp,
            "down": self["logtext"].pageDown,
        }, -2)

    def _read_log(self):
        if not os.path.exists(DEFAULT_LOG_FILE):
            return "Sin registros todavia en " + DEFAULT_LOG_FILE
        try:
            with open(DEFAULT_LOG_FILE, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()[-120:]
            return "".join(lines) or "(Log vacio)"
        except Exception as e:
            return f"Error leyendo log: {e}"

    def _reload(self):
        self["logtext"].setText(self._read_log())