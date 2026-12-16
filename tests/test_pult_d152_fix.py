"""D-152.FIX permanent regressions: EQ freshness and authoritative bypass.

These tests pin the defects found after PULT-5 / PULT-6. They stay in the suite.
"""

from __future__ import annotations

import pathlib
import shutil
import struct
import subprocess
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import bypass_write as bp  # noqa: E402
import codec  # noqa: E402
import eq_curve_poll as eqp  # noqa: E402
import proto_v1  # noqa: E402
import transport as tr  # noqa: E402
from test_handshake_ordering import Bench, drain  # noqa: E402
from test_pult4_fix3 import _serve_state_only  # noqa: E402
from test_param_control import SET_PARAM, _index  # noqa: E402
from test_block_control import SET_BLOCK  # noqa: E402
from test_transport import FakeClock  # noqa: E402

GET_EQ = proto_v1.MSG_GET_EQ_CURVE
BYPASS = proto_v1.MSG_BYPASS
GET_BLOCK_DESC = proto_v1.MSG_GET_BLOCK_DESC


def _ctx():
    return {"layout_fp": 1, "epoch": 0, "session_id": 11, "boot_id": 1}


class _Clock:
    def __init__(self, now: float = 10.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _bridge():
    from bridge import PultBridge

    clock = _Clock()
    br = PultBridge(clock=clock)
    br._state["port_open"] = True
    br._state["last_frame_at"] = clock.now
    br._state["link"] = {
        "session_id": 11,
        "boot_id": 1,
        "role": proto_v1.ROLE_CONTROLLER,
        "can_write": True,
    }
    return br, clock


def _curve():
    return {
        "slot": 0,
        "count": 1,
        "f_min_hz": 20,
        "f_max_hz": 20000,
        "points": [{"x": 0.5, "db": 0.0, "cdeg": 0}],
        "at": 10.0,
    }


class TestEqFreshness(unittest.TestCase):
    def test_unchanged_curve_survives_elapsed_time(self) -> None:
        br, clock = _bridge()
        br._on_eq_curve(_curve())
        clock.now = 40.0
        st = br.get_state()
        self.assertIsNotNone(st["eq_curve"])
        self.assertEqual(st["eq_curve_status"], "live")
        self.assertNotEqual(st["eq_curve_status"], "stale")

    def test_stale_curve_revision_not_marked_live(self) -> None:
        br, _clock = _bridge()
        br._eq_config_epoch = 2
        br._on_eq_curve({**_curve(), "config_revision": 1})
        st = br.get_state()
        self.assertIsNotNone(st["eq_curve"])
        self.assertEqual(st["eq_curve_status"], "outdated")

    def test_confirmed_eq_param_marks_outdated_and_keeps_curve(self) -> None:
        br, _clock = _bridge()
        br._on_eq_curve(_curve())
        br._on_param_ack({
            "param_id": "tone.ls_gain",
            "kind": "confirmed",
            "ok": True,
            "status": "confirmed",
            "value": 3.0,
        })
        st = br.get_state()
        self.assertIsNotNone(st["eq_curve"])
        self.assertEqual(st["eq_curve_status"], "outdated")

    def test_session_change_drops_curve(self) -> None:
        br, _clock = _bridge()
        br._on_eq_curve(_curve())
        br._state["link"]["session_id"] = 99
        st = br.get_state()
        self.assertIsNone(st["eq_curve"])


class TestEqFetchRules(unittest.TestCase):
    def _fetcher(self):
        sent = []
        snaps = []

        def send(slot, n):
            sent.append((int(slot), int(n)))
            return len(sent)

        fetcher = eqp.EqCurveFetcher(send, snaps.append, lambda _d: None)
        return fetcher, sent, snaps

    def test_retries_stop_after_one_plus_two(self) -> None:
        clock = FakeClock()
        fetcher, sent, _snaps = self._fetcher()
        fetcher.configure(slot=0)
        fetcher.mark_dirty()
        fetcher.tick(clock(), gate_ok=True, slot=0)
        for _ in range(6):
            clock.advance(eqp.EQ_RESPONSE_TIMEOUT_S + eqp.EQ_MIN_INTERVAL_S + 0.01)
            fetcher.tick(clock(), gate_ok=True, slot=0)
        self.assertEqual(len(sent), 3, sent)
        self.assertTrue(fetcher.diagnostics().exhausted)
        self.assertFalse(fetcher.diagnostics().available)

    def test_unsolicited_curve_is_ignored(self) -> None:
        clock = FakeClock()
        fetcher, _sent, snaps = self._fetcher()
        fetcher.configure(slot=0)
        fetcher.mark_dirty()
        fetcher.tick(clock(), gate_ok=True, slot=0)
        first = proto_v1.encode_eq_curve(0, 20, 20000, (0, 0, 0))
        self.assertTrue(fetcher.on_eq_curve(first, clock(), expected_slot=0))
        stray = proto_v1.encode_eq_curve(0, 20, 20000, (100, 0, -100))
        self.assertFalse(fetcher.on_eq_curve(stray, clock(), expected_slot=0))
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["points"][0]["cdeg"], 0)

    def test_invalid_freq_is_rejected(self) -> None:
        clock = FakeClock()
        fetcher, _sent, snaps = self._fetcher()
        fetcher.configure(slot=0)
        fetcher.mark_dirty()
        fetcher.tick(clock(), gate_ok=True, slot=0)
        payload = struct.pack("<HHHB", 0, 0, 100, 1) + struct.pack("<h", 0)
        self.assertFalse(fetcher.on_eq_curve(payload, clock(), expected_slot=0))
        self.assertEqual(snaps, [])
        self.assertTrue(fetcher.outstanding)

    def test_empty_curve_is_absence(self) -> None:
        clock = FakeClock()
        fetcher, _sent, snaps = self._fetcher()
        fetcher.configure(slot=0)
        fetcher.mark_dirty()
        fetcher.tick(clock(), gate_ok=True, slot=0)
        payload = struct.pack("<HHHB", 0, 20, 20000, 0)
        self.assertTrue(fetcher.on_eq_curve(payload, clock(), expected_slot=0))
        self.assertEqual(snaps, [None])
        self.assertFalse(fetcher.outstanding)

    def test_slot_zero_is_a_real_slot(self) -> None:
        fetcher, sent, _snaps = self._fetcher()
        fetcher.configure(slot=0)
        fetcher.mark_dirty()
        fetcher.tick(0.0, gate_ok=True, slot=0)
        self.assertEqual(sent, [(0, eqp.EQ_POINTS_DEFAULT)])

    def test_eq_slot_comes_from_descriptor_not_name(self) -> None:
        host = SimpleNamespace(_block_catalog=SimpleNamespace(records=[
            SimpleNamespace(type_id="dfe.agc2", name="tone", slot=3),
            SimpleNamespace(type_id="dfe.eq", name="other", slot=0),
        ]))
        self.assertEqual(tr.PultTransport._eq_slot_from_catalog(host), 0)
        self.assertEqual(tr.PultTransport._eq_request_slot(host), 0)

    def test_five_hertz_ceiling_and_no_idle_poll(self) -> None:
        clock = FakeClock()
        fetcher, sent, _snaps = self._fetcher()
        fetcher.configure(slot=1)
        fetcher.mark_dirty()
        fetcher.tick(clock(), gate_ok=True, slot=1)
        fetcher.mark_dirty()
        clock.advance(0.05)
        fetcher.tick(clock(), gate_ok=True, slot=1)
        self.assertEqual(len(sent), 1)
        payload = proto_v1.encode_eq_curve(1, 20, 20000, (0,))
        fetcher.on_eq_curve(payload, clock(), expected_slot=1)
        clock.advance(eqp.EQ_MIN_INTERVAL_S + 0.01)
        fetcher.tick(clock(), gate_ok=True, slot=1)
        self.assertEqual(len(sent), 2, "one final pull after a dirty outstanding")
        fetcher.on_eq_curve(payload, clock(), expected_slot=1)
        for _ in range(5):
            clock.advance(1.0)
            fetcher.tick(clock(), gate_ok=True, slot=1)
        self.assertEqual(len(sent), 2, "idle poll")

    def test_exhaustion_clears_live_snapshot(self) -> None:
        clock = FakeClock()
        fetcher, _sent, snaps = self._fetcher()
        fetcher.configure(slot=0)
        fetcher.mark_dirty()
        fetcher.tick(clock(), gate_ok=True, slot=0)
        payload = proto_v1.encode_eq_curve(0, 20, 20000, (0,))
        fetcher.on_eq_curve(payload, clock(), expected_slot=0)
        self.assertEqual(len(snaps), 1)
        fetcher.mark_dirty()
        fetcher.tick(clock(), gate_ok=True, slot=0)
        for _ in range(6):
            clock.advance(eqp.EQ_RESPONSE_TIMEOUT_S + eqp.EQ_MIN_INTERVAL_S + 0.01)
            fetcher.tick(clock(), gate_ok=True, slot=0)
        self.assertTrue(fetcher.diagnostics().exhausted)
        self.assertEqual(snaps[-1], None)

    def test_pending_final_survives_exhaustion(self) -> None:
        clock = FakeClock()
        fetcher, sent, snaps = self._fetcher()
        fetcher.configure(slot=0)
        fetcher.mark_dirty()
        fetcher.tick(clock(), gate_ok=True, slot=0)
        fetcher.mark_dirty()
        for _ in range(8):
            clock.advance(eqp.EQ_RESPONSE_TIMEOUT_S + eqp.EQ_MIN_INTERVAL_S + 0.01)
            fetcher.tick(clock(), gate_ok=True, slot=0)
        self.assertFalse(fetcher.diagnostics().exhausted)
        self.assertTrue(fetcher.diagnostics().available)
        self.assertGreater(len(sent), 3, sent)
        payload = proto_v1.encode_eq_curve(0, 20, 20000, (50,))
        fetcher.on_eq_curve(payload, clock(), expected_slot=0)
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["points"][0]["cdeg"], 50)

    def test_gate_rearms_one_fetch(self) -> None:
        clock = FakeClock()
        fetcher, sent, snaps = self._fetcher()
        fetcher.configure(slot=1)
        fetcher.mark_dirty()
        fetcher.tick(clock(), gate_ok=True, slot=1)
        fetcher.on_eq_curve(
            proto_v1.encode_eq_curve(1, 20, 20000, (0,)), clock(), expected_slot=1,
        )
        fetcher.tick(clock(), gate_ok=False, gate_reason="нет v1 link", slot=1)
        self.assertEqual(snaps[-1], None)
        clock.advance(eqp.EQ_MIN_INTERVAL_S + 0.01)
        fetcher.tick(clock(), gate_ok=True, slot=1)
        self.assertEqual(len(sent), 2)


