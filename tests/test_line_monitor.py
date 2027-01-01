import unittest
from unittest.mock import Mock, patch
from tempfile import TemporaryDirectory
from pathlib import Path
from line_monitor import LineMonitor
from bridge import PultBridge


def line(bad=2, skip=0, found=5):
    return (f"I (100) dsp: line clk_good=50 clk_bad={bad} clk_skip={skip} "
            f"clk_last=4 repair=on found={found} fixed=3 late=1 skipped=1 lost_steps=9")


class LineTests(unittest.TestCase):
    def setUp(self):
        self.m = LineMonitor()
        self.m.feed("audio fps=44100.0 channels=2", 0)
        self.m.feed(line(), 0)

    def test_baseline_and_skip(self):
        self.m.feed(line(skip=6), 1)
        d = self.m.snapshot(1, True)
        self.assertEqual(d["status"], "ok")
        self.assertTrue(d["repair"])
        self.assertEqual([d[k] for k in ("found","fixed","late","lost_steps")], [5,3,1,9])

    def test_fault_and_reset(self):
        self.m.feed(line(bad=3), 1)
        self.assertEqual(self.m.snapshot(1, True)["status"], "fault")
        stamp = self.m.last_bad
        self.assertRegex(stamp, r"^\d\d:\d\d:\d\d$")
        self.m.feed(line(bad=3), 2)
        self.assertEqual(self.m.snapshot(2, True)["status"], "ok")
        self.assertEqual(stamp, self.m.last_bad)
        self.m.feed(line(bad=0, found=0), 3)
        self.assertIsNone(self.m.last_bad)
        self.assertEqual(self.m.snapshot(3, True)["status"], "ok")

    def test_click(self):
        self.m.feed(line(found=6), 1)
        self.assertEqual(self.m.snapshot(1, True)["status"], "click")
        self.assertEqual(self.m.snapshot(3, True)["status"], "ok")

    def test_clock(self):
        for fps,status in [(0,"missing"),(1000,"missing"),(1001,"ok")]:
            self.m.feed(f"audio fps={fps}", 2)
            self.assertEqual(self.m.snapshot(2, True)["status"], status)

    def test_stale(self):
        self.m.feed("fps=48000", 24)
        self.m.feed("line clk_good=2 repair=on", 24)
        self.assertEqual(self.m.snapshot(25, True)["status"], "ok")
        self.assertEqual(self.m.snapshot(25.01, True), {"status":"unknown"})
        self.assertEqual(self.m.snapshot(24, False), {"status":"unknown"})

    def test_bridge(self):
        with TemporaryDirectory() as tmp, patch("serial.Serial.open",side_effect=AssertionError):
            b=PultBridge(settings_path=Path(tmp)/"test.json",console_probe=lambda:[])
            self.assertEqual(b.get_state()["i2s"]["status"],"unknown")
            b._console=Mock()
            b._console.snapshot.return_value={"state":"open"}
            b._on_console_lines([(line(),"INFO"),("fps=48000","INFO")])
            self.assertEqual(b.get_state()["i2s"]["status"],"ok")
            b._on_console_status({"state":"reconnect"})
            self.assertEqual(b.get_state()["i2s"]["status"],"unknown")
            b._console=None
