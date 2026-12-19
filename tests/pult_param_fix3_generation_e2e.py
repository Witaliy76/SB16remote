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


def _wire_bridge_transport(
    bench, bridge, proto_v1, *, ack_tap: list[dict] | None = None,
) -> None:
    orig = bench.t._cb

    def on_ack(ev: dict) -> None:
        if ack_tap is not None:
            intent = ev.get("intent") or {}
            ack_tap.append({
                "kind": str(ev.get("kind") or ""),
                "status": str(ev.get("status") or ""),
                "value": ev.get("value"),
                "generation": ev.get("generation"),
                "intent_boot": int(intent.get("boot_id") or 0),
                "link_boot": int((bridge._state.get("link") or {}).get("boot_id") or 0),
            })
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


def _set_link_session(bench, bridge, session_id: int) -> None:
    bridge._state["link"]["session_id"] = int(session_id)
    link = bench.t._link
    sess = link.session
    if sess is not None:
        bench.t._link = dataclasses.replace(
            link, session=dataclasses.replace(sess, session_id=int(session_id)),
        )


def _set_link_boot(bench, bridge, boot_id: int) -> None:
    """Update transport Link and bridge view together (device.boot_id is frozen in place)."""
    link = bench.t._link
    dev = dataclasses.replace(link.device, boot_id=int(boot_id))
    bench.t._link = dataclasses.replace(link, device=dev)
    bridge._state["link"]["boot_id"] = int(boot_id)


def _assert_pending(bridge, pid: str, value: float) -> dict:
    live = bridge.get_state()["param_live"]["by_id"][pid]
    assert live.get("status") == "pending", live
    assert abs(float(live.get("pending", 0)) - value) < 1e-6, live
    return live


def _resync_model_after_stale_layout_wire(bench, bridge) -> None:
    """Foreign layout on wire resets transport model session; re-read through Bench."""
    from test_handshake_ordering import MODEL_TYPES

    since = max(0, len(bench.frames()) - 400)
    deadline = float(bench.clock()) + 8.0
    while float(bench.clock()) < deadline:
        live = bench.t._live_model()
        if live is not None and bench.t._traffic_ready():
            bridge._model = live
            return
        hit = bench._find_unserved(MODEL_TYPES, since)
        if hit is not None:
            i, f = hit
            bench._served_set().add(i)
            bench.answer_with_module(f)
            bench.quiet(0.08)
            continue
        hit_ds = bench._find_device_state_read(since)
        if hit_ds is not None:
            i, f = hit_ds
            bench._served_set().add(i)
            bench.answer_with_module(f)
            bench.quiet(0.08)
            continue
        bench.quiet(0.05)
        bench.clock.advance(0.05)
    raise AssertionError(
        f"transport model not ready after stale-layout wire "
        f"(live={bench.t._live_model()!r}, traffic={bench.t._traffic_ready()})",
    )


