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

import dataclasses

import codec  # noqa: E402
import param_write  # noqa: E402
import proto_v1  # noqa: E402
from bridge import PultBridge  # noqa: E402
from pult_test_support import temp_settings_path  # noqa: E402
from test_handshake_ordering import Bench  # noqa: E402

import os

SET_PARAM = proto_v1.MSG_SET_PARAM


def _optional_evidence_dir() -> pathlib.Path | None:
    raw = os.environ.get("PULT_TEST_EVIDENCE_DIR", "").strip()
    return pathlib.Path(raw) if raw else None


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
        ev_dir = _optional_evidence_dir()
        if ev_dir:
            ev_dir.mkdir(parents=True, exist_ok=True)
            (ev_dir / "pult-param-fix2-red-evidence.txt").write_text(
                evidence.read_text(encoding="utf-8"), encoding="utf-8",
            )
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
            "freshness_epoch_session",
            "disconnect_reconnect_late_result",
        ):
            self.assertIn(sid + ":", out, "missing per-scenario RED line for " + sid)

    def test_fix2_dom_apply_state_path(self) -> None:
        node = shutil.which("node")
        if node is None:
            raise unittest.SkipTest("node missing")
        script = pathlib.Path(__file__).with_name("pult_param_fix2_dom.js")
        proc = subprocess.run(
            [node, str(script)],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        ev_dir = _optional_evidence_dir()
        if ev_dir:
            ev_dir.mkdir(parents=True, exist_ok=True)
            (ev_dir / "pult-param-fix2-green-evidence.txt").write_text(out, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("OK pult param fix2 dom", proc.stdout)

    def test_legacy_param_dom_scripts(self) -> None:
        for name in (
            "pult_param_pending_dom.js",
            "pult_param_bool_dom.js",
            "pult_param_scale_dom.js",
        ):
            with self.subTest(script=name):
                _run_node(name)


class TestParamFix2BridgeNoResponse(unittest.TestCase):
  def test_unconfirmed_readback_clears_param_live(self) -> None:
      b = Bench()
      try:
          b.bring_up()
          bridge = PultBridge(
              clock=b.clock, settings_path=temp_settings_path("fix2_unconf"),
          )
          bridge._model = b.t._model.model
          bridge._transport = b.t
          bridge._state["port_open"] = True
          bridge._state["link_status"] = "online"
          bridge._state["link"] = {
              "can_write": True,
              "role": proto_v1.ROLE_CONTROLLER,
              "session_id": int(b.t._link.session_id),
              "boot_id": int(b.t._link.device.boot_id),
          }
          orig = b.t._cb

          def on_ack(ev: dict) -> None:
              bridge._on_param_ack(ev)
              if orig.on_param_ack:
                  orig.on_param_ack(ev)

          b.t._cb = dataclasses.replace(orig, on_param_ack=on_ack)
          pid = "tone.hpf_on"
          res = bridge.set_param(pid, 1.0)
          self.assertTrue(res.get("ok"), res)
          live = bridge.get_state()["param_live"]["by_id"][pid]
          self.assertEqual(live["status"], "pending")
          self.assertEqual(float(live["pending"]), 1.0)

          before = len(b.frames())
          b.wait(
              lambda: len([f for f in b.frames()[before:] if f.type == SET_PARAM]) >= 1,
              "SET_PARAM on wire",
          )
          frame = [f for f in b.frames()[before:] if f.type == SET_PARAM][-1]
          b.push_frame(
              codec.MSG_ACK,
              bytes([int(frame.seq) & 0xFF, proto_v1.AckResult.OK]),
              flags=codec.FLAG_IS_ACK,
          )
          b.quiet(0.05)
          b.clock.advance(param_write.PARAM_CONFIRM_S + 0.1)
          b.quiet(0.05)

          entry = live
          deadline = float(b.clock()) + 10.0
          while float(b.clock()) < deadline:
              entry = bridge.get_state()["param_live"]["by_id"][pid]
              if entry.get("status") == "rejected":
                  break
              b.clock.advance(param_write.ACK_TIMEOUT_S + 0.05)
              b.quiet(0.03)

          self.assertIn(entry.get("status"), ("rejected", "unconfirmed"), entry)
          self.assertEqual(entry.get("error"), "unconfirmed")
          self.assertIsNone(entry.get("pending"))
          self.assertIn("подтвержд", (entry.get("error_text") or "").lower())
      finally:
          b.stop()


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