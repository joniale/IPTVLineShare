# -*- coding: utf-8 -*-
import json
import os
import sys
import tempfile
import unittest

SRC_PLUGIN = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "src", "usr", "lib", "enigma2", "python", "Plugins", "Extensions", "IPTVLineShare")
)
sys.path.insert(0, SRC_PLUGIN)

import bouquet_manager
import bouquet_watcher
import config_store
import relay_daemon
import slave_sync


class FakeFTPTransport:
    """In-memory mock of FTPEnigma2Transport for unit tests."""

    def __init__(self, initial_files):
        self.files = dict(initial_files)
        self.backups = {}
        self.reloaded = 0

    def __call__(self, *args, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def list_files(self):
        return sorted(self.files.keys())

    def read_text(self, filename):
        return self.files.get(filename)

    def write_text(self, filename, content):
        self.files[filename] = content

    def delete_file(self, filename):
        self.files.pop(filename, None)

    def backup_files(self, filenames, backup_subdir):
        saved = 0
        for f in filenames:
            if f in self.files:
                self.backups[f"{backup_subdir}/{f}"] = self.files[f]
                saved += 1
        return saved, f"/etc/enigma2/{backup_subdir}"

    def reload_bouquets(self):
        self.reloaded += 1
        return "<e2state>True</e2state>"


class FakeClock:
    def __init__(self, initial=100.0):
        self.now = initial

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class TestIPTVLineShare(unittest.TestCase):
    def test_parse_linux_interfaces_ignores_vpn_tunnels(self):
        sample = (
            "1: lo inet 127.0.0.1/8 scope host lo\n"
            "2: eth0 inet 192.168.1.169/24 brd 192.168.1.255 scope global eth0\n"
            "6: tun0 inet 172.20.0.7/24 brd 172.20.0.255 scope global tun0\n"
        )
        lan_ips, vpn_ips = config_store.parse_linux_interfaces(sample)
        self.assertEqual(lan_ips, ["192.168.1.169"])
        self.assertIn("172.20.0.7", vpn_ips)

    def test_bouquet_roundtrip_direct_to_relay_and_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            bpath = os.path.join(tmp, "userbouquet.test.tv")
            map_file = os.path.join(tmp, "channel_map.json")
            bak_dir = os.path.join(tmp, "backups")
            original = (
                "#NAME Test IPTV\n"
                "#SERVICE 5002:0:1:2:ab95:261d:0:0:0:0:http%3A//example.com%3A80/live/user/pass/174995.ts:Channel 1\n"
            )
            with open(bpath, "w", encoding="utf-8") as f:
                f.write(original)

            conv, total = bouquet_manager.enable_relay_for_bouquets(
                [bpath], 8888, "192.168.1.169", map_file, bak_dir
            )
            self.assertEqual(conv, 1)
            self.assertEqual(total, 1)

            with open(bpath, "r", encoding="utf-8") as f:
                relayed = f.read()
            self.assertIn("http%3A//127.0.0.1%3A8888/live/174995.ts", relayed)

            with open(map_file, "r", encoding="utf-8") as f:
                cmap = json.load(f)
            self.assertEqual(cmap["174995"]["url"], "http://example.com:80/live/user/pass/174995.ts")

            restored = bouquet_manager.restore_direct_bouquets([bpath], map_file, bak_dir)
            self.assertEqual(restored, 1)
            with open(bpath, "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), original)

    def test_bouquet_watcher_debounce_bmx_and_epg_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            e2_dir = os.path.join(tmp, "enigma2")
            epg_dir = os.path.join(tmp, "epgimport")
            cfg_dir = os.path.join(e2_dir, "iptvlineshare")
            bak_dir = os.path.join(cfg_dir, "backups")
            os.makedirs(cfg_dir, exist_ok=True)
            os.makedirs(epg_dir, exist_ok=True)
            cfg_path = os.path.join(cfg_dir, "config.json")
            map_path = os.path.join(cfg_dir, "channel_map.json")
            log_path = os.path.join(tmp, "watcher.log")

            cfg = config_store.default_config()
            cfg["master_lan_ip"] = "192.168.1.169"
            cfg["port"] = 8888
            cfg["bouquet_debounce_sec"] = 10
            cfg["channel_map_file"] = map_path
            cfg["auto_convert_bmx"] = True
            config_store.save_config(cfg, cfg_path)

            sat_path = os.path.join(e2_dir, "userbouquet.sat_astra.tv")
            with open(sat_path, "w", encoding="utf-8") as f:
                f.write("#NAME Astra\n#SERVICE 1:0:19:2B8E:3F2:1:C00000:0:0:0::3sat HD\n")

            clock = FakeClock(100.0)
            reloads = {"enigma2": 0, "daemon": 0}
            watcher = bouquet_watcher.BouquetWatcher(
                enigma2_dir=e2_dir,
                epg_dir=epg_dir,
                config_path=cfg_path,
                backup_dir=bak_dir,
                log_file=log_path,
                on_reload_enigma2=lambda: reloads.__setitem__("enigma2", reloads["enigma2"] + 1),
                on_reload_daemon=lambda port: (reloads.__setitem__("daemon", reloads["daemon"] + 1), True)[1],
                now_fn=clock,
                run_async=False,
                check_on_startup=False,
            )

            # Simulate BMX writing first bouquet at t=102
            clock.advance(2.0)
            bmx_de = os.path.join(e2_dir, "userbouquet.bouquetmakerxtream_live_DE.tv")
            with open(bmx_de, "w", encoding="utf-8") as f:
                f.write(
                    "#NAME Germany\n"
                    "#SERVICE 5002:0:1:0:5928:261d:0:0:0:0:http%3A//tv.example%3A80/live/u/p/22824.m3u8:Das Erste HD DE\n"
                    "#SERVICE 5002:0:1:1:eba2:261d:0:0:0:0:http%3A//tv.example%3A80/live/u/p/125857.m3u8:Kabel Eins DE\n"
                )
            watcher.poll()
            self.assertEqual(reloads["enigma2"], 0)

            # After 6s (before 10s settle), BMX writes second bouquet and channels.xml -> resets debounce
            clock.advance(6.0)
            bmx_es = os.path.join(e2_dir, "userbouquet.bouquetmakerxtream_live_ES.tv")
            with open(bmx_es, "w", encoding="utf-8") as f:
                f.write(
                    "#NAME Spain\n"
                    "#SERVICE 5002:0:1:2:ab95:261d:0:0:0:0:http%3A//tv.example%3A80/live/u/p/174995.m3u8:DAZN MotoGP ES\n"
                )
            epg_xml = os.path.join(epg_dir, "bouquetmakerxtream.IPTVLuxus.channels.xml")
            with open(epg_xml, "w", encoding="utf-8") as f:
                f.write(
                    '<?xml version="1.0" encoding="utf-8"?>\n'
                    "<channels>\n"
                    '\t<channel id="DasErste.de">1:0:1:0:5928:261d:0:0:0:0:http%3a//example.m3u8</channel><!-- Das Erste HD DE -->\n'
                    '\t<channel id="KabelEins.de">1:0:1:1:eba2:261d:0:0:0:0:http%3a//example.m3u8</channel><!-- Kabel Eins DE -->\n'
                    "</channels>\n"
                )
            watcher.poll()
            self.assertEqual(reloads["enigma2"], 0)

            # 8s after second write -> still within 10s settle window, must NOT convert yet
            clock.advance(8.0)
            watcher.poll()
            self.assertEqual(reloads["enigma2"], 0)

            # +3s (total 11s quiet after last write) -> converts bouquets, syncs EPG XML, reloads daemon & Enigma2
            clock.advance(3.0)
            watcher.poll()
            self.assertEqual(reloads["daemon"], 1)
            self.assertEqual(reloads["enigma2"], 1)

            with open(bmx_de, "r", encoding="utf-8") as f:
                self.assertIn("http%3A//127.0.0.1%3A8888/live/22824.ts", f.read())
            with open(bmx_es, "r", encoding="utf-8") as f:
                self.assertIn("http%3A//127.0.0.1%3A8888/live/174995.ts", f.read())
            with open(sat_path, "r", encoding="utf-8") as f:
                self.assertIn("1:0:19:2B8E:3F2:1:C00000:0:0:0::3sat HD", f.read())

            with open(epg_xml, "r", encoding="utf-8") as f:
                epg_content = f.read()
            self.assertIn(
                '<channel id="DasErste.de">5002:0:1:0:5928:261d:0:0:0:0:http%3A//127.0.0.1%3A8888/live/22824.ts</channel><!-- Das Erste HD DE -->',
                epg_content,
            )
            self.assertIn(
                '<channel id="KabelEins.de">5002:0:1:1:eba2:261d:0:0:0:0:http%3A//127.0.0.1%3A8888/live/125857.ts</channel><!-- Kabel Eins DE -->',
                epg_content,
            )

            # Next poll must NOT re-trigger on watcher's own writes
            clock.advance(15.0)
            watcher.poll()
            self.assertEqual(reloads["enigma2"], 1)
            self.assertEqual(reloads["daemon"], 1)

            # Excluded bouquet must NOT be auto-converted if overwritten by BMX
            cfg["excluded_bouquets"] = ["userbouquet.bouquetmakerxtream_live_ES.tv"]
            config_store.save_config(cfg, cfg_path)
            watcher.invalidate_config()
            with open(bmx_es, "w", encoding="utf-8") as f:
                f.write(
                    "#NAME Spain\n"
                    "#SERVICE 5002:0:1:2:ab95:261d:0:0:0:0:http%3A//tv.example%3A80/live/u/p/174995.m3u8:DAZN MotoGP ES\n"
                )
            clock.advance(2.0)
            watcher.poll()
            clock.advance(11.0)
            watcher.poll()
            with open(bmx_es, "r", encoding="utf-8") as f:
                self.assertIn("http%3A//tv.example%3A80/live/u/p/174995.m3u8", f.read())

    def test_openwebif_unquote_parses_single_and_double_encoded_port(self):
        ow = relay_daemon.OpenWebifClient()
        for encoded_sref in (
            "5002:0:1:0:0:0:0:0:0:0:http%3A//127.0.0.1%3A8888/live/174995.ts:Channel",
            "5002:0:1:0:36DF:261D:0:0:0:0:http%253a//127.0.0.1%253a8888/live/14047.ts:SAT.1 FHD DE",
        ):
            ow.request = lambda ip, path, *a, sref=encoded_sref, **kw: (
                "<e2instandby>false</e2instandby>" if "powerstate" in path
                else f"<e2servicereference>{sref}</e2servicereference>"
            )
            st, val = ow.get_state("127.0.0.1", relay_port=8888)
            self.assertEqual(st, "iptv")
            self.assertIn(val, ("174995", "14047"))

    def test_slave_clean_all_and_push_mirror_only(self):
        tr = FakeFTPTransport({
            "bouquets.tv": (
                "#NAME User - bouquets (TV)\n"
                '#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "userbouquet.rcsc.tv" ORDER BY bouquet\n'
                '#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "userbouquet.favourites.tv" ORDER BY bouquet\n'
            ),
            "userbouquet.rcsc.tv": "#NAME Remote\n#SERVICE 1:0:1:1:1:1:C00000:0:0:0:http%3A//192.168.1.169%3A8001/x:Ch\n",
            "userbouquet.favourites.tv": "#NAME Favourites (TV)\n",
        })
        slave_cfg = {"name": "Duo", "ip": "192.168.1.184"}
        res_c = slave_sync.clean_slave_bouquets(slave_cfg, clean_mode="all", transport_factory=tr)
        self.assertEqual(res_c["deleted"], ["userbouquet.rcsc.tv"])
        self.assertTrue(len(tr.backups) >= 2)
        self.assertNotIn("userbouquet.rcsc.tv", tr.files)

        cfg = {"master_lan_ip": "192.168.1.169", "port": 8888, "mirror_channel_name": "ESPEJO SALON"}
        res_p = slave_sync.push_master_bouquets(cfg, slave_cfg, push_mode="mirror_only", transport_factory=tr)
        self.assertEqual(res_p["bouquets_pushed"], [slave_sync.MIRROR_BOUQUET_FILE])
        self.assertIn("http%3A//192.168.1.169%3A8888/mirror.ts", tr.files[slave_sync.MIRROR_BOUQUET_FILE])
        self.assertIn(slave_sync.MIRROR_BOUQUET_FILE, tr.files["bouquets.tv"])
        self.assertEqual(tr.reloaded, 2)

    def test_slave_clean_iptv_preserves_sat_and_push_converts_markers(self):
        tr = FakeFTPTransport({
            "bouquets.tv": (
                "#NAME User - bouquets (TV)\n"
                '#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "userbouquet.sat_local.tv" ORDER BY bouquet\n'
                '#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "userbouquet.bouquetmakerxtream_es.tv" ORDER BY bouquet\n'
            ),
            "userbouquet.sat_local.tv": "#NAME Astra\n#SERVICE 1:0:19:2B8E:3F2:1:C00000:0:0:0::3sat HD\n",
            "userbouquet.bouquetmakerxtream_es.tv": "#NAME Spain\n#SERVICE 4097:0:1:0:0:1:0:0:0:0:http%3A//192.168.1.169%3A8888/live/1.ts:Ch1\n",
        })
        slave_cfg = {"name": "Duo", "ip": "192.168.1.184"}
        res_c = slave_sync.clean_slave_bouquets(slave_cfg, clean_mode="iptv_remote", transport_factory=tr)
        self.assertEqual(res_c["deleted"], ["userbouquet.bouquetmakerxtream_es.tv"])
        self.assertIn("userbouquet.sat_local.tv", tr.files)

        with tempfile.TemporaryDirectory() as master_dir:
            with open(os.path.join(master_dir, "userbouquet.spain.tv"), "w", encoding="utf-8") as f:
                f.write(
                    "#NAME Spain\n"
                    "#SERVICE 5002:0:1:0:0:0:0:0:0:0:http%3A//127.0.0.1%3A8888/live/16532.ts:▬ Spain [ES] ▬\n"
                    "#SERVICE 5002:0:1:0:0:0:0:0:0:0:http%3A//127.0.0.1%3A8888/live/174995.ts:DAZN MotoGP ES\n"
                )
            cfg = {"master_lan_ip": "192.168.1.169", "port": 8888}
            res_p = slave_sync.push_master_bouquets(
                cfg, slave_cfg, push_mode="mirror_and_iptv",
                enigma2_dir=master_dir, transport_factory=tr
            )
            self.assertIn("userbouquet.iptvlineshare_spain.tv", res_p["bouquets_pushed"])
            spain_tv = tr.files["userbouquet.iptvlineshare_spain.tv"]
            self.assertIn("#SERVICE 1:64:0:0:0:0:0:0:0:0::▬ Spain [ES] ▬", spain_tv)
            self.assertIn("http%3A//192.168.1.169%3A8888/live/174995.ts:DAZN MotoGP ES", spain_tv)
            self.assertIn("userbouquet.sat_local.tv", tr.files["bouquets.tv"])


if __name__ == "__main__":
    unittest.main()