def run_stale_layout_wire_then_confirm_on_current_model() -> None:
    """Wire foreign layout_fp must not confirm; resync model; production confirm 5.0."""
    param_write, PultBridge, proto_v1 = _modules()
    Bench, temp_settings_path = _bench_deps()
    set_param_type = proto_v1.MSG_SET_PARAM
    pid2 = "tone.ls_gain"
    b = Bench()
    try:
        b.bring_up()
        bridge = PultBridge(
            clock=b.clock, settings_path=temp_settings_path("fix3_layout_wire"),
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
        bridge._transport = b.t
        _wire_bridge_transport(b, bridge, proto_v1)
        hit = bridge.set_param(pid2, 5.0)
        assert hit.get("ok"), hit
        _assert_pending(bridge, pid2, 5.0)
        idx2 = _index(b.module, pid2)
        layout = int(bridge._model.layout_fp)
        stale_layout = (layout ^ 0x00010000) & 0xFFFFFFFF
        _push_param_on_wire(b, idx2, -2.0, stale_layout, 0, link_sess)
        _assert_pending(bridge, pid2, 5.0)
        _resync_model_after_stale_layout_wire(b, bridge)
        before = len(b.frames())
        retry = bridge.set_param(pid2, 5.0)
        assert retry.get("ok"), retry
        frame = _wait_set_param(b, before, set_param_type)
        _complete_set_param_production(b, frame, bridge, pid2, param_write)
        assert_param_live(bridge, pid2, 5.0)
    finally:
        b.stop()


# Filled by ``run_refuse_refuse_write_green`` for reporting.
LAST_BOOT_PROOF: dict[str, int] = {}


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
    global LAST_BOOT_PROOF
    ack_tap: list[dict] = []
    LAST_BOOT_PROOF.clear()
    b = Bench()
    try:
        b.bring_up()
        bridge = PultBridge(
            clock=b.clock, settings_path=temp_settings_path("fix3_gen_green"),
        )
        bridge._model = b.t._model.model
        link_sess = int(b.t._link.session_id)
        link_boot = int(b.t._link.device.boot_id)
        new_link_boot = link_boot + 1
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
        _wire_bridge_transport(b, bridge, proto_v1, ack_tap=ack_tap)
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
        idx2 = _index(b.module, pid2)
        layout = int(bridge._model.layout_fp)
        # Leave a wire ACKd write awaiting PARAM under the current boot (intent boot_id frozen on it).
        hit_boot_stub = bridge.set_param(pid2, 4.0)
        assert hit_boot_stub.get("ok"), hit_boot_stub
        before_boot_stub = len(b.frames())
        frame_boot_stub = _wait_set_param(b, before_boot_stub, set_param_type)
        _push_ack_on_wire(b, int(frame_boot_stub.seq), proto_v1.AckResult.OK)
        assert b.t._params._awaiting is not None, "expected awaiting after wire ACK"
        assert int(b.t._params._awaiting["boot_id"]) == link_boot
        _set_link_boot(b, bridge, new_link_boot)
        assert int(b.t._link.device.boot_id) == new_link_boot
        assert int(bridge._state["link"]["boot_id"]) == new_link_boot
        assert b.t._params._awaiting is not None, "5.0 must not replace awaiting stub before boot PARAM"
        hit_new = bridge.set_param(pid2, 5.0)
        assert hit_new.get("ok"), hit_new
        _assert_pending(bridge, pid2, 5.0)
        ack_before_boot_param = len(ack_tap)
        # Production PARAM closes the pre-boot awaiting write → confirmed ack with old intent boot.
        _push_param_on_wire(b, idx2, 4.0, layout, 0, link_sess)
        fresh_acks = ack_tap[ack_before_boot_param:]
        boot_confirms = [
            a for a in fresh_acks
            if a.get("kind") == "confirmed"
            and a.get("value") is not None
            and abs(float(a["value"]) - 4.0) < 1e-6
        ]
        assert boot_confirms, f"expected confirmed ack for 4.0, got: {fresh_acks}"
        boot_ev = boot_confirms[-1]
        assert boot_ev["intent_boot"] == link_boot, boot_ev
        assert boot_ev["link_boot"] == new_link_boot, boot_ev
        assert boot_ev["intent_boot"] != boot_ev["link_boot"]
        LAST_BOOT_PROOF.update({
            "intent_boot_id": int(boot_ev["intent_boot"]),
            "link_boot_id_at_bridge": int(boot_ev["link_boot"]),
        })
        _assert_pending(bridge, pid2, 5.0)
        _push_param_on_wire(b, idx2, -2.0, layout, 0, link_sess - 1)
        _assert_pending(bridge, pid2, 5.0)
        stale_layout = (layout ^ 0x00010000) & 0xFFFFFFFF
        _push_param_on_wire(b, idx2, -2.0, stale_layout, 0, link_sess)
        _assert_pending(bridge, pid2, 5.0)
        _resync_model_after_stale_layout_wire(b, bridge)
        _push_ack_on_wire(b, int(frame3.seq), proto_v1.AckResult.OK)
        _assert_pending(bridge, pid2, 5.0)
        before4 = len(b.frames())
        again = bridge.set_param(pid2, 5.0)
        assert again.get("ok"), again
        frame4 = _wait_set_param(b, before4, set_param_type)
        val_wire = struct.unpack_from("<f", frame4.payload, 7)[0]
        assert abs(val_wire - 5.0) < 1e-6, val_wire
        _complete_set_param_production(b, frame4, bridge, pid2, param_write)
        live_new = assert_param_live(bridge, pid2, 5.0)
        confirmed.append((pid2 + "@5.0", live_new))
        return confirmed
    finally:
        b.stop()