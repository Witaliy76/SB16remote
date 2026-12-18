"""PULT-3: SET_PARAM coalescing, access, ACK/PARAM, external sync, STATE_RESYNC."""

from __future__ import annotations

import pathlib
import struct
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import codec  # noqa: E402
import param_write  # noqa: E402
import proto_v1  # noqa: E402
from test_handshake_ordering import Bench, make_module  # noqa: E402
from test_transport import FakeClock  # noqa: E402

SET_PARAM = proto_v1.MSG_SET_PARAM


def _index(module, param_id: str) -> int:
    for i, param in enumerate(module._params):
        if param.param_id == param_id:
            return i
    raise AssertionError(param_id)


class TestAccess(unittest.TestCase):
    def test_observer_service_and_read_only_are_refused(self) -> None:
        self.assertEqual(
            param_write.rejection("tone.ls_gain", 0, role=proto_v1.ROLE_OBSERVER, can_write=False),
            "unauthorized",
        )
        self.assertEqual(
            param_write.rejection("agc2._station", 0, role=proto_v1.ROLE_CONTROLLER, can_write=True),
            "service",
        )
        self.assertEqual(
            param_write.rejection(
                "tone.ls_gain",
                proto_v1.PARAM_FLAG_READ_ONLY,
                role=proto_v1.ROLE_CONTROLLER,
                can_write=True,
            ),
            "read_only",
        )
        self.assertIsNone(
            param_write.rejection(
                "limiter.ceiling_db", 0, role=proto_v1.ROLE_CONTROLLER, can_write=True,
            )
        )

    def test_clamp_stays_inside_the_declared_range(self) -> None:
        self.assertEqual(param_write.clamp_value(3.0, -15.0, 15.0), 3.0)
        self.assertEqual(param_write.clamp_value(40.0, -15.0, 15.0), 15.0)
        self.assertEqual(param_write.clamp_value(1.0, -6.0, 0.0), 0.0)


class _ScriptedWire:
    """A SET_PARAM pipe that can repeat the last frame instead of minting a new one."""

    def __init__(self) -> None:
        self.sent = []
        self.retries = []
        self.status = []
        self.seq = 0

    def send(self, intent: dict):
        self.seq = (self.seq + 1) & 0xFF
        self.sent.append((self.seq, int(intent["index"]), float(intent["value"])))
        return self.seq

    def retransmit(self):
        self.retries.append(self.sent[-1])
        return None

    def status_of(self, event: dict) -> None:
        self.status.append(dict(event))


def _intent(value: float, index: int = 3, **extra) -> dict:
    base = {
        "param_id": "tone.ls_gain" if index == 3 else f"tone.p{index}",
        "index": index,
        "value": float(value),
        "layout_fp": 0x11,
        "epoch": 1,
        "session_id": 7,
        "boot_id": 9,
        "known": 0.0,
    }
    base.update(extra)
    return base


_CTX = {"layout_fp": 0x11, "epoch": 1, "session_id": 7, "boot_id": 9}


