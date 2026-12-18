"""PULT-PARAM-FIX2 targeted DOM and bridge generation checks."""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import unittest

_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "tests"))

from bridge import PultBridge  # noqa: E402
from pult_test_support import temp_settings_path  # noqa: E402


def _run_node(script_name: str) -> None:
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node missing")
    script = pathlib.Path(__file__).with_name(script_name)
    proc = subprocess.run(
        [node, str(script)],
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert proc.returncode == 0, (proc.stdout or "") + (proc.stderr or "")
    assert "OK" in proc.stdout


class TestParamFix2Dom(unittest.TestCase):
    def test_fix2_dom_apply_state_path(self) -> None:
        _run_node("pult_param_fix2_dom.js")

    def test_legacy_param_dom_scripts(self) -> None:
        for name in (
            "pult_param_pending_dom.js",
            "pult_param_bool_dom.js",
            "pult_param_scale_dom.js",
        ):
            with self.subTest(script=name):
                _run_node(name)


class TestParamWriteGeneration(unittest.TestCase):
    def test_stale_ack_does_not_drop_newer_generation(self) -> None:
        bridge = PultBridge(
            demo=True,
            demo_model_version=1,
            settings_path=temp_settings_path("fix2_gen"),
        )
        pid = "tone.hpf_on"
        bridge.start()
        try:
            for _ in range(100):
                if bridge._model is not None:
                    break
                import time
                time.sleep(0.05)
            self.assertIsNotNone(bridge._model, "demo model required")
            with bridge._lock:
                bridge._param_write_gen[pid] = 2
                bridge._param_write[pid] = {
                    "status": "pending",
                    "pending": 0.0,
                    "generation": 2,
                    "error": "",
                    "error_text": "",
                }
            bridge._on_param_ack({
                "param_id": pid,
                "kind": "pending",
                "status": "pending",
                "pending": 1.0,
                "generation": 1,
                "ok": True,
            })
            pl = bridge.get_state().get("param_live")
            self.assertIsNotNone(pl)
            live = pl["by_id"][pid]
            self.assertEqual(int(live["generation"]), 2)
            self.assertEqual(live["status"], "pending")
            self.assertEqual(float(live["pending"]), 0.0)
        finally:
            bridge.close()


if __name__ == "__main__":
    unittest.main()