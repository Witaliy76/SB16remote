"""Piecewise-linear meter scale self-check."""

from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from meter_scale import METER_MARKS_DB, db_to_meter_pct, meter_label_positions  # noqa: E402


class TestMeterScale(unittest.TestCase):
    def test_marks_match_mockup(self):
        self.assertEqual(
            METER_MARKS_DB,
            [0, -3, -6, -9, -12, -15, -18, -24, -30, -36, -42, -48],
        )

    def test_label_positions_agree_with_bar_heights(self):
        for row in meter_label_positions():
            expect = 100.0 - row["top_pct"]
            self.assertAlmostEqual(row["height_pct"], expect, places=5, msg=row)

    def test_endpoints_and_mid(self):
        self.assertAlmostEqual(db_to_meter_pct(0), 100.0)
        self.assertAlmostEqual(db_to_meter_pct(-48), 0.0)
        self.assertAlmostEqual(db_to_meter_pct(-12), 100.0 - (4 / 11) * 100.0, places=5)
        self.assertAlmostEqual(db_to_meter_pct(None), 0.0)

    def test_between_marks_is_linear(self):
        # Midway -4.5 between -3 and -6 → halfway between those label slots.
        a = db_to_meter_pct(-3)
        b = db_to_meter_pct(-6)
        mid = db_to_meter_pct(-4.5)
        self.assertAlmostEqual(mid, (a + b) / 2.0, places=5)


if __name__ == "__main__":
    unittest.main()
