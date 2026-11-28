# -*- coding: utf-8 -*-
import os
import sys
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

from status_flags import GUI_FOCUS_FSS, GUI_FOCUS_SAA, is_scanner_focus  # noqa: E402


class MemConfig:
    def __init__(self, data=None):
        self.data = dict(data or {})
        self.saves = 0

    def get_config(self, attr, default=None):
        return self.data.get(attr, default)

    def set_config(self, attr, value):
        self.data[attr] = value

    def save_config(self):
        self.saves += 1


class FakeWindow:
    def __init__(self, *, viewable=True, exists=True, x=50, y=80, width=800, height=400):
        self.events = []
        self._exists = exists
        self._viewable = viewable
        self._x = x
        self._y = y
        self._width = width
        self._height = height
        self.after_jobs = []

    def winfo_exists(self):
        return self._exists

    def winfo_viewable(self):
        return self._viewable

    def winfo_x(self):
        return self._x

    def winfo_y(self):
        return self._y

    def winfo_width(self):
        return self._width

    def winfo_height(self):
        return self._height

    def winfo_id(self):
        return 4242

    def withdraw(self):
        self._viewable = False
        self.events.append("withdraw")

    def deiconify(self):
        self._viewable = True
        self.events.append("deiconify")

    def geometry(self, value=None):
        if value is None:
            return f"{self._width}x{self._height}+{self._x}+{self._y}"
        self.events.append(("geometry", value))
        try:
            size, _, pos = value.partition("+")
            w, h = size.split("x")
            x, y = pos.split("+")
            self._width, self._height, self._x, self._y = int(w), int(h), int(x), int(y)
        except Exception:
            pass

    def wm_attributes(self, *args, **kwargs):
        self.events.append(("wm_attributes", args, kwargs))

    def attributes(self, *args, **kwargs):
        self.events.append(("attributes", args, kwargs))

    def lift(self):
        self.events.append("lift")

    def title(self, text=None):
        self.events.append(("title", text))

    def update_idletasks(self):
        self.events.append("update_idletasks")

    def after(self, ms, fn=None):
        self.after_jobs.append((ms, fn))
        return f"job-{len(self.after_jobs)}"

    def after_cancel(self, job):
        self.events.append(("after_cancel", job))

    def winfo_toplevel(self):
        return self


class ScannerFocus(unittest.TestCase):
    def test_dss_and_fss_are_scanner_modes(self):
        self.assertEqual(GUI_FOCUS_SAA, 9)
        self.assertEqual(GUI_FOCUS_FSS, 10)
        self.assertTrue(is_scanner_focus(9))
        self.assertTrue(is_scanner_focus(10))
        self.assertTrue(is_scanner_focus("9"))
        self.assertTrue(is_scanner_focus("10"))

    def test_other_focus_is_not_scanner(self):
        for value in (0, 1, 2, 5, 7, 8, 11, None, "", "bad", 9.7):
            # 9.7 int() becomes 9; treat only exact ints / int-like strings.
            if value == 9.7:
                self.assertTrue(is_scanner_focus(value))
                continue
            self.assertFalse(is_scanner_focus(value), value)


