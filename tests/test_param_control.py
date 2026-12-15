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


class TestCoalesce(unittest.TestCase):
    def test_last_value_wins_and_reset_does_not_replay(self) -> None:
        clock = FakeClock(0.0)
        sent = []

        def send(index, value, layout):
            sent.append((index, value, layout))
            return len(sent)

        writer = param_write.ParamCoalescer(send, lambda *a: None)
        writer.offer(3, -1.0, 0x11)
        writer.offer(3, -2.5, 0x11)
        writer.tick(clock(), allow=True)
        self.assertEqual(sent, [(3, -2.5, 0x11)])
        writer.offer(3, -4.0, 0x11)
        writer.tick(clock(), allow=True)
        self.assertEqual(len(sent), 1, "same index waits 20 ms")
        clock.advance(param_write.COALESCE_S)
        writer.note_ack(1, proto_v1.AckResult.OK, clock())
        writer.tick(clock(), allow=True)
        self.assertEqual(sent[-1], (3, -4.0, 0x11))
        writer.offer(4, 1.0, 0x11)
        writer.reset()
        writer.tick(clock.advance(1.0) or 1.0, allow=True)
        self.assertEqual(len(sent), 2)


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
        self.b.t._params.offer(idx, -8.0, self.b.module.layout_fp)
        before = len(self.b.frames())
        self.b.module.emit_state_resync(proto_v1.RESYNC_REASON_OVERFLOW)
        from test_handshake_ordering import drain
        self.b.ser.push(drain(self.b.module))
        self.b.quiet()
        self.assertEqual(self.b.t._params.pending, 0)
        types = {f.type for f in self.b.frames()[before:]}
        self.assertIn(codec.MSG_DSP_GET_CAPS, types)


if __name__ == "__main__":
    unittest.main()
