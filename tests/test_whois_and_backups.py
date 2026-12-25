# -*- coding: utf-8 -*-
import os
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# EDMC modules are only present inside the plugin host.
if "config" not in sys.modules:
    _edmc_config = types.ModuleType("config")
    _edmc_config.appname = "EDMarketConnector"
    sys.modules["config"] = _edmc_config
if "myNotebook" not in sys.modules:
    sys.modules["myNotebook"] = types.ModuleType("myNotebook")

import commander_history  # noqa: E402
import load  # noqa: E402


class WhoisResult(unittest.TestCase):
    def test_failed_lookup_shows_nothing(self):
        with patch.object(load, "announce_pvp_whois") as announce:
            load.on_whois_result("error", {"name": "Test"})
            announce.assert_not_called()

    def test_real_results_are_shown(self):
        with patch.object(load, "announce_pvp_whois") as announce:
            load.on_whois_result("ok", {"name": "Test", "kills": 3, "deaths": 1})
            announce.assert_called_once_with("ok", "Test", 3, 1, False)
            announce.reset_mock()
            load.on_whois_result("unknown", {"name": "Test"})
            announce.assert_called_once()


class BackupRotation(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.manager = commander_history.CommanderHistoryManager()
        self.manager.plugin_dir = folder.name
        self.manager.json_file_path = os.path.join(folder.name, "seen_commanders.json")
        with open(self.manager.json_file_path, "w", encoding="utf-8") as handle:
            handle.write("{}")
        os.makedirs(self.manager.backup_dir)

    def add(self, *names):
        for name in names:
            with open(os.path.join(self.manager.backup_dir, name), "w", encoding="utf-8") as handle:
                handle.write("{}")

    def test_restarts_do_not_push_out_earlier_days(self):
        self.add("seen_commanders-20200101-080000.json", "seen_commanders-20200101-090000.json")
        self.add(*(f"seen_commanders-20200102-1000{i:02d}.json" for i in range(15)))
        self.manager.backup_seen_commanders()
        names = self.manager._backup_names()
        self.assertIn("seen_commanders-20200101-080000.json", names)
        self.assertNotIn("seen_commanders-20200101-090000.json", names)
        self.assertIn("seen_commanders-20200102-100000.json", names)
        # The newest 10 (today's copy included), plus the first copy of each earlier day.
        self.assertEqual(len(names), 12)

    def test_old_days_are_removed_and_manual_copies_stay(self):
        manual = "seen_commanders-manual-20190101-080000.json"
        self.add(manual, *(f"seen_commanders-202001{day:02d}-080000.json" for day in range(1, 31)))
        self.manager.backup_seen_commanders()
        self.assertEqual(len(self.manager._backup_names()), 14)
        self.assertTrue(os.path.isfile(os.path.join(self.manager.backup_dir, manual)))


if __name__ == "__main__":
    unittest.main()
