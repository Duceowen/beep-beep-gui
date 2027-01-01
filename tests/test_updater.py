"""Self-updater checks. No EDMC window is needed for the install path.

Run from the repository root:  python -m unittest discover -s tests
"""
import io
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import beep_updater as updater  # noqa: E402


def _release(tag="v1.1.49", assets=None, body="## What's new\n\n### 1.1.49\n\n- Fixes\n"):
    if assets is None:
        assets = [
            {
                "name": "beep-beep-gui-1.1.49.zip",
                "browser_download_url": "https://example.test/versioned.zip",
            },
            {
                "name": "beep-beep-gui.zip",
                "browser_download_url": "https://example.test/beep-beep-gui.zip",
            },
        ]
    return {
        "tag_name": tag,
        "name": tag.lstrip("v"),
        "draft": False,
        "prerelease": False,
        "body": body,
        "assets": assets,
    }


def _plugin_zip(prefix="beep-beep-gui/", extra=None, omit=()):
    buffer = io.BytesIO()
    files = {
        "load.py": "print('load')\n",
        "version.py": '__version__ = "1.1.49"\n',
        "gui.py": "print('gui')\n",
        "sounds/default/foe.wav": "FOE",
        "sounds/quack.wav": "QUACK",
    }
    if extra:
        files.update(extra)
    with zipfile.ZipFile(buffer, "w") as archive:
        if prefix:
            archive.writestr(prefix, "")
        for name, content in files.items():
            if name in omit:
                continue
            archive.writestr(prefix + name, content)
    return buffer.getvalue()


def _write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)


def _read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


class VersionCompare(unittest.TestCase):
    def test_strips_leading_v_and_compares_numbers(self):
        self.assertEqual(updater.normalize_version("v1.1.48"), "1.1.48")
        self.assertEqual(updater.normalize_version("V1.1.48"), "1.1.48")
        self.assertTrue(updater.is_newer("v1.1.49", "1.1.48"))
        self.assertTrue(updater.is_newer("1.1.48", "1.1.9"))
        self.assertFalse(updater.is_newer("1.1.48", "v1.1.48"))
        self.assertFalse(updater.is_newer("1.1.47", "1.1.48"))


class FindUpdate(unittest.TestCase):
    def test_uses_browser_download_url_from_the_stable_zip(self):
        payload = json.dumps(_release())
        found = updater.find_update("1.1.48", "/plugin", fetch=lambda url, timeout: payload)
        self.assertIsNotNone(found)
        self.assertEqual(found.version, "1.1.49")
        self.assertEqual(found.download_url, "https://example.test/beep-beep-gui.zip")
        self.assertEqual(found.plugin_dir, "/plugin")
        self.assertIn("Fixes", found.changelog)

    def test_same_or_older_release_is_ignored(self):
        payload = json.dumps(_release(tag="v1.1.48"))
        self.assertIsNone(updater.find_update("1.1.48", "/plugin", fetch=lambda url, timeout: payload))
        self.assertIsNone(updater.find_update("1.1.49", "/plugin", fetch=lambda url, timeout: payload))

    def test_points_at_the_owner_fork(self):
        seen = []

        def fetch(url, timeout):
            seen.append(url)
            return json.dumps(_release(tag="v1.1.48"))

        updater.find_update("1.1.48", "/plugin", fetch=fetch)
        self.assertEqual(seen, ["https://api.github.com/repos/Duceowen/beep-beep-gui/releases/latest"])

    def test_missing_zip_asset_is_not_an_update(self):
        payload = json.dumps(_release(assets=[{"name": "notes.txt", "browser_download_url": "https://example.test/notes.txt"}]))
        self.assertIsNone(updater.find_update("1.0.0", "/plugin", fetch=lambda url, timeout: payload))

    def test_same_release_is_not_offered(self):
        payload = json.dumps(_release(tag="v1.1.49"))
        self.assertIsNone(updater.find_update("1.1.49", "/plugin", fetch=lambda url, timeout: payload))
        self.assertIsNone(updater.find_update("v1.1.49", "/plugin", fetch=lambda url, timeout: payload))

    def test_missing_local_version_is_not_offered(self):
        payload = json.dumps(_release(tag="v1.1.50"))
        self.assertIsNone(updater.find_update("", "/plugin", fetch=lambda url, timeout: payload))


class OwnVersionFile(unittest.TestCase):
    def test_reads_this_plugin_version_when_another_version_module_is_loaded(self):
        foreign = types.ModuleType("version")
        foreign.__version__ = "0.0.1"
        previous = sys.modules.get("version")
        sys.modules["version"] = foreign

        def restore():
            if previous is None:
                sys.modules.pop("version", None)
            else:
                sys.modules["version"] = previous

        self.addCleanup(restore)
        self.assertEqual(updater.installed_version(), "1.1.49")
        payload = json.dumps(_release(tag="v1.1.49"))
        self.assertIsNone(
            updater.find_update(updater.installed_version(), "/plugin", fetch=lambda url, timeout: payload)
        )