class TestEqDemoFixtures(unittest.TestCase):
    def setUp(self) -> None:
        self.b = Bench()

    def tearDown(self) -> None:
        self.b.stop()

    def _ready(self) -> None:
        self.b.bring_up()
        from test_block_control import GET_BLOCK_DESC

        hit = self.b._find_unserved({GET_BLOCK_DESC})
        if hit:
            i, frame = hit
            self.b._served_set().add(i)
            self.b.answer_with_module(frame)

    def _answer_eq(self):
        hit = self.b._find_unserved({GET_EQ})
        self.assertIsNotNone(hit)
        i, frame = hit
        self.b._served_set().add(i)
        self.b.answer_with_module(frame)
        self.b.quiet(0.05)

    def test_two_fixtures_follow_eq_config(self) -> None:
        self._ready()
        self.b.wait(lambda: self.b._find_unserved({GET_EQ}), "GET_EQ_CURVE")
        self._answer_eq()
        self.b.wait(lambda: self.b.rec.eq_curves and self.b.rec.eq_curves[-1], "flat")
        flat = self.b.rec.eq_curves[-1]
        idx = _index(self.b.module, "tone.ls_gain")
        self.b.module.set_value(idx, 6.0)
        before = len(self.b.frames())
        self.b.t._eq_curve.mark_dirty()
        self.b.clock.advance(0.25)
        self.b.quiet(0.05)
        self.b.wait(
            lambda: any(
                f.type == GET_EQ and not (f.flags & codec.FLAG_IS_ACK)
                for f in self.b.frames()[before:]
            ),
            "refetch",
        )
        self._answer_eq()
        self.b.wait(
            lambda: self.b.rec.eq_curves and self.b.rec.eq_curves[-1] is not flat,
            "shaped",
        )
        shaped = self.b.rec.eq_curves[-1]
        self.assertNotEqual(
            [p["cdeg"] for p in flat["points"]],
            [p["cdeg"] for p in shaped["points"]],
        )


