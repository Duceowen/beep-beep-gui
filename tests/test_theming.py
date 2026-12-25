# -*- coding: utf-8 -*-
import os
import re
import sys
import tkinter as tk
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

import theming  # noqa: E402
from gui import SeenCommandersGUI  # noqa: E402

DARK = {
    "background": "grey4", "foreground": "#00ff00", "activebackground": "#00ff00",
    "activeforeground": "grey4", "disabledforeground": "#00aa00", "highlight": "white",
}
LIGHT = {
    "background": "#f0f0f0", "foreground": "black", "activebackground": "#0078d7",
    "activeforeground": "white", "disabledforeground": "#6d6d6d", "highlight": "blue",
}


def edmc(colors):
    return patch.object(
        theming, "edmc_theme", types.SimpleNamespace(theme=types.SimpleNamespace(current=colors)),
    )


class Themes(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as err:
            self.skipTest(str(err))
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def test_named_colors_are_resolved(self):
        with edmc(DARK):
            colors = theming.palette(self.root)
        self.assertEqual(colors["background"], "#0a0a0a")
        self.assertEqual(colors["highlight"], "#ffffff")

    def test_text_is_readable_in_both_themes(self):
        for supplied in (DARK, LIGHT, {}):
            with edmc(supplied):
                c = theming.palette(self.root)
            for text, paper in (
                ("foreground", "background"), ("foreground", "selection"), ("foreground", "surface"),
                ("highlight", "here"), ("muted", "background"), ("activeforeground", "activebackground"),
            ):
                self.assertGreaterEqual(theming.contrast(c[text], c[paper]), 4, (supplied, text, paper))

    def test_open_window_follows_a_theme_change(self):
        gui = SeenCommandersGUI()
        popup = tk.Toplevel(self.root)
        gui.options_popup = popup
        label = tk.Label(popup, text="x")
        button = theming.set_role(tk.Button(popup, text="y"), "primary")
        for supplied, paper, fill in ((DARK, "#0a0a0a", "#00ff00"), (LIGHT, "#f0f0f0", "#0078d7")):
            with edmc(supplied):
                gui.retheme()
            self.assertEqual(label.cget("background"), paper)
            self.assertEqual(button.cget("background"), fill)

    def test_no_window_color_is_written_in_the_code(self):
        for name in ("gui.py", "theming.py", "naming_window.py"):
            with open(os.path.join(ROOT, name), encoding="utf8") as handle:
                self.assertEqual(re.findall(r"[\"']#[0-9a-fA-F]{3,8}[\"']", handle.read()), [], name)


class ListText(unittest.TestCase):
    def test_values_are_shown_in_full(self):
        self.assertEqual(SeenCommandersGUI._sound_text("neutral"), "Neutral")
        self.assertEqual(SeenCommandersGUI._sound_text("ganker"), "Ganker")
        self.assertEqual(SeenCommandersGUI._kills_text(0), "0")
        self.assertEqual(SeenCommandersGUI._kills_text(3), "3")


if __name__ == "__main__":
    unittest.main()
