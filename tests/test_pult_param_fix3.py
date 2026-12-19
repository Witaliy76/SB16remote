"""PULT-PARAM-FIX3: operation identity + stale live snapshot."""

from __future__ import annotations

import dataclasses
import os
import pathlib
import shutil
import subprocess
import sys
import unittest

_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "tests"))

import param_write  # noqa: E402
import proto_v1  # noqa: E402
from bridge import PultBridge  # noqa: E402
from pult_test_support import temp_settings_path  # noqa: E402
from test_handshake_ordering import Bench  # noqa: E402
from test_param_control import (  # noqa: E402
    _CTX,
    _ScriptedWire,
    _intent,
)

SET_PARAM = proto_v1.MSG_SET_PARAM


def _optional_evidence_dir() -> pathlib.Path | None:
    raw = os.environ.get("PULT_TEST_EVIDENCE_DIR", "").strip()
    return pathlib.Path(raw) if raw else None


def _index(module, param_id: str) -> int:
    for i, param in enumerate(module._params):
        if param.param_id == param_id:
            return i
    raise AssertionError(param_id)


def _wire_bridge_ack(bench: Bench, bridge: PultBridge) -> None:
    orig = bench.t._cb

    def on_ack(ev: dict) -> None:
        bridge._on_param_ack(ev)
        if orig.on_param_ack:
            orig.on_param_ack(ev)

    bench.t._cb = dataclasses.replace(orig, on_param_ack=on_ack)


def _coalescer_intent(co: param_write.ParamCoalescer, pid: str) -> dict | None:
    if co._inflight and str(co._inflight.get("param_id")) == pid:
        return co._inflight
    return co._desired.get(pid)


class TestFix3GenerationRed(unittest.TestCase):
    """Documents b99a479 split: bridge _param_write_gen vs ParamCoalescer._generation."""

    def test_coalescer_gen_lags_bridge_after_host_refusals_pattern(self) -> None:
        wire = _ScriptedWire()
        co = param_write.ParamCoalescer(
            wire.send, wire.retransmit, wire.status_of, lambda _intent: None,
        )
        idx = 5
        base_intent = _intent(1.0, index=idx, param_id="tone.hpf_on")
        co.offer(dict(base_intent))
        co_gen = int(co._desired["tone.hpf_on"]["generation"])
        bridge_gen_after_two_refusals_and_one_write = 3
        self.assertEqual(co_gen, 1)
        self.assertLess(
            co_gen, bridge_gen_after_two_refusals_and_one_write,
            "pre-fix: coalescer and bridge used different ID spaces",
        )


class TestFix3GenerationE2E(unittest.TestCase):
    def test_refuse_twice_then_write_shares_generation_and_confirms(self) -> None:
        b = Bench()
        try:
            b.bring_up()
            bridge = PultBridge(
                clock=b.clock, settings_path=temp_settings_path("fix3_gen"),
            )
            bridge._model = b.t._model.model
            bridge._state["link"] = {
                "can_write": True,
                "role": proto_v1.ROLE_CONTROLLER,
                "session_id": int(b.t._link.session_id),
                "boot_id": int(b.t._link.device.boot_id),
            }
            bridge._state["port_open"] = True
            bridge._state["link_status"] = "online"
            pid = "tone.hpf_on"
            bridge._transport = None
            r1 = bridge.set_param(pid, 1.0)
            r2 = bridge.set_param(pid, 0.0)
            self.assertFalse(r1.get("ok"))
            self.assertFalse(r2.get("ok"))
            live = bridge.get_state()["param_live"]["by_id"][pid]
            self.assertEqual(int(live["generation"]), 2)

            bridge._transport = b.t
            _wire_bridge_ack(b, bridge)
            hit = bridge.set_param(pid, 1.0)
            self.assertTrue(hit.get("ok"), hit)
            bridge_gen = int(hit["generation"])
            self.assertEqual(bridge_gen, 3)

            before = len(b.frames())

            def sent_param() -> bool:
                return len([f for f in b.frames()[before:] if f.type == SET_PARAM]) >= 1

            for _ in range(80):
                b.quiet(0.02)
                b.clock.advance(0.02)
                queued = _coalescer_intent(b.t._params, pid)
                if queued is not None and sent_param():
                    break
            queued = _coalescer_intent(b.t._params, pid)
            self.assertIsNotNone(queued, "ParamCoalescer must hold the queued intent")
            self.assertEqual(
                int(queued["generation"]), bridge_gen,
                "bridge and coalescer must share one operation id",
            )
            b.wait(sent_param, "SET_PARAM on wire")
            frame = [f for f in b.frames()[before:] if f.type == SET_PARAM][-1]
            b.answer_with_module(frame)
            b.quiet(0.1)
            b.clock.advance(param_write.PARAM_CONFIRM_S + 0.1)
            b.quiet(0.05)

            live = bridge.get_state()["param_live"]["by_id"][pid]
            self.assertIn(live.get("status"), ("live", "confirmed", "rejected"))
            self.assertNotEqual(live.get("status"), "pending")

            idx_gain = _index(b.module, "tone.ls_gain")
            hit2 = bridge.set_param("tone.ls_gain", -2.0)
            self.assertTrue(hit2.get("ok"), hit2)
            self.assertEqual(int(hit2["generation"]), 1)
            b.quiet(0.1)
            q2 = _coalescer_intent(b.t._params, "tone.ls_gain")
            self.assertIsNotNone(q2)
            self.assertEqual(int(q2["generation"]), int(hit2["generation"]))
            self.assertEqual(int(q2["index"]), idx_gain)
        finally:
            b.stop()


class TestFix3StaleLiveDom(unittest.TestCase):
    def test_stale_live_red_on_b99a479(self) -> None:
        node = shutil.which("node")
        if node is None:
            raise unittest.SkipTest("node missing")
        script = pathlib.Path(__file__).with_name("pult_param_fix3_stale_live_red_probe.js")
        proc = subprocess.run(
            [node, str(script)],
            capture_output=True,
            text=True,
            timeout=60,
            cwd=str(_ROOT),
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        ev_dir = _optional_evidence_dir()
        if ev_dir:
            (ev_dir / "pult-param-fix3-red-evidence.txt").write_text(out, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("OK fix3 stale-live red probe", proc.stdout)

    def test_stale_live_green_on_head(self) -> None:
        node = shutil.which("node")
        if node is None:
            raise unittest.SkipTest("node missing")
        proc = subprocess.run(
            [node, str(pathlib.Path(__file__).with_name("pult_param_fix3_dom.js"))],
            capture_output=True,
            text=True,
            timeout=60,
            cwd=str(_ROOT),
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        ev_dir = _optional_evidence_dir()
        if ev_dir:
            (ev_dir / "pult-param-fix3-green-evidence.txt").write_text(out, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("OK fix3 stale-live green", proc.stdout)


class TestFix3RegressionBundle(unittest.TestCase):
    def test_fix2_dom_still_green(self) -> None:
        node = shutil.which("node")
        if node is None:
            raise unittest.SkipTest("node missing")
        proc = subprocess.run(
            [node, str(pathlib.Path(__file__).with_name("pult_param_fix2_dom.js"))],
            capture_output=True,
            text=True,
            timeout=90,
            cwd=str(_ROOT),
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()