class TestCoalesce(unittest.TestCase):
    def _writer(self):
        wire = _ScriptedWire()
        writer = param_write.ParamCoalescer(
            wire.send, wire.retransmit, wire.status_of, lambda _intent: None,
        )
        return wire, writer

    def test_last_value_wins_and_reset_does_not_replay(self) -> None:
        clock = FakeClock(0.0)
        wire, writer = self._writer()
        writer.offer(_intent(-1.0))
        writer.offer(_intent(-2.5))
        writer.tick(clock(), allow=True, context=_CTX)
        self.assertEqual(wire.sent, [(1, 3, -2.5)])
        writer.offer(_intent(-4.0))
        writer.tick(clock(), allow=True, context=_CTX)
        self.assertEqual(len(wire.sent), 1, "one SET_PARAM is outstanding")
        clock.advance(param_write.ACK_TIMEOUT_S)
        writer.tick(clock(), allow=True, context=_CTX)
        self.assertEqual(wire.retries, [(1, 3, -2.5)])
        self.assertEqual(len(wire.sent), 1, "a timeout repeats the same frame")
        writer.note_ack(1, proto_v1.AckResult.OK, clock())
        writer.note_param(3, -2.5, clock())
        clock.advance(param_write.MIN_INTERVAL_S)
        writer.tick(clock(), allow=True, context=_CTX)
        self.assertEqual(wire.sent[-1], (2, 3, -4.0))
        writer.offer(_intent(1.0, index=4))
        writer.reset()
        clock.advance(1.0)
        writer.tick(clock(), allow=True, context=_CTX)
        self.assertEqual(len(wire.sent), 2)

    def test_repeated_busy_is_terminal(self) -> None:
        clock = FakeClock(0.0)
        wire, writer = self._writer()
        writer.offer(_intent(-3.0))
        for _ in range(10):
            writer.tick(clock(), allow=True, context=_CTX)
            if not writer.has_inflight:
                break
            writer.note_ack(wire.sent[-1][0], proto_v1.AckResult.BUSY, clock())
            clock.advance(param_write.MIN_INTERVAL_S)
        self.assertLessEqual(len(wire.sent), 1 + param_write.MAX_BUSY)
        self.assertTrue(any(s.get("reason") == "busy" for s in wire.status))
        self.assertEqual(writer.pending, 0)
        clock.advance(1.0)
        writer.tick(clock(), allow=True, context=_CTX)
        self.assertLessEqual(len(wire.sent), 1 + param_write.MAX_BUSY)

    def test_timeout_retry_keeps_seq_and_a_new_target_is_not_a_retry(self) -> None:
        clock = FakeClock(0.0)
        wire, writer = self._writer()
        writer.offer(_intent(-1.0))
        writer.tick(clock(), allow=True, context=_CTX)
        writer.offer(_intent(-6.0))
        clock.advance(param_write.ACK_TIMEOUT_S)
        writer.tick(clock(), allow=True, context=_CTX)
        self.assertEqual(wire.retries, [(1, 3, -1.0)])
        self.assertEqual([item[2] for item in wire.sent], [-1.0])
        writer.note_ack(1, proto_v1.AckResult.OK, clock())
        writer.note_param(3, -1.0, clock())
        clock.advance(param_write.MIN_INTERVAL_S)
        writer.tick(clock(), allow=True, context=_CTX)
        self.assertEqual(wire.sent[-1], (2, 3, -6.0))

    def test_fail_readback_clears_the_queue(self) -> None:
        clock = FakeClock(0.0)
        wire, writer = self._writer()
        writer.offer(_intent(-1.0))
        writer.offer(_intent(-2.0, index=4))
        writer.fail_readback("unconfirmed")
        self.assertEqual(writer.pending, 0)
        self.assertTrue(any(s.get("reason") == "unconfirmed" for s in wire.status))
        clock.advance(1.0)
        writer.tick(clock(), allow=True, context=_CTX)
        self.assertEqual(wire.sent, [])


