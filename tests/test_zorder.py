"""Dialogs stay in front of Seen Commanders while that list is topmost.

Run from the repository root:  python -m unittest discover -s tests
"""
import os
import sys
import types
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

if "config" not in sys.modules:
    _edmc_config = types.ModuleType("config")
    _edmc_config.appname = "EDMarketConnector"
    sys.modules["config"] = _edmc_config
if "myNotebook" not in sys.modules:
    sys.modules["myNotebook"] = types.ModuleType("myNotebook")

import tkinter as tk  # noqa: E402

import gui as gui_mod  # noqa: E402
from gui import SeenCommandersGUI, window_is_topmost  # noqa: E402


def _stack(root):
    return list(root.tk.call("wm", "stackorder", root._w))


def _above(root, upper, lower):
    order = _stack(root)
    return order.index(str(upper)) > order.index(str(lower))


def patch_get_config(side_effect):
    return patch.object(gui_mod.config, "get_config", side_effect=side_effect)


class TopmostBand(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as err:
            self.skipTest(str(err))
        self.root.geometry("420x260+20+20")
        self.addCleanup(self.root.destroy)
        self.addCleanup(self._cancel_topmost_jobs)
        self._stay_on_top = True
        self._config_patch = patch_get_config(lambda key, default=None: (
            self._stay_on_top if key == "stay_on_top" else default
        ))
        self._config_patch.start()
        self.addCleanup(self._config_patch.stop)

        self.gui = SeenCommandersGUI()
        self.gui.plugin_parent = self.root
        self.seen = tk.Toplevel(self.root)
        self.seen.title("Seen Commanders")
        self.seen.geometry("280x180+40+40")
        self.gui.window = self.seen
        self.gui._track_toplevel(self.seen, own=True)
        self.seen.deiconify()
        self.gui._apply_topmost(self.seen)
        self.root.update()
        self.assertTrue(window_is_topmost(self.seen))

    def _cancel_topmost_jobs(self):
        gui = getattr(self, "gui", None)
        if gui is None:
            return
        for win in gui._stacked_windows():
            job = getattr(win, "_beep_topmost_job", None)
            if not job:
                continue
            try:
                win.after_cancel(job)
            except Exception:
                pass
            win._beep_topmost_job = None

    def _pump_raise(self, window, owner):
        self.gui._raise_in_front(window, owner)
        self.root.update()
        self.root.after(200, self.root.quit)
        self.root.mainloop()
        self.root.update()

    def test_options_stays_topmost_when_owner_is_edmc(self):
        options = tk.Toplevel(self.root)
        options.title("Options")
        options.geometry("260x180+90+80")
        options.transient(self.root)
        options.deiconify()
        self.gui.options_popup = options
        self.gui._track_toplevel(options)
        self.gui._apply_topmost(options)
        self.root.update()
        self.assertTrue(window_is_topmost(options))
        self.assertTrue(_above(self.root, options, self.seen))

        # This is the open_options_popup path: raise against the EDMC owner.
        self._pump_raise(options, options.master)

        self.assertTrue(window_is_topmost(self.seen))
        self.assertTrue(window_is_topmost(options))
        self.assertTrue(_above(self.root, options, self.seen))

    def test_confirmation_stays_above_options_and_the_seen_list(self):
        options = tk.Toplevel(self.root)
        options.geometry("260x180+90+80")
        options.transient(self.root)
        options.deiconify()
        self.gui.options_popup = options
        self.gui._track_toplevel(options)
        self.gui._apply_topmost(options)
        self._pump_raise(options, options.master)

        confirm = tk.Toplevel(options)
        confirm.geometry("220x120+120+110")
        confirm.transient(options)
        confirm.deiconify()
        self.gui._track_toplevel(confirm)
        self._pump_raise(confirm, options)

        self.assertTrue(window_is_topmost(confirm))
        self.assertTrue(_above(self.root, confirm, options))
        self.assertTrue(_above(self.root, options, self.seen))

    def test_raise_does_not_leave_topmost_when_nothing_is_on_top(self):
        self._stay_on_top = False
        self.gui._apply_topmost(self.seen)
        self.root.update()
        dialog = tk.Toplevel(self.root)
        dialog.geometry("200x100+70+70")
        dialog.deiconify()
        self._pump_raise(dialog, self.root)
        self.assertFalse(window_is_topmost(self.seen))
        self.assertFalse(window_is_topmost(dialog))

    def test_seen_list_does_not_lift_over_an_open_dialog(self):
        options = tk.Toplevel(self.root)
        options.geometry("260x180+90+80")
        options.deiconify()
        self.gui.options_popup = options
        self.gui._track_toplevel(options)
        self.gui._apply_topmost(options)
        self._pump_raise(options, self.root)
        self.gui._on_seen_window_raised()
        self.root.update()
        self.root.after(200, self.root.quit)
        self.root.mainloop()
        self.assertTrue(_above(self.root, options, self.seen))

    def test_messagebox_helper_parents_and_schedules_a_raise(self):
        seen = []

        def fake(title, message, parent=None):
            seen.append((title, message, parent))
            return True

        host = self.seen
        scheduled = []
        host.after = lambda delay, callback: scheduled.append((delay, callback))
        result = self.gui._show_messagebox(fake, "Remove commander", "Remove?", host)
        self.assertTrue(result)
        self.assertEqual(seen, [("Remove commander", "Remove?", host)])
        self.assertEqual([delay for delay, _callback in scheduled], [1, 40, 120])


if __name__ == "__main__":
    unittest.main()
