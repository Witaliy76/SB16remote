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


def _wire_bridge_transport(bench, bridge, proto_v1) -> None:
    orig = bench.t._cb

    def on_ack(ev: dict) -> None:
        bridge._on_param_ack(ev)
        if orig.on_param_ack:
            orig.on_param_ack(ev)

    def on_param(ev: dict) -> None:
        bridge._on_param(ev)
        if orig.on_param:
            orig.on_param(ev)

    bench.t._cb = dataclasses.replace(
        orig, on_param_ack=on_ack, on_param=on_param,
    )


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


def assert_param_live(bridge, pid: str, value: float) -> dict:
    live = bridge.get_state()["param_live"]["by_id"][pid]
    assert live.get("status") != "pending", live
    assert live.get("pending") is None, live
    assert live.get("status") in ("live", "confirmed", "unchanged"), live
    assert abs(float(live["value"]) - value) < 1e-6, live
    return live


def _push_param_on_wire(bench, idx: int, value: float, layout_fp: int, revision: int, origin_sess: int) -> None:
    import proto_v1

    bench.push_frame(
        proto_v1.MSG_PARAM,
        proto_v1.encode_param(
            int(idx), float(value), int(layout_fp) & 0xFFFFFFFF, int(revision), int(origin_sess),
        ),
    )
    bench.quiet(0.12)


def _push_ack_on_wire(bench, seq: int, result: int) -> None:
    import codec

    bench.push_frame(
        codec.MSG_ACK,
        bytes([int(seq) & 0xFF, int(result) & 0xFF]),
        flags=codec.FLAG_IS_ACK,
    )
    bench.quiet(0.12)


def _bump_link_ids(bench, bridge, *, session_id: int | None = None, boot_id: int | None = None) -> None:
    if session_id is not None:
        bridge._state["link"]["session_id"] = int(session_id)
        link = getattr(bench.t, "_link", None)
        if link is not None:
            link.session_id = int(session_id)
    if boot_id is not None:
        bridge._state["link"]["boot_id"] = int(boot_id)


def _complete_set_param_production(
    bench, frame, bridge, pid: str, param_write,
) -> dict:
    """ACK/PARAM/readback only — no manual coalescer injection."""
    bench.answer_with_module(frame)
    deadline = float(bench.clock()) + 8.0
    while float(bench.clock()) < deadline:
        bench.quiet(0.04)
        bench.clock.advance(0.04)
        live = bridge.get_state()["param_live"]["by_id"][pid]
        if live.get("status") != "pending" and live.get("pending") is None:
            if live.get("status") in ("confirmed", "unchanged", "live"):
                break
        if float(bench.clock()) > deadline - 3.0:
            bench.clock.advance(param_write.PARAM_CONFIRM_S + 0.1)
    return bridge.get_state()["param_live"]["by_id"][pid]


def run_refuse_refuse_write_probe() -> dict[str, Any]:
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
        "value_after_ack": None,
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
        if bridge.set_param(pid, 1.0).get("ok") or bridge.set_param(pid, 0.0).get("ok"):
            out["error"] = "expected two host refusals"
            return out
        bridge._transport = b.t
        _wire_bridge_transport(b, bridge, proto_v1)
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
        live = _complete_set_param_production(b, frame, bridge, pid, param_write)
        out["status_after_ack"] = live.get("status")
        out["value_after_ack"] = live.get("value")
        out["pending_after_ack"] = live.get("status") == "pending"
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)
    finally:
        b.stop()
    return out