class TestSetParamHost(unittest.TestCase):
    def setUp(self) -> None:
        self.b = Bench()

    def tearDown(self) -> None:
        self.b.stop()

    def _ready(self) -> None:
        self.b.bring_up()

    def test_ack_then_param_updates_the_module_and_the_host(self) -> None:
        self._ready()
        idx = _index(self.b.module, "tone.ls_gain")
        layout = self.b.module.layout_fp
        before = len(self.b.frames())
        self.b.t.queue_set_param(idx, -3.5, layout)
        self.b.quiet()
        _i, frame = self.b.take({SET_PARAM}, "SET_PARAM", since=before)
        self.assertEqual(frame.payload[0], 0)
        self.assertTrue(frame.flags & codec.FLAG_WANT_ACK)
        self.b.answer_with_module(frame)
        self.b.quiet()
        self.assertAlmostEqual(self.b.module._values[idx], -3.5)
        self.assertTrue(self.b.rec.params)
        last = self.b.rec.params[-1]
        self.assertEqual(last["index"], idx)
        self.assertAlmostEqual(last["value"], -3.5)
        self.assertNotEqual(last["origin_session_id"], 0)
        self.assertTrue(any(a.get("ok") for a in self.b.rec.param_acks))

    def test_two_gestures_inside_20ms_send_once(self) -> None:
        self._ready()
        idx = _index(self.b.module, "tone.hs_gain")
        layout = self.b.module.layout_fp
        before = len(self.b.frames())
        with self.b.t._lock:
            self.b.t._param_queue.append((idx, 1.0, layout))
            self.b.t._param_queue.append((idx, 2.0, layout))
        self.b.quiet()
        sent = [f for f in self.b.frames()[before:] if f.type == SET_PARAM]
        self.assertEqual(len(sent), 1)
        value = struct.unpack_from("<f", sent[0].payload, 7)[0]
        self.assertAlmostEqual(value, 2.0)

    def test_observer_sends_nothing(self) -> None:
        self._ready()
        idx = _index(self.b.module, "tone.ls_gain")
        before = len(self.b.frames())
        self.b.t._can_write = False
        self.b.t._granted_role = proto_v1.ROLE_OBSERVER
        self.b.t.queue_set_param(idx, -3.0, self.b.module.layout_fp)
        self.b.quiet()
        sent = [f for f in self.b.frames()[before:] if f.type == SET_PARAM]
        self.assertEqual(sent, [])

    def test_read_only_and_stale_layout_are_rejected_by_the_module(self) -> None:
        module = make_module(FakeClock(), v1=True)
        module.on_host_connected()
        from test_handshake_ordering import drain
        drain(module)
        idx = _index(module, "limiter.ceiling_db")
        module._readonly_ids.add("limiter.ceiling_db")
        payload = proto_v1.encode_set_param_index(idx, module.layout_fp, -2.0)
        module.feed_from_host(codec.encode_frame(SET_PARAM, payload, codec.FLAG_WANT_ACK, 1))
        reply = bytes(module._tx)
        module._tx.clear()
        frames = []
        dec = codec.SlipDecoder()
        for byte in reply:
            got = dec.feed(byte)
            if got is not None:
                frames.append(got)
        self.assertEqual(frames[0].type, codec.MSG_ACK)
        self.assertEqual(frames[0].payload[1], codec.ACK_BAD_ARG)

        module._granted_role = proto_v1.ROLE_OBSERVER
        module._readonly_ids.clear()
        module.feed_from_host(codec.encode_frame(
            SET_PARAM,
            proto_v1.encode_set_param_index(idx, module.layout_fp, -2.0),
            codec.FLAG_WANT_ACK,
            2,
        ))
        reply = bytes(module._tx)
        module._tx.clear()
        frames = []
        dec = codec.SlipDecoder()
        for byte in reply:
            got = dec.feed(byte)
            if got is not None:
                frames.append(got)
        self.assertEqual(frames[0].payload[1], int(proto_v1.AckResult.UNAUTHORIZED))

        module._granted_role = proto_v1.ROLE_CONTROLLER
        module.feed_from_host(codec.encode_frame(
            SET_PARAM,
            proto_v1.encode_set_param_index(idx, 0xDEADBEEF, -2.0),
            codec.FLAG_WANT_ACK,
            3,
        ))
        reply = bytes(module._tx)
        frames = []
        dec = codec.SlipDecoder()
        for byte in reply:
            got = dec.feed(byte)
            if got is not None:
                frames.append(got)
        self.assertEqual(frames[0].payload[1], int(proto_v1.AckResult.STALE_LAYOUT))

    def test_external_param_reaches_the_host(self) -> None:
        self._ready()
        idx = _index(self.b.module, "tone.ls_gain")
        self.b.module.emit_external_param(idx, 4.5)
        from test_handshake_ordering import drain
        data = drain(self.b.module)
        self.b.ser.push(data)
        self.b.wait(lambda: any(p["origin_session_id"] == 0 for p in self.b.rec.params), "external PARAM")
        hit = [p for p in self.b.rec.params if p["origin_session_id"] == 0][-1]
        self.assertEqual(hit["index"], idx)
        self.assertAlmostEqual(hit["value"], 4.5)

    def test_state_resync_rereads_and_drops_a_queued_write(self) -> None:
        self._ready()
        idx = _index(self.b.module, "tone.ls_gain")
        link = self.b.t._link
        model = self.b.t._model.model
        self.b.t._params.offer({
            "param_id": "tone.ls_gain",
            "index": idx,
            "value": -8.0,
            "layout_fp": self.b.module.layout_fp,
            "epoch": int(model.epoch),
            "session_id": int(link.session_id),
            "boot_id": int(link.device.boot_id),
            "known": 0.0,
        })
        before = len(self.b.frames())
        self.b.module.emit_state_resync(proto_v1.RESYNC_REASON_OVERFLOW)
        from test_handshake_ordering import drain
        self.b.ser.push(drain(self.b.module))
        self.b.quiet()
        self.assertEqual(self.b.t._params.pending, 0)
        types = {f.type for f in self.b.frames()[before:]}
        self.assertIn(codec.MSG_DSP_GET_CAPS, types)


