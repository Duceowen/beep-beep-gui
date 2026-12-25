# -*- coding: utf-8 -*-
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from beep_beep_config import BeepBeepConfig  # noqa: E402


class MergedCooldownOption(unittest.TestCase):
    def load(self, saved):
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, "beepbeep_config.json"), "w", encoding="utf-8") as handle:
                json.dump(saved, handle)
            cfg = BeepBeepConfig()
            cfg.config = {}
            cfg.plugin_dir = folder
            cfg.load_config()
            return cfg

    def test_either_one_off_stays_off(self):
        for saved, shown in (
            ({}, True),
            ({"cooldown_timer": True, "cooldown_overlay": True}, True),
            ({"cooldown_overlay": False}, False),
            ({"cooldown_timer": True, "cooldown_overlay": False}, False),
            ({"cooldown_timer": False, "cooldown_overlay": True}, False),
        ):
            cfg = self.load(saved)
            self.assertIs(cfg.get_config("cooldown_timer", True), shown, saved)
            self.assertNotIn("cooldown_overlay", cfg.config)


if __name__ == "__main__":
    unittest.main()
