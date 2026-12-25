# -*- coding: utf-8 -*-
import os
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# EDMC modules are only present inside the plugin host.
if "config" not in sys.modules:
    _edmc_config = types.ModuleType("config")
    _edmc_config.appname = "EDMarketConnector"
    sys.modules["config"] = _edmc_config
if "myNotebook" not in sys.modules:
    sys.modules["myNotebook"] = types.ModuleType("myNotebook")

import cooldown_timer  # noqa: E402
import load  # noqa: E402
import overlay_announcer as overlay  # noqa: E402

SHIP = cooldown_timer.IN_SHIP_FLAG
COOLING = SHIP | cooldown_timer.FSD_COOLDOWN_FLAG


class ReadyNotice(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.options = {"overlay_announce": True, "cooldown_timer": True}
        for p in (
            patch.object(overlay, "_send", self.sent.append),
            patch.object(overlay, "_initialised", True),
            patch.object(overlay.config, "get_config", lambda key, default=None: self.options.get(key, default)),
            patch.object(load, "gui_inst", types.SimpleNamespace(
                set_status_on_foot=lambda e: None, set_scanner_focus=lambda e: None)),
            patch.object(cooldown_timer, "_status_active", False),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(cooldown_timer.stop)
        self.addCleanup(overlay.stop_cooldown)
        load.on_cooldown_start("Bob", "1", 60.0)
        self.status(COOLING)

    def status(self, flags):
        load.dashboard_entry("Me", False, {"Flags": flags})

    def texts(self):
        return [m["text"] for m in self.sent]

    def test_cooldown_then_ready(self):
        self.assertEqual(self.texts(), ["FSD cooldown"])
        self.status(COOLING)
        self.assertEqual(self.texts(), ["FSD cooldown"])
        self.status(SHIP)
        self.assertEqual(self.texts(), ["FSD cooldown", "FSD ready"])
        self.assertEqual(self.sent[-1]["ttl"], overlay.READY_TTL)
        self.assertFalse(cooldown_timer.is_active())

    def test_late_refresh_does_not_replace_ready(self):
        generation = overlay._cooldown_generation
        self.status(SHIP)
        cooldown_timer.start("Bob", "1")
        overlay._cooldown_tick(generation)
        self.assertEqual(self.texts()[-1], "FSD ready")

    def test_death_or_menu_is_not_ready(self):
        self.status(0)
        self.assertNotIn("FSD ready", self.texts())
        self.assertEqual(self.texts()[-1], "")

    def test_kill_keeps_the_notice_until_the_drive_is_ready(self):
        history = MagicMock()
        history.take_journal_event.return_value = True
        with patch.object(load, "history_inst", history), patch.object(load, "gui_inst", MagicMock()), \
                patch.object(load, "location", MagicMock()), patch.object(load, "announce_pvp_kill"):
            load._journal_entry("Me", "Sol", {"event": "PVPKill", "Victim": "Bob"}, {})
        history.note_kill.assert_called_once_with("Bob")
        self.assertTrue(cooldown_timer.is_active())
        self.assertEqual(self.texts(), ["FSD cooldown"])
        self.status(SHIP)
        self.assertEqual(self.texts()[-1], "FSD ready")

    def test_ordinary_drop_says_nothing(self):
        cooldown_timer.stop()
        overlay.stop_cooldown()
        self.status(SHIP)
        self.sent.clear()
        with patch.dict(load._cooldown_context, {"at": 0.0, "used": True}):
            self.status(COOLING)
            self.status(SHIP)
        self.assertEqual(self.sent, [])

    def test_option_off_is_silent(self):
        self.sent.clear()
        self.options["cooldown_timer"] = False
        self.status(SHIP)
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