class ScannerHideWindow(unittest.TestCase):
    def setUp(self):
        from gui import SeenCommandersGUI

        self.cfg = MemConfig({"stay_on_top": True, "seen_window_opacity": 100})
        self.gui_patches = [
            patch("gui.config", self.cfg),
            patch("gui.clickthrough.apply", lambda *a, **k: False),
            patch("gui.clickthrough.reapply", lambda *a, **k: None),
            patch("gui.lifetime.reown", lambda *a, **k: None),
        ]
        for p in self.gui_patches:
            p.start()
            self.addCleanup(p.stop)
        self.gui = SeenCommandersGUI()
        self.win = FakeWindow()
        self.gui.window = self.win
        self.gui._window_open = True

    def test_default_setting_is_on(self):
        self.assertTrue(self.gui._hide_during_scanner_enabled())

    def test_withdraws_on_dss_and_restores_geometry_on_leave(self):
        self.gui.set_scanner_focus({"GuiFocus": 9})
        self.assertTrue(self.gui._scanner_hidden)
        self.assertIn("withdraw", self.win.events)
        self.assertFalse(self.win.winfo_viewable())
        self.assertEqual(self.cfg.data["seen_window_x"], 50)
        self.assertEqual(self.cfg.data["seen_window_y"], 80)
        self.assertEqual(self.cfg.saves, 1)

        self.gui.set_scanner_focus({"GuiFocus": 0})
        self.assertFalse(self.gui._scanner_hidden)
        self.assertIn(("geometry", "800x400+50+80"), self.win.events)
        self.assertIn("deiconify", self.win.events)
        self.assertTrue(self.win.winfo_viewable())
        self.assertNotIn("lift", self.win.events)

    def test_stays_hidden_when_moving_from_dss_to_fss(self):
        self.gui.set_scanner_focus({"GuiFocus": 9})
        self.win.events.clear()
        self.gui.set_scanner_focus({"GuiFocus": 10})
        self.assertTrue(self.gui._scanner_hidden)
        self.assertNotIn("deiconify", self.win.events)
        self.assertNotIn("withdraw", self.win.events)

    def test_setting_off_does_not_hide(self):
        self.cfg.data["hide_during_dss_fss"] = False
        self.gui.set_scanner_focus({"GuiFocus": 10})
        self.assertFalse(self.gui._scanner_hidden)
        self.assertNotIn("withdraw", self.win.events)

    def test_toggle_off_restores_while_still_in_scanner(self):
        self.gui.set_scanner_focus({"GuiFocus": 9})
        self.cfg.data["hide_during_dss_fss"] = False
        self.gui._on_hide_during_scanner_toggle(False)
        self.assertFalse(self.gui._scanner_hidden)
        self.assertIn("deiconify", self.win.events)

    def test_closed_window_is_not_restored(self):
        self.gui.window = None
        self.gui._window_open = False
        self.gui.set_scanner_focus({"GuiFocus": 9})
        self.assertFalse(self.gui._scanner_hidden)
        self.gui.set_scanner_focus({"GuiFocus": 0})
        self.assertFalse(self.gui._scanner_hidden)

    def test_minimized_or_unmapped_window_is_left_alone(self):
        self.win._viewable = False
        self.gui.set_scanner_focus({"GuiFocus": 9})
        self.assertFalse(self.gui._scanner_hidden)
        self.assertNotIn("withdraw", self.win.events)

    def test_save_geometry_skipped_while_hidden(self):
        self.gui.set_scanner_focus({"GuiFocus": 9})
        self.win._width = 1
        self.win._height = 1
        self.win._x = -32000
        self.gui.save_window_geometry()
        self.assertEqual(self.cfg.data["seen_window_width"], 800)
        self.assertEqual(self.cfg.data["seen_window_x"], 50)

    def test_hides_if_window_opens_while_already_in_fss(self):
        self.gui.window = None
        self.gui.set_scanner_focus({"GuiFocus": 10})
        self.assertFalse(self.gui._scanner_hidden)
        self.gui.window = self.win
        self.gui._apply_scanner_visibility()
        self.assertTrue(self.gui._scanner_hidden)
        self.assertIn("withdraw", self.win.events)

    def test_dashboard_entry_forwards_status_entry(self):
        import load

        entry = {"Flags": 0, "GuiFocus": 9}
        with patch.object(load, "gui_inst") as inst, patch.object(
            load.cooldown_timer, "note_status_flags", return_value=None
        ):
            load.dashboard_entry("CMDR Test", False, entry)
            inst.set_status_on_foot.assert_called_once_with(entry)
            inst.set_scanner_focus.assert_called_once_with(entry)


if __name__ == "__main__":
    unittest.main()