def _intent(on: int, **extra) -> dict:
    item = {
        "on": on,
        "layout_fp": 1,
        "epoch": 0,
        "session_id": 11,
        "boot_id": 1,
    }
    item.update(extra)
    return item


class TestBypassLifecycle(unittest.TestCase):
    def _writer(self):
        sent = []
        events = []

        def send(intent):
            sent.append(int(intent["on"]))
            return 1

        writer = bp.BypassCoalescer(send, lambda: None, events.append)
        return writer, sent, events

    def test_same_value_ack_does_not_confirm(self) -> None:
        writer, _sent, events = self._writer()
        writer.offer(_intent(1, known=1))
        writer.tick(1.0, allow=True, context=_ctx())
        writer.note_ack(1, int(proto_v1.AckResult.OK), 1.0)
        self.assertFalse(any(ev.get("kind") == "confirmed" for ev in events))
        self.assertFalse(any(
            ev.get("kind") == "confirmed" and ev.get("transitioning") == 0
            for ev in events
        ))

    def test_transitioning_state_does_not_retry(self) -> None:
        writer, sent, events = self._writer()
        writer.offer(_intent(1, known=0))
        writer.tick(1.0, allow=True, context=_ctx())
        writer.note_ack(1, int(proto_v1.AckResult.OK), 1.0)
        writer.note_bypass_state(1, 1, 1.1, state_revision=2, local=True)
        self.assertTrue(any(ev.get("kind") == "transitioning" for ev in events))
        self.assertFalse(any(ev.get("kind") == "confirmed" for ev in events))
        writer.tick(30.0, allow=True, context=_ctx())
        self.assertEqual(sent, [1])

    def test_timestamp_zero_times_out(self) -> None:
        rets = []
        writer = bp.BypassCoalescer(
            lambda _i: 1, lambda: rets.append(1) or None, lambda _e: None,
        )
        writer.offer(_intent(1))
        writer.tick(0.0, allow=True, context=_ctx())
        writer.tick(bp.ACK_TIMEOUT_S + 0.02, allow=True, context=_ctx())
        self.assertTrue(rets)

    def test_on_is_strict_zero_or_one(self) -> None:
        writer, _sent, events = self._writer()
        writer.offer(_intent(1, known=0))
        writer.tick(1.0, allow=True, context=_ctx())
        writer.note_ack(1, int(proto_v1.AckResult.OK), 1.0)
        self.assertFalse(writer.note_bypass_state(2, 0, 1.2, local=True))
        self.assertFalse(any(ev.get("kind") == "confirmed" for ev in events))

    def test_external_state_is_not_local_confirm(self) -> None:
        writer, _sent, events = self._writer()
        writer.offer(_intent(1, known=0))
        writer.tick(1.0, allow=True, context=_ctx())
        writer.note_ack(1, int(proto_v1.AckResult.OK), 1.0)
        self.assertFalse(writer.note_bypass_state(1, 0, 1.2, local=False))
        self.assertFalse(any(ev.get("kind") == "confirmed" for ev in events))


