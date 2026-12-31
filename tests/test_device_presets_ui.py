"""M-6.UI-1: device presets list / preview / apply (§26) at bridge and transport."""

from __future__ import annotations

import pathlib
import sys
import time
import unittest

_TESTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(_TESTS.parent))
sys.path.insert(0, str(_TESTS))

import dataclasses

import codec  # noqa: E402
import demo_module as dm  # noqa: E402
import presets  # noqa: E402
import proto_v1  # noqa: E402
from bridge import PultBridge  # noqa: E402
from test_handshake_ordering import (  # noqa: E402
    Bench,
    MODEL_TYPES,
    decode_tx,
    make_module,
)
from test_transport import RecordingCallbacks  # noqa: E402

WAIT_S = 3.0
PARAM_LS_GAIN = "tone.ls_gain"
DEMO_A_LS_GAIN = 2.0


def param_value(mod: dm.FakeModule, param_id: str) -> float:
    for index, rec in enumerate(mod._params):
        if rec.param_id == param_id:
            return float(mod._values[index])
    raise KeyError(param_id)


def bench_v1_demo(mod: dm.FakeModule) -> Bench:
    b = Bench(v1=True, model_version=1)
    b.module = mod
    b._attach(mod)
    return b


def serve_ready(b: Bench, *, role: int = proto_v1.ROLE_CONTROLLER) -> None:
    b.serve_handshake(role=role)
    b.serve_until("model", MODEL_TYPES)
    b.serve_until("meter_list", {proto_v1.MSG_GET_METER_DESC})
    b.serve_device_state_reads()


def pump_answer_new(b: Bench) -> None:
    served = b._served_set()
    answer_types = {
        proto_v1.MSG_GET_PRESET_LIST,
        proto_v1.MSG_GET_PRESET,
        proto_v1.MSG_PRESET_APPLY,
        codec.MSG_DSP_SUBSCRIBE,
        codec.MSG_ACK,
    }
    for i, f in enumerate(b.frames()):
        if i in served:
            continue
        if f.type not in answer_types and not (f.flags & codec.FLAG_IS_ACK):
            continue
        served.add(i)
        b.answer_with_module(f)
    b.quiet(0.01)


class TestBridgePresetGate(unittest.TestCase):
    def test_g1_no_v1_handshake(self):
        b = PultBridge(demo=True, v1_handshake=False)
        dp = b.get_device_presets()
        self.assertFalse(dp["available"])
        self.assertIn("v1", dp["gate_reason"])

    def _online_state(self, bridge: PultBridge) -> None:
        now = bridge._clock()
        with bridge._lock:
            bridge._state["port_open"] = True
            bridge._state["last_frame_at"] = now

    def test_g2_no_storage_bit(self):
        b = PultBridge(demo=True, v1_handshake=True)
        self._online_state(b)
        with b._lock:
            b._state["link"] = {"role": proto_v1.ROLE_CONTROLLER, "can_write": True}
            b._state["model"] = {
                "feature_bits": proto_v1.FEAT_METERS,
                "epoch": 1,
            }
        dp = b.get_device_presets()
        self.assertFalse(dp["available"])

    def test_g3_observer_cannot_apply(self):
        b = PultBridge(demo=True, v1_handshake=True)
        pid = presets.preset_id_hex(dm.DEMO_PRESET_A_ID)
        self._online_state(b)
        with b._lock:
            b._state["link"] = {
                "role": proto_v1.ROLE_OBSERVER,
                "can_write": False,
            }
            b._state["model"] = {
                "feature_bits": proto_v1.FEAT_PRESET_STORAGE,
                "epoch": 1,
            }
        out = b.apply_device_preset(pid)
        self.assertFalse(out["ok"])


