"""PULT-PARAM-FIX3: operation identity + stale live snapshot."""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys
import unittest

_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "tests"))

from pult_param_fix3_generation_e2e import (  # noqa: E402
    LAST_BOOT_PROOF,
    run_refuse_refuse_write_green,
    run_stale_layout_wire_then_confirm_on_current_model,
)


def _optional_evidence_dir() -> pathlib.Path | None:
    raw = os.environ.get("PULT_TEST_EVIDENCE_DIR", "").strip()
    return pathlib.Path(raw) if raw else None


class TestFix3GenerationRed(unittest.TestCase):
    def test_generation_red_on_b99a479_e2e(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(_ROOT / "tests/pult_param_fix3_generation_red_probe.py")],
            cwd=str(_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("OK fix3 generation red probe", proc.stdout)
        self.assertIn("generation_mismatch:", proc.stdout)


class TestFix3GenerationGreen(unittest.TestCase):
    def test_stale_layout_wire_then_confirm_on_current_model(self) -> None:
        run_stale_layout_wire_then_confirm_on_current_model()

    def test_refuse_refuse_write_e2e_confirms_and_coalesces(self) -> None:
        rows = run_refuse_refuse_write_green()
        self.assertEqual(len(rows), 4)
        for _tag, live in rows:
            self.assertNotEqual(live.get("status"), "pending")
            self.assertIsNone(live.get("pending"))
        self.assertIn("intent_boot_id", LAST_BOOT_PROOF)
        self.assertIn("link_boot_id_at_bridge", LAST_BOOT_PROOF)
        self.assertNotEqual(
            LAST_BOOT_PROOF["intent_boot_id"],
            LAST_BOOT_PROOF["link_boot_id_at_bridge"],
        )


class TestFix3StaleLiveDom(unittest.TestCase):
    def test_stale_live_red_on_b99a479(self) -> None:
        node = shutil.which("node")
        if node is None:
            raise unittest.SkipTest("node missing")
        proc = subprocess.run(
            [node, str(_ROOT / "tests/pult_param_fix3_stale_live_red_probe.js")],
            capture_output=True,
            text=True,
            timeout=90,
            cwd=str(_ROOT),
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("OK fix3 stale-live red probe", proc.stdout)
        self.assertIn("stale_bool_before_bridge_reply: FAIL", proc.stdout)
        self.assertIn("stale_range_after_gesture_end: FAIL", proc.stdout)
        self.assertIn("stale_enum_after_change: FAIL", proc.stdout)
        self.assertIn("stale_then_reject: FAIL", proc.stdout)
        self.assertIn("stale_disconnect_reconnect: FAIL", proc.stdout)

    def test_stale_live_green_on_head(self) -> None:
        node = shutil.which("node")
        if node is None:
            raise unittest.SkipTest("node missing")
        proc = subprocess.run(
            [node, str(_ROOT / "tests/pult_param_fix3_dom.js")],
            capture_output=True,
            text=True,
            timeout=90,
            cwd=str(_ROOT),
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("OK fix3 stale-live green", proc.stdout)


class TestFix3RegressionBundle(unittest.TestCase):
    def test_fix2_dom_still_green(self) -> None:
        node = shutil.which("node")
        if node is None:
            raise unittest.SkipTest("node missing")
        proc = subprocess.run(
            [node, str(_ROOT / "tests/pult_param_fix2_dom.js")],
            capture_output=True,
            text=True,
            timeout=90,
            cwd=str(_ROOT),
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()