def run_refuse_refuse_write_green() -> list[tuple[str, dict]]:
    """Returns public param_live rows after each confirm."""
    param_write, PultBridge, proto_v1 = _modules()
    Bench, temp_settings_path = _bench_deps()
    set_param_type = proto_v1.MSG_SET_PARAM
    pid = "tone.hpf_on"
    pid2 = "tone.ls_gain"
    confirmed: list[tuple[str, dict]] = []
    b = Bench()
    try:
        b.bring_up()
        bridge = PultBridge(
            clock=b.clock, settings_path=temp_settings_path("fix3_gen_green"),
        )
        bridge._model = b.t._model.model
        link_sess = int(b.t._link.session_id)
        link_boot = int(b.t._link.device.boot_id)
        bridge._state["link"] = {
            "can_write": True,
            "role": proto_v1.ROLE_CONTROLLER,
            "session_id": link_sess,
            "boot_id": link_boot,
        }
        bridge._state["port_open"] = True
        bridge._state["link_status"] = "online"
        bridge._transport = None
        assert not bridge.set_param(pid, 1.0).get("ok")
        assert not bridge.set_param(pid, 0.0).get("ok")
        bridge._transport = b.t
        _wire_bridge_transport(b, bridge, proto_v1)
        hit = bridge.set_param(pid, 1.0)
        assert hit.get("ok"), hit
        bridge_gen = int(hit["generation"])
        pending_live = bridge.get_state()["param_live"]["by_id"][pid]
        assert pending_live["status"] == "pending"
        assert int(pending_live["generation"]) == bridge_gen
        before = len(b.frames())
        for _ in range(100):
            b.quiet(0.02)
            b.clock.advance(0.02)
            q = _coalescer_intent(b.t._params, pid)
            if q is not None and [f for f in b.frames()[before:] if f.type == set_param_type]:
                break
        q = _coalescer_intent(b.t._params, pid)
        assert q is not None and int(q["generation"]) == bridge_gen
        frame = _wait_set_param(b, before, set_param_type)
        _complete_set_param_production(b, frame, bridge, pid, param_write)
        live1 = assert_param_live(bridge, pid, 1.0)
        confirmed.append((pid + "@1.0", live1))
        hit_c1 = bridge.set_param(pid, 1.0)
        hit_c2 = bridge.set_param(pid, 0.0)
        assert hit_c1.get("ok") and hit_c2.get("ok")
        assert int(hit_c2["generation"]) > int(hit_c1["generation"])
        pl = bridge.get_state()["param_live"]["by_id"][pid]
        assert int(pl["generation"]) == int(hit_c2["generation"])
        frame2 = _wait_set_param(b, len(b.frames()) - 1, set_param_type)
        val = struct.unpack_from("<f", frame2.payload, 7)[0]
        assert abs(val) < 1e-6
        _complete_set_param_production(b, frame2, bridge, pid, param_write)
        live_c = assert_param_live(bridge, pid, 0.0)
        confirmed.append((pid + "@coalesce0", live_c))
        hit2 = bridge.set_param(pid2, -2.0)
        assert hit2.get("ok"), hit2
        assert int(bridge.get_state()["param_live"]["by_id"][pid2]["generation"]) == int(
            hit2["generation"],
        )
        frame3 = _wait_set_param(b, len(b.frames()) - 1, set_param_type)
        _complete_set_param_production(b, frame3, bridge, pid2, param_write)
        live2 = assert_param_live(bridge, pid2, -2.0)
        confirmed.append((pid2, live2))
        hit_new = bridge.set_param(pid2, 5.0)
        assert hit_new.get("ok"), hit_new
        pending_new = bridge.get_state()["param_live"]["by_id"][pid2]
        assert pending_new.get("status") == "pending"
        assert abs(float(pending_new.get("pending", 0)) - 5.0) < 1e-6
        idx2 = _index(b.module, pid2)
        layout = int(bridge._model.layout_fp)
        before4 = len(b.frames())
        frame4 = _wait_set_param(b, before4, set_param_type)
        wire_val = struct.unpack_from("<f", frame4.payload, 7)[0]
        assert abs(wire_val - 5.0) < 1e-6, f"expected 5.0 on wire got {wire_val}"
        _push_param_on_wire(b, idx2, -2.0, layout, 0, link_sess - 1)
        after_stale_param = bridge.get_state()["param_live"]["by_id"][pid2]
        assert after_stale_param.get("status") == "pending", after_stale_param
        assert abs(float(after_stale_param.get("pending", 0)) - 5.0) < 1e-6
        _push_ack_on_wire(b, int(frame3.seq), proto_v1.AckResult.OK)
        after_stale_boot_ack = bridge.get_state()["param_live"]["by_id"][pid2]
        assert after_stale_boot_ack.get("status") == "pending", after_stale_boot_ack
        assert abs(float(after_stale_boot_ack.get("pending", 0)) - 5.0) < 1e-6
        _complete_set_param_production(b, frame4, bridge, pid2, param_write)
        live_new = assert_param_live(bridge, pid2, 5.0)
        confirmed.append((pid2 + "@5.0", live_new))
        return confirmed
    finally:
        b.stop()