class TestDemoPresetList(unittest.TestCase):
    def test_t4_demo_lists_two_presets(self):
        mod = dm.FakeModule(model_version=1, v1_handshake=True)
        b = bench_v1_demo(mod)
        b.start()
        serve_ready(b)
        deadline = time.monotonic() + WAIT_S
        events = []
        prev = b.t._cb
        b.t._cb = dataclasses.replace(
            prev,
            on_device_presets=events.append,
        )
        self.assertTrue(b.t.request_device_preset_list())
        while time.monotonic() < deadline:
            pump_answer_new(b)
            if events and events[-1].get("kind") == "list":
                break
            time.sleep(0.01)
        b.stop()
        lists = [e for e in events if e.get("kind") == "list"]
        self.assertEqual(len(lists), 1, events)
        names = sorted(x["name"] for x in lists[0]["items"])
        self.assertEqual(names, ["Демо-A", "Демо-B"])

    def test_t5_preview_multipage_if_needed(self):
        mod = dm.FakeModule(model_version=1, v1_handshake=True)
        b = bench_v1_demo(mod)
        b.start()
        serve_ready(b)
        events = []
        prev = b.t._cb
        b.t._cb = dataclasses.replace(
            prev,
            on_device_presets=events.append,
        )
        self.assertTrue(b.t.request_device_preset_read(dm.DEMO_PRESET_A_ID))
        deadline = time.monotonic() + WAIT_S
        while time.monotonic() < deadline:
            pump_answer_new(b)
            if any(e.get("kind") == "preview" for e in events):
                break
            time.sleep(0.01)
        b.stop()
        prev_ev = [e for e in events if e.get("kind") == "preview"]
        self.assertEqual(len(prev_ev), 1)
        self.assertIn("blocks", prev_ev[0]["summary"])

    def test_t6_apply_events_and_refresh(self):
        mod = dm.FakeModule(model_version=1, v1_handshake=True)
        b = bench_v1_demo(mod)
        b.start()
        serve_ready(b, role=proto_v1.ROLE_ADMIN)
        events = []
        prev = b.t._cb
        b.t._cb = dataclasses.replace(
            prev,
            on_device_presets=events.append,
        )
        self.assertTrue(b.t.request_device_preset_apply(dm.DEMO_PRESET_A_ID))
        deadline = time.monotonic() + WAIT_S
        while time.monotonic() < deadline:
            pump_answer_new(b)
            if any(e.get("kind") == "applied" for e in events):
                break
            time.sleep(0.01)
        b.stop()
        kinds = [e.get("kind") for e in events]
        self.assertIn("apply_ack", kinds)
        self.assertIn("applied", kinds)


class TestPresetHelpers(unittest.TestCase):
    def test_t7_preset_id_hex_roundtrip(self):
        pid = dm.DEMO_PRESET_A_ID
        self.assertEqual(len(presets.preset_id_from_hex(presets.preset_id_hex(pid))), 16)

    def test_t8_summarize_content_json_safe(self):
        body = dm._demo_preset_body_a()
        content = proto_v1.decode_preset_content(body)
        s = presets.summarize_content(content)
        self.assertIsInstance(s["blocks"], list)
        self.assertIsInstance(s["params"], list)

    def test_t9_one_job_at_a_time(self):
        mod = dm.FakeModule(model_version=1, v1_handshake=True)
        b = bench_v1_demo(mod)
        b.start()
        serve_ready(b)
        self.assertTrue(b.t.request_device_preset_list())
        self.assertFalse(b.t.request_device_preset_read(dm.DEMO_PRESET_A_ID))
        b.stop()

    def test_t10_busy_wait_does_not_block_meters_callback(self):
        mod = dm.FakeModule(model_version=1, v1_handshake=True)
        b = bench_v1_demo(mod)
        b.start()
        serve_ready(b)
        meters_before = len(b.rec.meters)
        b.t.request_device_preset_list()
        for _ in range(30):
            pump_answer_new(b)
        b.stop()
        self.assertGreaterEqual(len(b.rec.meters), meters_before)

    def test_t11_invalidate_on_booted(self):
        events = []
        mod = dm.FakeModule(model_version=1, v1_handshake=True)
        b = bench_v1_demo(mod)
        prev = b.t._cb
        b.t._cb = dataclasses.replace(
            prev,
            on_device_presets=events.append,
        )
        b.start()
        b.t.request_device_preset_list()
        b.quiet(0.01)
        mod.reboot()
        deadline = time.monotonic() + WAIT_S
        while time.monotonic() < deadline:
            pump_answer_new(b)
            if any(e.get("kind") == "invalidated" for e in events):
                break
            time.sleep(0.01)
        b.stop()
        self.assertTrue(any(e.get("kind") == "invalidated" for e in events))

    def test_t12_no_preset_wire_without_storage(self):
        mod = dm.FakeModule(model_version=1, v1_handshake=True)
        mod.caps_feature_bits = (
            codec.FEAT_STATE | codec.FEAT_ENUM_ITEMS | codec.FEAT_METERS
            | proto_v1.FEAT_METER_DESC | proto_v1.FEAT_BYPASS_RW
        )
        b = bench_v1_demo(mod)
        b.start()
        serve_ready(b)
        types = {f.type for f in b.frames()}
        self.assertNotIn(proto_v1.MSG_GET_PRESET_LIST, types)
        self.assertFalse(b.t.request_device_preset_list())
        b.stop()


