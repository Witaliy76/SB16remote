"""Shared Bench E2E for FIX3 generation identity (RED probe + GREEN unittest)."""

from __future__ import annotations

import dataclasses
import struct
from typing import Any


def _modules():
    import param_write
    from bridge import PultBridge

    import proto_v1

    return param_write, PultBridge, proto_v1


def _bench_deps():
    from pathlib import Path
    import sys

    tests = Path(__file__).resolve().parent
    if str(tests) not in sys.path:
        sys.path.append(str(tests))
    from pult_test_support import temp_settings_path
    from test_handshake_ordering import Bench

    return Bench, temp_settings_path


def _index(module, param_id: str) -> int:
    for i, param in enumerate(module._params):
        if param.param_id == param_id:
            return i
    raise AssertionError(param_id)


def _wire_bridge_ack(bench, bridge, proto_v1) -> None:
    orig = bench.t._cb

    def on_ack(ev: dict) -> None:
        bridge._on_param_ack(ev)
        if orig.on_param_ack:
            orig.on_param_ack(ev)

    bench.t._cb = dataclasses.replace(orig, on_param_ack=on_ack)


def _coalescer_intent(co, pid: str) -> dict | None:
    if co._inflight and str(co._inflight.get("param_id")) == pid:
        return co._inflight
    return co._desired.get(pid)


def _wait_set_param(bench, before: int, set_param_type: int) -> Any:
    for _ in range(100):
        bench.quiet(0.02)
        bench.clock.advance(0.02)
        sent = [f for f in bench.frames()[before:] if f.type == set_param_type]
        if sent:
            return sent[-1]
    raise AssertionError("timed out for SET_PARAM")


def _assert_write_confirmed(bridge, pid: str, value: float) -> dict:
    with bridge._lock:
        wr = dict(bridge._param_write[pid])
    assert wr.get("status") in ("confirmed", "unchanged"), wr
    assert wr.get("pending") is None, wr
    assert abs(float(wr.get("confirmed", 0)) - value) < 1e-6, wr
    return wr


def _complete_set_param(
    bench, frame, bridge, pid: str, param_write,
) -> dict:
    bench.answer_with_module(frame)
    bench.quiet(0.1)
    idx = _index(bench.module, pid)
    val = struct.unpack_from("<f", frame.payload, 7)[0]
    bench.t._params.note_param(idx, val, bench.clock())
    bench.quiet(0.05)
    bench.clock.advance(param_write.PARAM_CONFIRM_S + 0.15)
    bench.quiet(0.08)
    return bridge.get_state()["param_live"]["by_id"][pid]


def run_refuse_refuse_write_probe() -> dict[str, Any]:
    """Two host refusals, allowed write; report gen mismatch and/or stuck pending."""
    param_write, PultBridge, proto_v1 = _modules()
    Bench, temp_settings_path = _bench_deps()
    set_param_type = proto_v1.MSG_SET_PARAM

    pid = "tone.hpf_on"
    b = Bench()
    out: dict[str, Any] = {
        "bridge_gen": None,
        "co_gen": None,
        "mismatch": False,
        "pending_after_ack": False,
        "status_after_ack": None,
        "error": None,
    }
    try:
        b.bring_up()
        bridge = PultBridge(
            clock=b.clock, settings_path=temp_settings_path("fix3_gen_red"),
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

        bridge._transport = None
        r1 = bridge.set_param(pid, 1.0)
        r2 = bridge.set_param(pid, 0.0)
        if r1.get("ok") or r2.get("ok"):
            out["error"] = "expected two host refusals"
            return out

        bridge._transport = b.t
        _wire_bridge_ack(b, bridge, proto_v1)
        hit = bridge.set_param(pid, 1.0)
        if not hit.get("ok"):
            out["error"] = "expected allowed write: " + str(hit)
            return out
        out["bridge_gen"] = int(hit["generation"])
        before = len(b.frames())
        for _ in range(100):
            b.quiet(0.02)
            b.clock.advance(0.02)
            queued = _coalescer_intent(b.t._params, pid)
            if queued is not None:
                out["co_gen"] = int(queued["generation"])
            if [f for f in b.frames()[before:] if f.type == set_param_type]:
                break
        if out["co_gen"] is None:
            q = _coalescer_intent(b.t._params, pid)
            if q is not None:
                out["co_gen"] = int(q["generation"])
        if out["co_gen"] is not None and out["bridge_gen"] is not None:
            out["mismatch"] = int(out["co_gen"]) != int(out["bridge_gen"])

        frame = _wait_set_param(b, before, set_param_type)
        live = _complete_set_param(b, frame, bridge, pid, param_write)
        out["status_after_ack"] = live.get("status")
        out["pending_after_ack"] = live.get("status") == "pending"
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)
    finally:
        b.stop()
    return out


def run_refuse_refuse_write_green() -> None:
    param_write, PultBridge, proto_v1 = _modules()
    Bench, temp_settings_path = _bench_deps()
    set_param_type = proto_v1.MSG_SET_PARAM

    pid = "tone.hpf_on"
    pid2 = "tone.ls_gain"
    b = Bench()
    try:
        b.bring_up()
        bridge = PultBridge(
            clock=b.clock, settings_path=temp_settings_path("fix3_gen_green"),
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

        bridge._transport = None
        assert not bridge.set_param(pid, 1.0).get("ok")
        assert not bridge.set_param(pid, 0.0).get("ok")

        bridge._transport = b.t
        _wire_bridge_ack(b, bridge, proto_v1)
        hit = bridge.set_param(pid, 1.0)
        assert hit.get("ok"), hit
        bridge_gen = int(hit["generation"])

        before = len(b.frames())
        for _ in range(100):
            b.quiet(0.02)
            b.clock.advance(0.02)
            q = _coalescer_intent(b.t._params, pid)
            if q is not None and [f for f in b.frames()[before:] if f.type == set_param_type]:
                break
        q = _coalescer_intent(b.t._params, pid)
        assert q is not None
        assert int(q["generation"]) == bridge_gen

        frame = _wait_set_param(b, before, set_param_type)
        _complete_set_param(b, frame, bridge, pid, param_write)
        _assert_write_confirmed(bridge, pid, 1.0)

        hit_c1 = bridge.set_param(pid, 1.0)
        hit_c2 = bridge.set_param(pid, 0.0)
        assert hit_c1.get("ok") and hit_c2.get("ok")
        assert int(hit_c2["generation"]) > int(hit_c1["generation"])
        before2 = len(b.frames())
        frame2 = _wait_set_param(b, before2, set_param_type)
        val = struct.unpack_from("<f", frame2.payload, 7)[0]
        assert abs(val - 0.0) < 1e-6, "coalesced value must be newest"
        q2 = _coalescer_intent(b.t._params, pid)
        if q2 is not None:
            assert int(q2["generation"]) == int(hit_c2["generation"])

        _complete_set_param(b, frame2, bridge, pid, param_write)
        _assert_write_confirmed(bridge, pid, 0.0)

        hit2 = bridge.set_param(pid2, -2.0)
        assert hit2.get("ok"), hit2
        before3 = len(b.frames())
        frame3 = _wait_set_param(b, before3, set_param_type)
        _complete_set_param(b, frame3, bridge, pid2, param_write)
        _assert_write_confirmed(bridge, pid2, -2.0)
    finally:
        b.stop()