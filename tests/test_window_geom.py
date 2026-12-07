"""Tests for window_geom.fit_window_to_work_area."""

from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from window_geom import (  # noqa: E402
    PREFERRED_MIN_SIZE,
    PREFERRED_SIZE,
    fit_window_to_work_area,
    work_area_from_webview_screen,
)


class FakeFrame:
    def __init__(self, x, y, w, h):
        self.X = x
        self.Y = y
        self.Width = w
        self.Height = h


class FakeScreen:
    def __init__(self, x, y, w, h, frame=None):
        self.x = x
        self.y = y
        self.width = w
        self.height = h
        self.frame = frame


class TestFitWindow(unittest.TestCase):
    def test_pref_fits_unchanged(self):
        out = fit_window_to_work_area(
            preferred_size=(1440, 900),
            preferred_min_size=(1100, 700),
            work_size=(1920, 1080),
            work_origin=(0, 0),
        )
        self.assertEqual(out["width"], 1440)
        self.assertEqual(out["height"], 900)
        self.assertEqual(out["min_size"], (1100, 700))
        self.assertEqual(out["x"], (1920 - 1440) // 2)
        self.assertEqual(out["y"], (1080 - 900) // 2)

    def test_clamps_to_work_area_equal_preferred(self):
        # Owner case: work area is as large as preferred → window fills work area.
        out = fit_window_to_work_area(
            preferred_size=(1440, 900),
            preferred_min_size=(1100, 700),
            work_size=(1440, 900),
            work_origin=(0, 0),
        )
        self.assertEqual(out["width"], 1440)
        self.assertEqual(out["height"], 900)
        self.assertEqual(out["min_size"], (1100, 700))
        self.assertEqual(out["x"], 0)
        self.assertEqual(out["y"], 0)

    def test_clamps_when_work_smaller_than_preferred(self):
        out = fit_window_to_work_area(
            preferred_size=(1440, 900),
            preferred_min_size=(1100, 700),
            work_size=(1200, 800),
            work_origin=(10, 20),
        )
        self.assertEqual(out["width"], 1200)
        self.assertEqual(out["height"], 800)
        # min_size must not exceed the chosen size / work area
        self.assertEqual(out["min_size"], (1100, 700))
        self.assertEqual(out["x"], 10)
        self.assertEqual(out["y"], 20)

    def test_min_size_never_exceeds_work_or_size(self):
        out = fit_window_to_work_area(
            preferred_size=(1440, 900),
            preferred_min_size=(1100, 700),
            work_size=(900, 600),
            work_origin=(0, 0),
        )
        self.assertEqual(out["width"], 900)
        self.assertEqual(out["height"], 600)
        self.assertEqual(out["min_size"], (900, 600))
        self.assertLessEqual(out["min_size"][0], out["width"])
        self.assertLessEqual(out["min_size"][1], out["height"])
        self.assertLessEqual(out["min_size"][0], 900)
        self.assertLessEqual(out["min_size"][1], 600)

    def test_defaults_match_constants(self):
        out = fit_window_to_work_area(work_size=(2560, 1440))
        self.assertEqual((out["width"], out["height"]), PREFERRED_SIZE)
        self.assertEqual(out["min_size"], PREFERRED_MIN_SIZE)

    def test_rejects_non_positive(self):
        with self.assertRaises(ValueError):
            fit_window_to_work_area(work_size=(0, 800))
        with self.assertRaises(ValueError):
            fit_window_to_work_area(preferred_size=(-1, 900), work_size=(1000, 800))


class TestWorkAreaFromScreen(unittest.TestCase):
    def test_uses_frame_working_area(self):
        scr = FakeScreen(0, 0, 1440, 900, FakeFrame(0, 0, 1440, 860))
        size, origin = work_area_from_webview_screen(scr)
        self.assertEqual(size, (1440, 860))
        self.assertEqual(origin, (0, 0))

    def test_falls_back_to_bounds(self):
        scr = FakeScreen(100, 50, 1600, 900, None)
        size, origin = work_area_from_webview_screen(scr)
        self.assertEqual(size, (1600, 900))
        self.assertEqual(origin, (100, 50))


if __name__ == "__main__":
    unittest.main()