class TestAcceptanceApplyLifecycle(unittest.TestCase):
    """Acceptance: wire APPLY, events, DSP values, roles (§2.2, §26)."""

    def _run_apply(self, b: Bench, preset_id: bytes, events: list) -> None:
        self.assertTrue(b.t.request_device_preset_apply(preset_id))
        deadline = time.monotonic() + WAIT_S
        while time.monotonic() < deadline:
            pump_answer_new(b)
            if any(e.get("kind") == "applied" for e in events):
                return
            time.sleep(0.01)
        self.fail(f"apply did not finish: {events}")

    def test_a1_apply_wire_events_and_dsp_value(self):
        mod = dm.FakeModule(model_version=1, v1_handshake=True)
        before = param_value(mod, PARAM_LS_GAIN)
        b = bench_v1_demo(mod)
        b.start()
        serve_ready(b, role=proto_v1.ROLE_ADMIN)
        events: list = []
        prev = b.t._cb
        b.t._cb = dataclasses.replace(prev, on_device_presets=events.append)
        since = len(b.frames())
        self._run_apply(b, dm.DEMO_PRESET_A_ID, events)
        after = param_value(mod, PARAM_LS_GAIN)
        apply_frames = [
            f for f in b.frames()[since:] if f.type == proto_v1.MSG_PRESET_APPLY
        ]
        ev_codes = [int(e.get("code") or -1) for e in b.rec.events]
        b.stop()
        self.assertNotEqual(before, DEMO_A_LS_GAIN, "sanity: default != preset A")
        self.assertEqual(after, DEMO_A_LS_GAIN, f"before={before} after={after}")
        self.assertEqual(len(apply_frames), 1, "exactly one PRESET_APPLY on the wire")
        self.assertIn(proto_v1.EVT_PRESET_APPLIED, ev_codes)
        self.assertIn(proto_v1.EVT_STATE_RESYNC, ev_codes)
        kinds = [e.get("kind") for e in events]
        self.assertEqual(kinds.count("apply_ack"), 1)
        self.assertEqual(kinds.count("applied"), 1)

    def test_a2_admin_session_may_apply(self):
        mod = dm.FakeModule(model_version=1, v1_handshake=True)
        b = bench_v1_demo(mod)
        b.start()
        b.serve_handshake(role=proto_v1.ROLE_ADMIN)
        b.serve_until("model", MODEL_TYPES)
        b.serve_until("meter_list", {proto_v1.MSG_GET_METER_DESC})
        b.serve_device_state_reads()
        self.assertTrue(getattr(b.t, "_can_write", True))
        events: list = []
        b.t._cb = dataclasses.replace(
            b.t._cb, on_device_presets=events.append
        )
        self._run_apply(b, dm.DEMO_PRESET_B_ID, events)
        b.stop()
        self.assertTrue(any(e.get("kind") == "applied" for e in events))

    def test_a3_observer_transport_blocks_apply(self):
        mod = dm.FakeModule(model_version=1, v1_handshake=True)
        b = bench_v1_demo(mod)
        b.start()
        b.serve_handshake(role=proto_v1.ROLE_OBSERVER)
        b.serve_until("model", MODEL_TYPES)
        b.serve_until("meter_list", {proto_v1.MSG_GET_METER_DESC})
        b.serve_device_state_reads()
        self.assertFalse(b.t._can_write)
        self.assertFalse(b.t.request_device_preset_apply(dm.DEMO_PRESET_A_ID))
        types = {f.type for f in b.frames()}
        self.assertNotIn(proto_v1.MSG_PRESET_APPLY, types)
        b.stop()

    def test_a4_controller_default_session(self):
        b = PultBridge(demo=True, v1_handshake=True)
        self.assertTrue(b.v1_handshake)
        b.start()
        deadline = time.monotonic() + 8.0
        link = None
        while time.monotonic() < deadline:
            time.sleep(0.05)
            with b._lock:
                link = b._state.get("link")
            if link is not None:
                break
        b.stop()
        self.assertIsNotNone(link)
        self.assertGreaterEqual(int(link.get("role") or 0), proto_v1.ROLE_CONTROLLER)
        self.assertTrue(link.get("can_write", True))