def _value_of(frame: codec.Frame) -> float:
    return struct.unpack_from("<f", frame.payload, 7)[0]


class TestWriteLifecycle(unittest.TestCase):
    """The confirmed coalescer defects, on the real transport thread."""

    def setUp(self) -> None:
        self.b = Bench()

    def tearDown(self) -> None:
        self.b.stop()

    def _ready(self) -> None:
        self.b.bring_up()

    def _sets(self, since: int = 0):
        return [f for f in self.b.frames()[since:] if f.type == SET_PARAM]

    def _ack(self, seq: int, result: int) -> None:
        self.b.push_frame(
            codec.MSG_ACK, bytes([seq & 0xFF, int(result) & 0xFF]), flags=codec.FLAG_IS_ACK,
        )

    def _param(self, index: int, value: float, layout: int, revision: int = 4) -> None:
        self.b.push_frame(
            proto_v1.MSG_PARAM,
            proto_v1.encode_param(index, value, layout, revision, 11),
        )

    def test_repeated_busy_terminates(self) -> None:
        self._ready()
        idx = _index(self.b.module, "tone.ls_gain")
        before = len(self.b.frames())
        self.b.t.queue_set_param(idx, -3.0, self.b.module.layout_fp)
        self.b.wait(lambda: self._sets(before), "first SET_PARAM")
        for _ in range(8):
            frames = self._sets(before)
            acked = sum(1 for a in self.b.rec.param_acks if a.get("reason") == "busy")
            if acked:
                break
            if not frames:
                self.b.quiet(0.05)
                continue
            self._ack(frames[-1].seq, proto_v1.AckResult.BUSY)
            self.b.clock.advance(param_write.MIN_INTERVAL_S + 0.01)
            self.b.quiet(0.05)
        self.b.clock.advance(0.3)
        self.b.quiet(0.08)
        frames = self._sets(before)
        self.assertGreaterEqual(len(frames), 1)
        self.assertLessEqual(len(frames), 1 + param_write.MAX_BUSY)
        self.assertTrue(any(
            a.get("reason") == "busy" and not a.get("ok") for a in self.b.rec.param_acks
        ))
        self.assertEqual(self.b.t._params.pending, 0)
        stuck = len(frames)
        self.b.clock.advance(0.3)
        self.b.quiet(0.08)
        self.assertEqual(len(self._sets(before)), stuck)

    def test_timeout_retransmit_preserves_seq_and_payload(self) -> None:
        self._ready()
        idx = _index(self.b.module, "tone.hs_gain")
        before = len(self.b.frames())
        self.b.t.queue_set_param(idx, 1.25, self.b.module.layout_fp)
        self.b.wait(lambda: self._sets(before), "SET_PARAM")
        first = self._sets(before)[0]
        self.b.clock.advance(param_write.ACK_TIMEOUT_S)
        self.b.wait(lambda: len(self._sets(before)) >= 2, "first identical retry")
        second = self._sets(before)[1]
        self.assertEqual(second.seq, first.seq)
        self.assertEqual(second.payload, first.payload)
        self.b.clock.advance(param_write.ACK_TIMEOUT_S)
        self.b.wait(lambda: len(self._sets(before)) >= 3, "second identical retry")
        third = self._sets(before)[2]
        self.assertEqual(third.seq, first.seq)
        self.assertEqual(third.payload, first.payload)
        self.b.clock.advance(param_write.ACK_TIMEOUT_S)
        self.b.quiet(0.1)
        self.assertEqual(len(self._sets(before)), 3)
        reread = [f for f in self.b.frames()[before:] if f.type == codec.MSG_DSP_GET_STATE]
        self.assertTrue(reread, "an unanswered write is resolved by STATE, not by a new seq")

    def test_superseded_target_is_a_new_command(self) -> None:
        self._ready()
        idx = _index(self.b.module, "tone.hs_gain")
        layout = self.b.module.layout_fp
        before = len(self.b.frames())
        self.b.t.queue_set_param(idx, 1.0, layout)
        self.b.wait(lambda: self._sets(before), "SET_PARAM")
        first = self._sets(before)[0]
        self.b.t.queue_set_param(idx, 4.0, layout)
        self.b.clock.advance(param_write.ACK_TIMEOUT_S)
        self.b.wait(lambda: len(self._sets(before)) >= 2, "retry")
        retry = self._sets(before)[1]
        self.assertEqual(retry.seq, first.seq)
        self.assertEqual(retry.payload, first.payload)
        self.assertAlmostEqual(_value_of(retry), 1.0)
        self._ack(retry.seq, proto_v1.AckResult.OK)
        self._param(idx, 1.0, layout)
        self.b.quiet(0.05)
        self.b.clock.advance(param_write.MIN_INTERVAL_S + 0.02)
        self.b.wait(lambda: len(self._sets(before)) >= 3, "the new target")
        fresh = self._sets(before)[2]
        self.assertNotEqual(fresh.seq, first.seq)
        self.assertAlmostEqual(_value_of(fresh), 4.0)

    def test_global_rate_keeps_the_final_slider_value(self) -> None:
        self._ready()
        gain = _index(self.b.module, "tone.ls_gain")
        shelf = _index(self.b.module, "tone.hs_gain")
        layout = self.b.module.layout_fp
        before = len(self.b.frames())
        for step in (0.5, 1.5, 2.5, 3.5):
            self.b.t.queue_set_param(gain, step, layout)
        self.b.t.queue_set_param(shelf, -2.0, layout)
        self.b.wait(lambda: self._sets(before), "first of the burst")
        self.assertEqual(len(self._sets(before)), 1)
        self.assertAlmostEqual(_value_of(self._sets(before)[0]), 3.5)
        self._ack(self._sets(before)[0].seq, proto_v1.AckResult.OK)
        self._param(gain, 3.5, layout, revision=5)
        self.b.clock.advance(param_write.MIN_INTERVAL_S / 2)
        self.b.quiet(0.05)
        self.assertEqual(len(self._sets(before)), 1, "20 Hz is a global cap")
        self.b.clock.advance(param_write.MIN_INTERVAL_S)
        self.b.wait(lambda: len(self._sets(before)) >= 2, "second parameter")
        self.assertAlmostEqual(_value_of(self._sets(before)[1]), -2.0)

    def test_same_value_confirms_without_param_and_a_missing_param_is_read_back(self) -> None:
        self._ready()
        idx = _index(self.b.module, "tone.ls_gain")
        layout = self.b.module.layout_fp
        current = float(self.b.module._values[idx])
        before = len(self.b.frames())
        self.b.t.queue_set_param(idx, current, layout)
        self.b.wait(lambda: self._sets(before), "same-value SET_PARAM")
        same = self._sets(before)[0]
        self._ack(same.seq, proto_v1.AckResult.OK)
        self.b.wait(
            lambda: any(a.get("status") == "unchanged" for a in self.b.rec.param_acks),
            "same-value confirmation",
        )
        self.assertFalse([
            f for f in self.b.frames()[before:] if f.type == codec.MSG_DSP_GET_STATE
        ])
        self.b.t.queue_set_param(idx, current + 1.0 if current < 10 else current - 1.0, layout)
        self.b.clock.advance(param_write.MIN_INTERVAL_S + 0.02)
        self.b.wait(lambda: len(self._sets(before)) >= 2, "a real change")
        changed = self._sets(before)[-1]
        self._ack(changed.seq, proto_v1.AckResult.OK)
        self.b.quiet(0.05)
        self.b.clock.advance(param_write.PARAM_CONFIRM_S + 0.02)
        self.b.wait(
            lambda: any(f.type == codec.MSG_DSP_GET_STATE for f in self.b.frames()[before:]),
            "readback after a missing PARAM",
        )
        target = current + 1.0 if current < 10 else current - 1.0
        self.b.push_frame(
            codec.MSG_DSP_STATE,
            proto_v1.encode_state(
                first_index=idx, params_left=0, layout_fp=layout,
                state_revision=8, values=[target],
            ),
        )
        self.b.wait(
            lambda: any(a.get("status") == "readback" for a in self.b.rec.param_acks),
            "readback confirmation",
        )

    def test_rejected_command_reaches_the_bridge_status(self) -> None:
        self._ready()
        idx = _index(self.b.module, "tone.ls_gain")
        before = len(self.b.frames())
        self.b.t.queue_set_param(idx, -2.0, self.b.module.layout_fp)
        self.b.wait(lambda: self._sets(before), "SET_PARAM")
        self._ack(self._sets(before)[0].seq, proto_v1.AckResult.BAD_ARG)
        self.b.wait(
            lambda: any(a.get("reason") == "bad_arg" for a in self.b.rec.param_acks),
            "BAD_ARG",
        )
        ack = [a for a in self.b.rec.param_acks if a.get("reason") == "bad_arg"][-1]
        from bridge import PultBridge
        from pult_test_support import temp_settings_path
        bridge = PultBridge(
            clock=self.b.clock, settings_path=temp_settings_path("param-reject"),
        )
        bridge._model = self.b.t._model.model
        bridge._on_param_ack(ack)
        live = bridge.get_state()["param_live"]["by_id"]["tone.ls_gain"]
        self.assertEqual(live["error"], "bad_arg")
        self.assertEqual(live["error_text"], "отклонено")
        self.assertIsNone(live["pending"])
        self.b.clock.advance(1.0)
        self.b.quiet(0.05)
        self.assertEqual(len(self._sets(before)), 1)

    def test_unauthorized_readonly_and_stale_epoch_send_nothing(self) -> None:
        self._ready()
        idx = _index(self.b.module, "tone.ls_gain")
        layout = self.b.module.layout_fp
        before = len(self.b.frames())
        self.b.t._can_write = False
        self.b.t._granted_role = proto_v1.ROLE_OBSERVER
        self.b.t.queue_set_param(idx, -3.0, layout)
        self.b.quiet()
        self.assertEqual(self._sets(before), [])

        self.b.t._can_write = True
        self.b.t._granted_role = proto_v1.ROLE_CONTROLLER
        from dataclasses import replace
        model = self.b.t._model.model
        params = list(model.params)
        params[idx] = replace(params[idx], flags=params[idx].flags | proto_v1.PARAM_FLAG_READ_ONLY)
        self.b.t._model.model = replace(model, params=tuple(params))
        marked = len(self.b.frames())
        self.b.t.queue_set_param(idx, -3.0, layout)
        self.b.quiet()
        self.assertEqual(self._sets(marked), [])
        self.assertTrue(any(a.get("reason") == "read_only" for a in self.b.rec.param_acks))

        self.b.t._model.model = model
        marked = len(self.b.frames())
        self.b.t.queue_set_param({
            "param_id": "tone.ls_gain",
            "index": idx,
            "value": -3.0,
            "layout_fp": layout,
            "epoch": int(model.epoch) + 50,
            "session_id": int(self.b.t._link.session_id),
            "boot_id": int(self.b.t._link.device.boot_id),
            "known": 0.0,
        })
        self.b.quiet()
        self.assertEqual(self._sets(marked), [])
        self.assertTrue(any(a.get("reason") == "stale_epoch" for a in self.b.rec.param_acks))

    def test_booted_and_disconnect_do_not_replay(self) -> None:
        self._ready()
        idx = _index(self.b.module, "tone.ls_gain")
        layout = self.b.module.layout_fp
        before = len(self.b.frames())
        self.b.t.queue_set_param(idx, -3.0, layout)
        self.b.wait(lambda: self._sets(before), "SET_PARAM")
        self.b.t.queue_set_param(idx, -5.0, layout)
        from test_handshake_ordering import make_module
        boot_at = self.b.boot(make_module(self.b.clock, v1=True))
        self.b.clock.advance(1.0)
        self.b.quiet(0.1)
        self.assertEqual(self.b.t._params.pending, 0)
        self.assertEqual(self._sets(boot_at), [])

        self.b.serve_handshake()
        self.b.serve_until("model", {codec.MSG_DSP_GET_CAPS, codec.MSG_DSP_GET_DESC, codec.MSG_DSP_GET_STATE})
        self.b.quiet()
        self.assertEqual(self._sets(boot_at), [])

    def test_disconnect_drops_the_queued_write(self) -> None:
        self._ready()
        idx = _index(self.b.module, "tone.hs_gain")
        layout = self.b.module.layout_fp
        before = len(self.b.frames())
        self.b.t.queue_set_param(idx, 1.0, layout)
        self.b.wait(lambda: self._sets(before), "SET_PARAM")
        self.b.t.queue_set_param(idx, 2.0, layout)
        self.b.ser.write_fail = True
        self.b.clock.advance(param_write.ACK_TIMEOUT_S + 0.05)
        self.b.quiet(0.2)
        self.b.ser.write_fail = False
        self.assertEqual(self.b.t._params.pending, 0)
        since = len(self.b.frames())
        self.b.clock.advance(1.0)
        self.b.quiet(0.15)
        self.assertEqual(self._sets(since), [])

    def test_write_waits_for_inflight_budget(self) -> None:
        self._ready()
        self.b.t._stop_block_desc_read()
        idx = _index(self.b.module, "tone.ls_gain")
        before = len(self.b.frames())
        self.b.t._tick_load_poll = lambda _now: None
        self.b.t._tick_device_state_reads = lambda _now: None
        self.b.t._load_poller._outstanding = False
        self.b.t._device_read_seq = 1
        original = self.b.t._max_inflight
        self.b.t._max_inflight = lambda: 1
        try:
            self.b.t.queue_set_param(idx, -1.0, self.b.module.layout_fp)
            self.b.quiet()
            self.assertEqual(self._sets(before), [])
            self.b.t._device_read_seq = None
            self.b.wait(lambda: self._sets(before), "SET_PARAM once a slot is free")
        finally:
            self.b.t._max_inflight = original
            self.b.t._device_read_seq = None


