# -*- coding: utf-8 -*-
"""A name typed with a backtick or curly quote is the same name as the game's apostrophe."""
import json
import unittest

from test_name_candidates import add_row, fresh_history

from commander_names import name_key, plan_spelling_updates


class ApostropheNames(unittest.TestCase):
    def test_every_kind_of_apostrophe_compares_equal(self):
        for mark in "`\u00b4\u2018\u2019\u02bc\u2032":
            self.assertEqual(name_key("Na%sQan" % mark), "na'qan")

    def test_kill_reaches_a_row_typed_with_a_backtick(self):
        h = fresh_history()
        add_row(h, "1", "Na`Qan")
        add_row(h, "2", "Schaedow")
        h.seen_data["2"]["aliases"] = ["Na'Qan"]
        h.record_kill("Na'Qan")
        h._apply_kill_tally()
        self.assertEqual(h.seen_data["1"]["kills"], 1)
        self.assertEqual(h.seen_data["2"].get("kills", 0), 0)
        self.assertEqual(h.resolve_commander("Na'Qan"), "1")

    def test_saved_tally_merges_both_spellings(self):
        h = fresh_history()
        with open(h.kill_tally_path, "w", encoding="utf-8") as handle:
            json.dump({"na`qan": 1, "na'qan": 2}, handle)
        self.assertEqual(h._read_kill_tally(), {"na'qan": 3})

    def test_spelling_check_offers_the_games_apostrophe(self):
        rows = {"1": {"name": "Na`Qan"}}
        self.assertEqual(plan_spelling_updates(rows, [("scan", "Na'Qan")]), [("1", "Na`Qan", "Na'Qan")])
        self.assertEqual(plan_spelling_updates({"1": {"name": "Na'Qan"}}, [("scan", "Na'Qan")]), [])


if __name__ == "__main__":
    unittest.main()