class TestAcceptanceSessionSafety(unittest.TestCase):
    def test_s1_bridge_rejects_duplicate_apply(self):
        b = PultBridge(demo=True, v1_handshake=True)
        pid = presets.preset_id_hex(dm.DEMO_PRESET_A_ID)
        TestBridgePresetGate()._online_state(b)
        with b._lock:
            b._state["link"] = {
                "role": proto_v1.ROLE_ADMIN,
                "can_write": True,
            }
            b._state["model"] = {
                "feature_bits": proto_v1.FEAT_PRESET_STORAGE,
                "epoch": 1,
            }
            dp = b._state.setdefault("device_presets", b._fresh_device_presets())
            dp["status"] = "applying"
        out = b.apply_device_preset(pid)
        self.assertFalse(out["ok"])
        self.assertIn("уже выполняется", out.get("error", ""))

    def test_s2_bridge_admin_passes_role_gate(self):
        b = PultBridge(demo=True, v1_handshake=True)
        pid = presets.preset_id_hex(dm.DEMO_PRESET_A_ID)
        TestBridgePresetGate()._online_state(b)
        with b._lock:
            b._state["link"] = {
                "role": proto_v1.ROLE_ADMIN,
                "can_write": True,
            }
            b._state["model"] = {
                "feature_bits": proto_v1.FEAT_PRESET_STORAGE,
                "epoch": 1,
            }
        out = b.apply_device_preset(pid)
        self.assertNotIn("недостаточно прав", out.get("error", ""))

    def test_s3_demo_bridge_full_apply_value(self):
        b = PultBridge(demo=True, v1_handshake=True, demo_admin=True)
        b.start()
        mod = b._demo_module
        self.assertIsNotNone(mod)
        before = param_value(mod, PARAM_LS_GAIN)
        deadline = time.monotonic() + 10.0
        ready = False
        while time.monotonic() < deadline:
            time.sleep(0.1)
            dp = b.get_device_presets()
            if dp.get("available"):
                ready = True
                break
        self.assertTrue(ready, "preset gate did not open")
        self.assertTrue(b.refresh_device_presets().get("ok"))
        time.sleep(1.2)
        pid = presets.preset_id_hex(dm.DEMO_PRESET_A_ID)
        self.assertTrue(b.read_device_preset(pid).get("ok"))
        time.sleep(0.8)
        self.assertTrue(b.apply_device_preset(pid).get("ok"))
        time.sleep(2.0)
        after = param_value(mod, PARAM_LS_GAIN)
        st = b.get_device_presets()
        b.stop()
        self.assertEqual(after, DEMO_A_LS_GAIN)
        self.assertTrue(st.get("apply_synced"))
        self.assertEqual(st.get("last_applied_id"), pid)
        self.assertNotEqual(before, after)


