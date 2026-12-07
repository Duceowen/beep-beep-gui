"""CommanderHistory file polling: each game write is read once, and startup with
no history file does not break the worker.

Run from the repository root:
    python -m unittest discover -s tests
"""
import json
import os
import tempfile
import unittest

from test_scenarios import fresh_history


def _write_history(folder, rows, mtime):
    path = os.path.join(folder, "Commander1.cmdrHistory")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"Interactions": rows}, handle)
    os.utime(path, (mtime, mtime))
    return path


class HistoryPolling(unittest.TestCase):
    def setUp(self):
        self.h = fresh_history()
        self.folder = tempfile.mkdtemp()
        self.h._resolved_history_dir = self.folder
        self.h.commander_history_dir = self.folder

    def test_same_write_is_not_read_again_when_mtime_has_sub_microsecond_part(self):
        # Windows mtimes carry 100 ns. A datetime round trip used to drop that
        # part and make the same file look newer on every tick.
        rows = [{"CommanderID": 5, "Epoch": 13400000000, "Interactions": ["Met"]}]
        _write_history(self.folder, rows, 1796616760.8154321)
        self.assertIsNotNone(self.h.aggregate_most_recent_commanders(False))
        for _ in range(5):
            self.assertIsNone(self.h.aggregate_most_recent_commanders(False))

    def test_unchanged_rewrite_is_read_once(self):
        rows = [{"CommanderID": 5, "Epoch": 13400000000, "Interactions": ["Met"]}]
        _write_history(self.folder, rows, 1796616760.5)
        self.assertIsNotNone(self.h.aggregate_most_recent_commanders(False))
        path = _write_history(self.folder, rows, 1796616770.5)
        opened = []
        real_open = open

        def spy(file, *args, **kwargs):
            if file == path:
                opened.append(file)
            return real_open(file, *args, **kwargs)

        import builtins
        builtins.open = spy
        try:
            for _ in range(5):
                self.assertIsNone(self.h.aggregate_most_recent_commanders(False))
        finally:
            builtins.open = real_open
        self.assertEqual(len(opened), 1)

    def test_startup_without_history_file_then_file_appears(self):
        # Nothing to read at startup leaves the stored time at datetime.min.
        self.assertIsNone(self.h.aggregate_most_recent_commanders(True))
        rows = [{"CommanderID": 7, "Epoch": 13400000000, "Interactions": ["Met"]}]
        _write_history(self.folder, rows, 1796616800.25)
        data = self.h.aggregate_most_recent_commanders(False)
        self.assertEqual(data["Interactions"][0]["CommanderID"], 7)

    def test_new_write_with_new_rows_is_read(self):
        rows = [{"CommanderID": 5, "Epoch": 13400000000, "Interactions": ["Met"]}]
        _write_history(self.folder, rows, 1796616760.5)
        self.h.aggregate_most_recent_commanders(False)
        rows.append({"CommanderID": 6, "Epoch": 13400000100, "Interactions": ["Met"]})
        _write_history(self.folder, rows, 1796616761.5)
        data = self.h.aggregate_most_recent_commanders(False)
        self.assertEqual(len(data["Interactions"]), 2)


if __name__ == "__main__":
    unittest.main()
