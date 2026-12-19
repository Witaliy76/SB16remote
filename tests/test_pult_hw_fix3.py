"""HW-FIX-3: tone EQ usability, meter-fixed DOM key fix, multiband HQ regression."""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

ROOT = pathlib.Path(__file__).resolve().parents[1]


class TestHwFix3ToneEqDom(unittest.TestCase):
    def test_tone_eq_geometry_node(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node)
        script = pathlib.Path(__file__).with_name("pult_hw_fix3_tone_eq_geometry.js")
        proc = subprocess.run(
            [node, str(script)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)
        self.assertIn("OK hw-fix3 tone eq geometry", proc.stdout)

    def test_fix2_geometry_still_passes(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node)
        script = pathlib.Path(__file__).with_name("pult_hw_fix2_multiband_gr_geometry.js")
        proc = subprocess.run(
            [node, str(script)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)


class TestHwFix3Webview(unittest.TestCase):
    def test_hw_fix3_probe(self) -> None:
        probe = ROOT / "tests" / "hw_fix3_webview_probe.py"
        proc = subprocess.run(
            [sys.executable, str(probe)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
        )
        self.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)
        self.assertIn("PROBE_JSON", proc.stdout or "")


if __name__ == "__main__":
    unittest.main()