class TestImmediateHostRejection(unittest.TestCase):
    """set_param refusals must surface in param_live like async rejections."""

    def test_offline_write_is_rejected_in_param_live(self) -> None:
        from bridge import PultBridge
        from pult_test_support import temp_settings_path

        b = Bench()
        try:
            b.bring_up()
            bridge = PultBridge(clock=b.clock, settings_path=temp_settings_path("imm"))
            bridge._model = b.t._model.model
            bridge._state["link"] = {
                "can_write": True,
                "role": proto_v1.ROLE_CONTROLLER,
                "session_id": int(b.t._link.session_id),
                "boot_id": int(b.t._link.device.boot_id),
            }
            hit = bridge.set_param("tone.ls_gain", -2.0)
            self.assertFalse(hit.get("ok"))
            self.assertEqual(hit.get("reason"), "offline")
            live = bridge.get_state().get("param_live") or {}
            entry = (live.get("by_id") or {}).get("tone.ls_gain") or {}
            self.assertEqual(entry.get("status"), "rejected")
            self.assertEqual(entry.get("error"), "offline")
        finally:
            b.stop()

    def _sets(self, bench: Bench, since: int = 0):
        return [f for f in bench.frames()[since:] if f.type == SET_PARAM]


if __name__ == "__main__":
    unittest.main()
