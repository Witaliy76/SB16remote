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
    def test_red_probe_fails_on_d921_base(self) -> None:
        node = shutil.which("node")
        if node is None:
            raise unittest.SkipTest("node missing")
        script = pathlib.Path(__file__).with_name("pult_param_fix2_red_probe.js")
        proc = subprocess.run(
            [node, str(script)],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
            cwd=str(_ROOT),
        )
        evidence = _ROOT / "docs" / "pult-param-fix2-red-evidence.txt"
        evidence.parent.mkdir(parents=True, exist_ok=True)
        evidence.write_text(
            (proc.stdout or "") + (proc.stderr or ""),
            encoding="utf-8",
        )
        store_ev = pathlib.Path(
            r"C:\Users\plaks\AppData\Local\Cursor\AgentStores\cursor_agent_stores"
            r"\bc-48ec48ed-9930-48de-9285-8e3a21aa36ea\files\docs"
            r"\pult-param-fix2-red-evidence.txt"
        )
        store_ev.parent.mkdir(parents=True, exist_ok=True)
        store_ev.write_text(evidence.read_text(encoding="utf-8"), encoding="utf-8")
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("OK red probe", proc.stdout)
        self.assertIn("RED per-scenario", proc.stdout)
        for sid in (
            "range_sequence",
            "bool_late_first_set_param",
            "enum_change_pending_reject",
            "refuse_immediate_ok_false",
            "refuse_api_exception",
            "refuse_no_response_poll",
            "freshness_epoch_session",
            "disconnect_reconnect_late_result",
        ):
            self.assertIn(sid + ":", out, "missing per-scenario RED line for " + sid)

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