class TestBypassBridgeAndModule(unittest.TestCase):
    def test_set_bypass_does_not_coerce(self) -> None:
        from bridge import PultBridge

        br, _clock = _bridge()
        queued = []

        class _T:
            def queue_set_bypass(self, intent):
                queued.append(dict(intent))

        br._transport = _T()
        br._model = SimpleNamespace(layout_fp=1, epoch=1, params=(), value=lambda _i: None)
        br._state["bypass"] = {"available": True, "on": 0, "state_revision": 1}
        bad = br.set_bypass(2)
        self.assertFalse(bad.get("ok"))
        self.assertEqual(bad.get("reason"), "bad_arg")
        self.assertFalse(br.set_bypass(True).get("ok"))
        self.assertEqual(queued, [])
        good = br.set_bypass(1)
        self.assertTrue(good.get("ok"))
        self.assertEqual(queued[0]["on"], 1)

    def _feed(self, module, payload: bytes, seq: int = 3):
        module._host_up = True
        raw = codec.encode_frame(
            BYPASS, payload, codec.FLAG_WANT_ACK, seq,
        )
        module.feed_from_host(raw)
        dec = codec.SlipDecoder()
        frames = []
        for byte in drain(module):
            frame = dec.feed(byte)
            if frame is not None:
                frames.append(frame)
        return frames

    def test_module_observer_revision_same_value_and_reboot(self) -> None:
        from demo_module import FakeModule

        module = FakeModule(v1_handshake=True)
        module._host_up = True
        module._granted_role = proto_v1.ROLE_OBSERVER
        frames = self._feed(module, bytes([1]))
        self.assertTrue(any(
            (f.flags & codec.FLAG_IS_ACK) and f.payload[1] == int(proto_v1.AckResult.UNAUTHORIZED)
            for f in frames
        ))
        self.assertEqual(module._bypass_on, 0)

        module._granted_role = proto_v1.ROLE_CONTROLLER
        module._revision = 4
        frames = self._feed(module, proto_v1.encode_bypass(1, 99), seq=4)
        self.assertTrue(any(
            (f.flags & codec.FLAG_IS_ACK) and f.payload[1] == int(proto_v1.AckResult.CONFLICT)
            for f in frames
        ))
        self.assertEqual(module._bypass_on, 0)

        module._bypass_on = 1
        module._bypass_transitioning = 0
        rev = module._revision
        frames = self._feed(module, bytes([1]), seq=5)
        states = [f for f in frames if f.type == proto_v1.MSG_BYPASS_STATE]
        self.assertEqual(len(states), 1)
        self.assertEqual(states[0].payload[0], 1)
        self.assertEqual(states[0].payload[1], 0)
        self.assertEqual(module._revision, rev)

        module._bypass_on = 1
        module.reboot()
        self.assertEqual(module._bypass_on, 0)
        self.assertEqual(module._bypass_transitioning, 0)


