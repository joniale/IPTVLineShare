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
import config_store
import relay_daemon


class TestIPTVLineShare(unittest.TestCase):
    def test_bouquet_roundtrip_direct_to_relay_and_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            bpath = os.path.join(tmp, "userbouquet.test.tv")
            map_file = os.path.join(tmp, "channel_map.json")
            bak_dir = os.path.join(tmp, "backups")
            original = (
                "#NAME Test IPTV\n"
                "#SERVICE 5002:0:1:2:ab95:261d:0:0:0:0:http%3A//example.com%3A80/live/user/pass/174995.ts:Canal 1\n"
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

    def test_openwebif_unquote_parses_encoded_port(self):
        # Verifica la correccion del bug %3A8888
        ow = relay_daemon.OpenWebifClient()
        ow.request = lambda ip, path, *a, **kw: (
            "<e2instandby>false</e2instandby>" if "powerstate" in path
            else "<e2servicereference>5002:0:1:0:0:0:0:0:0:0:http%3A//127.0.0.1%3A8888/live/174995.ts:Canal</e2servicereference>"
        )
        st, val = ow.get_state("127.0.0.1", relay_port=8888)
        self.assertEqual(st, "iptv")
        self.assertEqual(val, "174995")


if __name__ == "__main__":
    unittest.main()