class InstallArchive(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.plugin = os.path.join(self.folder.name, "renamed-plugin")
        os.makedirs(self.plugin)
        _write(os.path.join(self.plugin, "load.py"), "old-load\n")
        _write(os.path.join(self.plugin, "version.py"), '__version__ = "1.1.48"\n')
        _write(os.path.join(self.plugin, "seen_commanders.json"), '{"keep": true}\n')
        _write(os.path.join(self.plugin, "beepbeep_config.json"), '{"volume": 3}\n')
        _write(os.path.join(self.plugin, "sounds", "custom.wav"), "CUSTOM")
        _write(os.path.join(self.plugin, "sounds", "default", "foe.wav"), "OLDFOE")

    def tearDown(self):
        self.folder.cleanup()

    def test_nested_zip_lands_in_the_running_folder(self):
        updater.install_zip_bytes(_plugin_zip(), self.plugin)
        self.assertEqual(_read(os.path.join(self.plugin, "load.py")), "print('load')\n")
        self.assertEqual(_read(os.path.join(self.plugin, "version.py")), '__version__ = "1.1.49"\n')
        self.assertFalse(os.path.exists(os.path.join(self.plugin, "beep-beep-gui", "load.py")))
        self.assertEqual(_read(os.path.join(self.plugin, "seen_commanders.json")), '{"keep": true}\n')
        self.assertEqual(_read(os.path.join(self.plugin, "beepbeep_config.json")), '{"volume": 3}\n')
        self.assertEqual(_read(os.path.join(self.plugin, "sounds", "custom.wav")), "CUSTOM")
        self.assertEqual(_read(os.path.join(self.plugin, "sounds", "default", "foe.wav")), "FOE")

    def test_root_level_zip_also_installs(self):
        updater.install_zip_bytes(_plugin_zip(prefix=""), self.plugin)
        self.assertEqual(_read(os.path.join(self.plugin, "load.py")), "print('load')\n")

    def test_zip_cannot_overwrite_user_files_even_if_present(self):
        payload = _plugin_zip(extra={
            "seen_commanders.json": '{"keep": false}\n',
            "beepbeep_config.json": '{"volume": 99}\n',
            "sounds/custom.wav": "NOPE",
        })
        updater.install_zip_bytes(payload, self.plugin)
        self.assertEqual(_read(os.path.join(self.plugin, "seen_commanders.json")), '{"keep": true}\n')
        self.assertEqual(_read(os.path.join(self.plugin, "beepbeep_config.json")), '{"volume": 3}\n')
        self.assertEqual(_read(os.path.join(self.plugin, "sounds", "custom.wav")), "CUSTOM")

    def test_rejects_zip_slip_and_leaves_the_folder_alone(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("beep-beep-gui/load.py", "print('load')\n")
            archive.writestr("beep-beep-gui/version.py", '__version__ = "1.1.49"\n')
            archive.writestr("beep-beep-gui/../escape.py", "bad\n")
        with self.assertRaises(ValueError):
            updater.install_zip_bytes(buffer.getvalue(), self.plugin)
        self.assertEqual(_read(os.path.join(self.plugin, "load.py")), "old-load\n")
        self.assertFalse(os.path.exists(os.path.join(self.folder.name, "escape.py")))

    def test_rejects_a_zip_that_is_not_this_plugin(self):
        with self.assertRaises(ValueError):
            updater.install_zip_bytes(_plugin_zip(omit=("load.py",)), self.plugin)
        self.assertEqual(_read(os.path.join(self.plugin, "load.py")), "old-load\n")

    def test_failed_overlay_rolls_back(self):
        original = updater._overlay_staging

        def boom(staging, target):
            original(staging, target)
            raise OSError("disk full")

        with mock.patch.object(updater, "_overlay_staging", side_effect=boom):
            with self.assertRaises(OSError):
                updater.install_zip_bytes(_plugin_zip(), self.plugin)
        self.assertEqual(_read(os.path.join(self.plugin, "load.py")), "old-load\n")
        self.assertEqual(_read(os.path.join(self.plugin, "version.py")), '__version__ = "1.1.48"\n')
        self.assertEqual(_read(os.path.join(self.plugin, "seen_commanders.json")), '{"keep": true}\n')
        self.assertEqual(_read(os.path.join(self.plugin, "sounds", "custom.wav")), "CUSTOM")


class BackgroundCheck(unittest.TestCase):
    def setUp(self):
        updater.reset_for_tests()

    def tearDown(self):
        updater.reset_for_tests()

    def test_network_check_runs_off_the_calling_thread(self):
        seen = {}
        done = threading.Event()

        def fake_find(local_version, target_dir):
            seen["thread"] = threading.current_thread().name
            seen["version"] = local_version
            return None

        class Parent:
            def after(self, _delay, callback):
                callback()
                done.set()

        with mock.patch.object(updater, "find_update", side_effect=fake_find):
            updater.check_for_update(Parent(), local_version="1.1.48", target_dir=ROOT)
            self.assertTrue(done.wait(2))
        self.assertEqual(seen["thread"], "beep-beep-update-check")
        self.assertEqual(seen["version"], "1.1.48")

    def test_failed_check_is_silent(self):
        done = threading.Event()
        offered = []

        class Parent:
            def after(self, _delay, callback):
                callback()
                done.set()

        with mock.patch.object(updater, "find_update", side_effect=OSError("offline")):
            with mock.patch.object(updater, "_offer", side_effect=lambda *a: offered.append(a)):
                updater.check_for_update(Parent(), local_version="1.1.48", target_dir=ROOT)
                self.assertTrue(done.wait(2))
        self.assertEqual(offered, [])

    def test_plugin_app_starts_the_check(self):
        import types
        if "config" not in sys.modules:
            config = types.ModuleType("config")
            config.appname = "EDMarketConnector"
            sys.modules["config"] = config
        if "myNotebook" not in sys.modules:
            sys.modules["myNotebook"] = types.ModuleType("myNotebook")
        import load
        parent = object()
        frame = object()
        with mock.patch.object(load.gui_inst, "build_plugin_button", return_value=frame):
            with mock.patch("beep_updater.check_for_update") as check:
                self.assertIs(load.plugin_app(parent), frame)
                check.assert_called_once_with(parent)


class LiveReleaseZip(unittest.TestCase):
    def test_current_github_zip_strips_the_top_folder(self):
        path = "/tmp/beep-beep-gui.zip"
        if not os.path.isfile(path):
            self.skipTest("release zip was not downloaded")
        with zipfile.ZipFile(path) as archive:
            prefix = updater.validate_archive(archive)
        self.assertEqual(prefix, "beep-beep-gui/")
        with tempfile.TemporaryDirectory() as folder:
            plugin = os.path.join(folder, "megapack-folder")
            os.makedirs(plugin)
            _write(os.path.join(plugin, "load.py"), "old\n")
            _write(os.path.join(plugin, "version.py"), '__version__ = "0"\n')
            _write(os.path.join(plugin, "seen_commanders.json"), "[]\n")
            with open(path, "rb") as handle:
                updater.install_zip_bytes(handle.read(), plugin)
            self.assertTrue(os.path.isfile(os.path.join(plugin, "load.py")))
            self.assertFalse(os.path.isdir(os.path.join(plugin, "beep-beep-gui")))
            self.assertEqual(_read(os.path.join(plugin, "seen_commanders.json")), "[]\n")
            self.assertEqual(_read(os.path.join(plugin, "version.py")).strip(), '__version__ = "1.1.48"')


class UpdaterPromptStack(unittest.TestCase):
    def test_prompt_stays_topmost_above_an_always_on_top_window(self):
        try:
            import tkinter as tk
            root = tk.Tk()
        except Exception as err:
            self.skipTest(str(err))
        self.addCleanup(root.destroy)
        root.geometry("360x220+30+30")
        seen = tk.Toplevel(root)
        seen.geometry("240x160+60+60")
        seen.deiconify()
        seen.wm_attributes("-topmost", True)
        prompt = tk.Toplevel(root)
        prompt.geometry("220x140+90+90")
        prompt.transient(root)
        prompt.deiconify()
        root.update()
        updater._raise_above_topmost(prompt, root)
        root.update()
        self.assertTrue(bool(prompt.wm_attributes("-topmost")))
        order = list(root.tk.call("wm", "stackorder", root._w))
        self.assertGreater(order.index(str(prompt)), order.index(str(seen)))

    def test_prompt_does_not_stay_topmost_when_nothing_else_is(self):
        try:
            import tkinter as tk
            root = tk.Tk()
        except Exception as err:
            self.skipTest(str(err))
        self.addCleanup(root.destroy)
        root.geometry("300x180+30+30")
        prompt = tk.Toplevel(root)
        prompt.geometry("200x120+50+50")
        prompt.deiconify()
        root.update()
        updater._raise_above_topmost(prompt, root)
        root.update()
        self.assertFalse(bool(prompt.wm_attributes("-topmost")))


if __name__ == "__main__":
    unittest.main()