class TestSharedInflight(unittest.TestCase):
    def setUp(self) -> None:
        self.b = Bench()

    def tearDown(self) -> None:
        self.b.stop()

    def _ready(self) -> None:
        self.b.bring_up()

    def _writes(self, since: int = 0):
        return [
            f for f in self.b.frames()[since:]
            if f.type == BYPASS and f.payload and not (f.flags & codec.FLAG_IS_ACK)
        ]

    def _service_reads(self) -> bool:
        for types in ({proto_v1.MSG_GET_LOAD}, {GET_EQ}):
            hit = self.b._find_unserved(types)
            if not hit:
                continue
            i, frame = hit
            self.b._served_set().add(i)
            self.b.answer_with_module(frame)
            return True
        for i, frame in enumerate(self.b.frames()):
            if i in self.b._served_set():
                continue
            if (
                frame.type == BYPASS
                and not frame.payload
                and not (frame.flags & codec.FLAG_IS_ACK)
            ):
                self.b._served_set().add(i)
                self.b.answer_with_module(frame)
                return True
        return False

    def test_bypass_holds_max_inflight_without_disabling_competitors(self) -> None:
        self._ready()
        original = self.b.t._max_inflight
        self.b.t._max_inflight = lambda: 1
        try:
            self.assertIs(self.b.t._tick_eq_curve.__func__, tr.PultTransport._tick_eq_curve)
            self.assertIs(self.b.t._tick_load_poll.__func__, tr.PultTransport._tick_load_poll)
            for _ in range(8):
                if not self._service_reads():
                    break
                self.b.quiet(0.02)
            live = self.b.t._live_model()
            link = self.b.t._link
            before = len(self.b.frames())
            self.b.t.queue_set_bypass({
                "on": 1,
                "layout_fp": int(live.layout_fp),
                "epoch": int(live.epoch),
                "session_id": int(link.session_id),
                "boot_id": int(link.device.boot_id),
                "state_revision": 1,
                "known": 0,
            })

            def _bypass_sent() -> bool:
                self._service_reads()
                return bool(self._writes(before))

            self.b.wait(_bypass_sent, "SET_BYPASS")
            first = self._writes(before)[0]
            mid = len(self.b.frames())
            self.b.t.queue_set_param(_index(self.b.module, "tone.ls_gain"), 4.0, live.layout_fp)
            self.b.quiet(0.15)
            self.assertEqual(
                [f for f in self.b.frames()[mid:] if f.type == SET_PARAM],
                [],
            )
            self.b.clock.advance(bp.ACK_TIMEOUT_S + 0.05)
            self.b.quiet(0.1)
            again = self._writes(before)
            self.assertGreaterEqual(len(again), 2)
            self.assertEqual(again[0].seq, again[1].seq)
            self.assertEqual(first.seq, again[1].seq)
            self.assertEqual(
                [f for f in self.b.frames()[mid:] if f.type == SET_PARAM],
                [],
            )
        finally:
            self.b.t._max_inflight = original

    def test_bypass_ingress_is_bounded(self) -> None:
        self._ready()
        live = self.b.t._live_model()
        link = self.b.t._link
        base = {
            "layout_fp": int(live.layout_fp),
            "epoch": int(live.epoch),
            "session_id": int(link.session_id),
            "boot_id": int(link.device.boot_id),
        }
        for on in (1, 0, 1, 0, 1):
            item = dict(base)
            item["on"] = on
            self.b.t.queue_set_bypass(item)
        self.assertLessEqual(len(self.b.t._bypass_queue), 1)
        self.assertEqual(self.b.t._bypass_queue[-1]["on"], 1)

    def test_preset_and_recovery_defer_bypass(self) -> None:
        self._ready()
        live = self.b.t._live_model()
        intent = {"on": 1, "layout_fp": int(live.layout_fp)}
        self.b.t._preset_job = "apply"
        self.assertEqual(self.b.t._admit_bypass(intent), "defer")
        self.b.t._preset_job = None
        self.b.t._write_recovery = True
        self.b.t._write_recovery_need_state = True
        self.assertEqual(self.b.t._admit_bypass(intent), "defer")

    def test_readback_failure_invalidates_until_bypass_state(self) -> None:
        self._ready()
        self.assertTrue(self.b.t._bypass_state_valid)
        live = self.b.t._live_model()
        link = self.b.t._link
        before = len(self.b.frames())
        self.b.t.queue_set_bypass({
            "on": 1,
            "layout_fp": int(live.layout_fp),
            "epoch": int(live.epoch),
            "session_id": int(link.session_id),
            "boot_id": int(link.device.boot_id),
            "known": 0,
            "state_revision": 1,
        })
        self.b.wait(lambda: self._writes(before), "SET_BYPASS")
        for _ in range(3):
            self.b.clock.advance(bp.ACK_TIMEOUT_S + 0.02)
            self.b.quiet(0.05)
        self.b.wait(lambda: self.b.t._bypass_read_wanted, "readback wanted")
        for _ in range(3):
            self.b.clock.advance(bp.ACK_TIMEOUT_S + 0.02)
            self.b.quiet(0.05)
        self.assertFalse(self.b.t._bypass_read_wanted)
        self.assertFalse(self.b.t._bypass_state_valid)
        self.assertTrue(self.b.t._write_recovery)
        self.assertTrue(self.b.t._write_recovery_need_bypass)
        _serve_state_only(self.b)
        self.assertFalse(self.b.t._write_recovery_failed)
        self.assertFalse(self.b.t._write_recovery_need_state)
        while self.b.t._write_recovery_need_blocks and not self.b.t._write_recovery_failed:
            hit = self.b._find_unserved({GET_BLOCK_DESC})
            if not hit:
                self.b.clock.advance(0.15)
                self.b.quiet(0.05)
                continue
            i, frame = hit
            self.b._served_set().add(i)
            self.b.answer_with_module(frame)
            self.b.quiet(0.02)
        self.assertFalse(self.b.t._write_recovery_failed)
        self.assertFalse(self.b.t._bypass_state_valid)
        self.assertTrue(self.b.t._write_recovery)
        before = len(self.b.frames())
        self.b.t.queue_set_bypass({
            "on": 1,
            "layout_fp": int(live.layout_fp),
            "epoch": int(live.epoch),
            "session_id": int(link.session_id),
            "boot_id": int(link.device.boot_id),
        })
        self.b.quiet(0.25)
        self.assertEqual(self._writes(before), [])

        def _serve_recovery_bypass_read() -> bool:
            self._service_reads()
            return self.b.t._bypass_state_valid

        self.b.wait(_serve_recovery_bypass_read, "recovery BYPASS read")
        self.assertTrue(self.b.t._bypass_state_valid)
        self.assertFalse(self.b.t._write_recovery_need_bypass)
        self.assertFalse(self.b.t._write_recovery)
        live = self.b.t._live_model()
        link = self.b.t._link
        before = len(self.b.frames())
        self.b.t.queue_set_bypass({
            "on": 1,
            "layout_fp": int(live.layout_fp),
            "epoch": int(live.epoch),
            "session_id": int(link.session_id),
            "boot_id": int(link.device.boot_id),
            "known": 0,
            "state_revision": int(self.b.t._bypass_rev or 2),
        })

        def _bypass_after_recovery() -> bool:
            self._service_reads()
            return bool(self._writes(before))

        self.b.wait(_bypass_after_recovery, "write after fresh BYPASS_STATE")

    def test_bypass_recovery_fails_without_bypass_state(self) -> None:
        self._ready()
        live = self.b.t._live_model()
        link = self.b.t._link
        before = len(self.b.frames())
        self.b.t.queue_set_bypass({
            "on": 1,
            "layout_fp": int(live.layout_fp),
            "epoch": int(live.epoch),
            "session_id": int(link.session_id),
            "boot_id": int(link.device.boot_id),
            "known": 0,
            "state_revision": 1,
        })
        self.b.wait(lambda: self._writes(before), "SET_BYPASS")
        for _ in range(3):
            self.b.clock.advance(bp.ACK_TIMEOUT_S + 0.02)
            self.b.quiet(0.05)
        self.b.wait(lambda: self.b.t._bypass_read_wanted, "readback wanted")
        for _ in range(3):
            self.b.clock.advance(bp.ACK_TIMEOUT_S + 0.02)
            self.b.quiet(0.05)
        self.assertTrue(self.b.t._write_recovery_need_bypass)
        _serve_state_only(self.b)
        while self.b.t._write_recovery_need_blocks and not self.b.t._write_recovery_failed:
            hit = self.b._find_unserved({GET_BLOCK_DESC})
            if not hit:
                self.b.clock.advance(0.15)
                self.b.quiet(0.05)
                continue
            i, frame = hit
            self.b._served_set().add(i)
            self.b.answer_with_module(frame)
            self.b.quiet(0.02)
        self.assertTrue(self.b.t._bypass_read_wanted)
        for _ in range(4):
            self.b.clock.advance(bp.ACK_TIMEOUT_S + 0.05)
            self.b.quiet(0.05)
        self.assertTrue(self.b.t._write_recovery_failed)
        self.assertEqual(self.b.t._write_recovery_error, "bypass_unavailable")
        self.assertFalse(self.b.t._bypass_state_valid)
        self.assertFalse(self.b.t._bypass_read_wanted)


class TestBypassUiDom(unittest.TestCase):
    def test_real_dom_bypass_clicks(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required for the DOM regression")
        script = pathlib.Path(__file__).with_name("pult_bypass_ui_dom.js")
        proc = subprocess.run(
            [node, str(script)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            (proc.stdout or "") + (proc.stderr or ""),
        )
        self.assertIn("OK bypass ui dom", proc.stdout)


if __name__ == "__main__":
    unittest.main()