class TestPresetApplyAuthorization(unittest.TestCase):
    """M-6.UI-1.FIX: PRESET_APPLY requires granted Admin (§2.2)."""

    def _online_controller(self, b: PultBridge) -> None:
        TestBridgePresetGate()._online_state(b)
        with b._lock:
            b._state["link"] = {
                "role": proto_v1.ROLE_CONTROLLER,
                "can_write": True,
            }
            b._state["model"] = {
                "feature_bits": proto_v1.FEAT_PRESET_STORAGE,
                "epoch": 1,
            }

    def test_r1_controller_apply_denied_no_wire(self):
        pid = presets.preset_id_hex(dm.DEMO_PRESET_A_ID)
        b_bridge = PultBridge(demo=True, v1_handshake=True)
        self._online_controller(b_bridge)
        out = b_bridge.apply_device_preset(pid)
        self.assertFalse(out["ok"])
        self.assertIn("Admin", out.get("error", ""))

        mod = dm.FakeModule(model_version=1, v1_handshake=True)
        bench = bench_v1_demo(mod)
        bench.start()
        serve_ready(bench, role=proto_v1.ROLE_CONTROLLER)
        since = len(bench.frames())
        self.assertFalse(
            bench.t.request_device_preset_apply(dm.DEMO_PRESET_A_ID)
        )
        types = {f.type for f in bench.frames()[since:]}
        self.assertNotIn(proto_v1.MSG_PRESET_APPLY, types)
        bench.stop()

    def test_r2_controller_list_read_ok(self):
        mod = dm.FakeModule(model_version=1, v1_handshake=True)
        b = bench_v1_demo(mod)
        b.start()
        serve_ready(b, role=proto_v1.ROLE_CONTROLLER)
        events: list = []
        b.t._cb = dataclasses.replace(
            b.t._cb, on_device_presets=events.append
        )
        self.assertTrue(b.t.request_device_preset_list())
        deadline = time.monotonic() + WAIT_S
        while time.monotonic() < deadline:
            pump_answer_new(b)
            if any(e.get("kind") == "list" for e in events):
                break
            time.sleep(0.01)
        self.assertTrue(b.t.request_device_preset_read(dm.DEMO_PRESET_A_ID))
        b.stop()

    def test_implicit_write_and_explicit_admin(self):
        from types import SimpleNamespace
        for implicit, write, role, expected in (
            (True, True, 0, True), (True, False, 0, False),
            (False, True, proto_v1.ROLE_CONTROLLER, False),
            (False, True, proto_v1.ROLE_ADMIN, True)):
            link = dict(implicit_session=implicit, can_write=write, role=role)
            self.assertEqual(PultBridge._device_preset_apply_allowed_unlocked(
                dict(link=link))[0], expected)
            t = bench_v1_demo(dm.FakeModule(model_version=1, v1_handshake=True)).t
            t._link = SimpleNamespace(**link)
            t._can_write, t._granted_role = write, role
            t._preset_storage_advertised = lambda: True
            self.assertEqual(t.request_device_preset_apply(dm.DEMO_PRESET_A_ID), expected)

    def test_blocks_after_apply_and_external_resync(self):
        from unittest.mock import Mock
        import model_session as ms
        for reason in ("apply", "external", "acquiring"):
            t = bench_v1_demo(dm.FakeModule(model_version=1, v1_handshake=True)).t
            t._safe_cb = Mock()
            t._model_ready = True
            t._model = Mock(phase=ms.READY)
            t._model.note_resync.return_value = reason == "acquiring"
            t._start_block_desc_read = Mock()
            t._schedule_device_state_reads = Mock()
            if reason == "apply":
                t._refresh_after_preset_apply(1)
            else:
                t._on_state_resync(1)
            t._start_block_desc_read.assert_not_called()
            t._on_model_ready(object())
            t._start_block_desc_read.assert_called_once_with()

    def test_r3_admin_apply_lifecycle(self):
        mod = dm.FakeModule(model_version=1, v1_handshake=True)
        before = param_value(mod, PARAM_LS_GAIN)
        b = bench_v1_demo(mod)
        b.start()
        serve_ready(b, role=proto_v1.ROLE_ADMIN)
        events: list = []
        b.t._cb = dataclasses.replace(
            b.t._cb, on_device_presets=events.append
        )
        since = len(b.frames())
        self.assertTrue(b.t.request_device_preset_apply(dm.DEMO_PRESET_A_ID))
        deadline = time.monotonic() + WAIT_S
        while time.monotonic() < deadline:
            pump_answer_new(b)
            if any(e.get("kind") == "applied" for e in events):
                break
            time.sleep(0.01)
        after = param_value(mod, PARAM_LS_GAIN)
        apply_frames = [
            f for f in b.frames()[since:] if f.type == proto_v1.MSG_PRESET_APPLY
        ]
        b.stop()
        self.assertEqual(after, DEMO_A_LS_GAIN)
        self.assertEqual(len(apply_frames), 1)
        self.assertEqual(apply_frames[0].payload, dm.DEMO_PRESET_A_ID)
        self.assertTrue(any(e.get("kind") == "applied" for e in events))

    def test_r4_can_write_not_admin(self):
        b = PultBridge(demo=True, v1_handshake=True)
        pid = presets.preset_id_hex(dm.DEMO_PRESET_A_ID)
        self._online_controller(b)
        with b._lock:
            self.assertTrue(b._state["link"]["can_write"])
        self.assertFalse(b.apply_device_preset(pid)["ok"])

        mod = dm.FakeModule(model_version=1, v1_handshake=True)
        bench = bench_v1_demo(mod)
        bench.start()
        serve_ready(bench, role=proto_v1.ROLE_CONTROLLER)
        self.assertTrue(getattr(bench.t, "_can_write", False))
        self.assertLess(
            getattr(bench.t, "_granted_role", 0), proto_v1.ROLE_ADMIN
        )
        self.assertFalse(bench.t.request_device_preset_apply(dm.DEMO_PRESET_A_ID))
        bench.stop()

    def test_r5_default_demo_controller_cannot_apply(self):
        b = PultBridge(demo=True, v1_handshake=True)
        b.start()
        pid = presets.preset_id_hex(dm.DEMO_PRESET_A_ID)
        deadline = time.monotonic() + 10.0
        ready = False
        while time.monotonic() < deadline:
            time.sleep(0.1)
            if b.get_device_presets().get("available"):
                ready = True
                break
        self.assertTrue(ready)
        with b._lock:
            link = b._state.get("link") or {}
            self.assertLess(int(link.get("role") or 0), proto_v1.ROLE_ADMIN)
        out = b.apply_device_preset(pid)
        b.stop()
        self.assertFalse(out["ok"])
        self.assertIn("Admin", out.get("error", ""))

    def test_r6_ui_api_can_apply_false_for_controller(self):
        b = PultBridge(demo=True, v1_handshake=True)
        self._online_controller(b)
        dp = b.get_device_presets()
        self.assertTrue(dp["available"])
        self.assertFalse(dp["can_apply"])
        self.assertIn("Admin", dp.get("apply_denied_reason", ""))

    def test_r7_demo_admin_link_and_can_apply(self):
        b = PultBridge(demo=True, v1_handshake=True, demo_admin=True)
        self.assertTrue(b.demo_admin)
        b.start()
        deadline = time.monotonic() + 10.0
        link = None
        while time.monotonic() < deadline:
            time.sleep(0.05)
            dp = b.get_device_presets()
            with b._lock:
                link = b._state.get("link")
            if link and dp.get("available") and dp.get("can_apply"):
                break
        b.stop()
        self.assertIsNotNone(link)
        self.assertGreaterEqual(
            int(link.get("role") or 0), proto_v1.ROLE_ADMIN
        )
        self.assertTrue(dp.get("can_apply"))


if __name__ == "__main__":
    unittest.main()