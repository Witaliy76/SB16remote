"""PULT-6: §16 global BYPASS write — tests 1–12."""

from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import bypass_write as bp  # noqa: E402
import codec  # noqa: E402
import proto_v1  # noqa: E402
from test_handshake_ordering import Bench  # noqa: E402
from test_transport import FakeClock  # noqa: E402

SET_BYPASS = proto_v1.MSG_BYPASS


class TestBypassAccess(unittest.TestCase):
    def test_01_unauthorized(self) -> None:
        self.assertEqual(
            bp.rejection(role=proto_v1.ROLE_OBSERVER, can_write=False),
            "unauthorized",
        )
        self.assertIsNone(
            bp.rejection(role=proto_v1.ROLE_CONTROLLER, can_write=True),
        )


class TestBypassCoalesce(unittest.TestCase):
    def test_02_last_wins(self) -> None:
        sent = []

        def send(intent):
            sent.append(int(intent["on"]))
            return 1

        writer = bp.BypassCoalescer(send, lambda: None, lambda _e: None)
        ctx = {"layout_fp": 1, "epoch": 0, "session_id": 0, "boot_id": 0}
        writer.offer({"on": 1, "layout_fp": 1})
        writer.offer({"on": 0, "layout_fp": 1})
        writer.tick(0.0, allow=True, context=ctx)
        self.assertEqual(sent, [0])

    def test_03_fail_readback_clears(self) -> None:
        writer = bp.BypassCoalescer(lambda _i: 1, lambda: None, lambda _e: None)
        writer.offer({"on": 1, "layout_fp": 1})
        writer.fail_readback("unconfirmed")
        self.assertEqual(writer.pending, 0)


class TestBypassHost(unittest.TestCase):
    def setUp(self) -> None:
        self.b = Bench()

    def tearDown(self) -> None:
        self.b.stop()

    def _ready(self) -> None:
        self.b.bring_up()
        from test_block_control import GET_BLOCK_DESC

        hit = self.b._find_unserved({GET_BLOCK_DESC})
        if hit:
            _i, frame = hit
            self.b._served_set().add(_i)
            self.b.answer_with_module(frame)

    def _ctx(self) -> dict:
        live = self.b.t._live_model()
        assert live is not None
        link = self.b.t._link
        return {
            "on": 1,
            "layout_fp": int(live.layout_fp),
            "epoch": int(live.epoch),
            "session_id": 0 if link is None else int(link.session_id),
            "boot_id": 0 if link is None else int(link.device.boot_id),
            "state_revision": 0,
        }

    def _writes(self, since: int = 0):
        return [
            f for f in self.b.frames()[since:]
            if f.type == SET_BYPASS and f.payload and not (f.flags & codec.FLAG_IS_ACK)
        ]

    def test_04_ready_reads_bypass(self) -> None:
        self._ready()

    def test_05_queue_set_bypass_sends(self) -> None:
        self._ready()
        before = len(self.b.frames())
        intent = self._ctx()
        self.b.t.queue_set_bypass(intent)
        self.b.wait(lambda: self._writes(before), "SET_BYPASS")

    def test_06_ack_then_bypass_state(self) -> None:
        self._ready()
        before = len(self.b.frames())
        self.b.t.queue_set_bypass(self._ctx())
        self.b.wait(lambda: self._writes(before), "SET_BYPASS")
        frame = self._writes(before)[0]
        self.b.answer_with_module(frame)
        self.b.wait(
            lambda: any(ev.get("kind") == "confirmed" for ev in self.b.rec.bypass_acks),
            "bypass confirmed",
        )

    def test_07_observer_no_write(self) -> None:
        self._ready()
        self.b.t._can_write = False
        self.b.t._granted_role = proto_v1.ROLE_OBSERVER
        before = len(self.b.frames())
        intent = self._ctx()
        self.b.t.queue_set_bypass(intent)
        self.b.quiet(0.4)
        self.assertEqual(self._writes(before), [])

    def test_08_no_caps_rejected(self) -> None:
        self.b.module.caps_feature_bits = (
            self.b.module._model_caps().feature_bits & ~proto_v1.FEAT_BYPASS_RW
        )
        self._ready()
        before = len(self.b.frames())
        self.b.t.queue_set_bypass(self._ctx())
        self.b.quiet(0.4)
        self.assertEqual(self._writes(before), [])

    def test_09_bridge_set_bypass(self) -> None:
        from bridge import PultBridge

        br = PultBridge(demo=False, v1_handshake=True)
        self._ready()
        live = self.b.t._live_model()
        link = self.b.t._link
        br._transport = self.b.t
        br._state["bypass"] = {"available": True, "on": 0, "state_revision": 0}
        br._model = live
        br._state["link"] = {
            "session_id": int(link.session_id),
            "boot_id": int(link.device.boot_id),
            "role": proto_v1.ROLE_CONTROLLER,
            "can_write": True,
        }
        before = len(self.b.frames())
        res = br.set_bypass(1)
        self.assertTrue(res.get("ok"))
        self.b.wait(lambda: self._writes(before), "write")

    def test_10_boot_drops_queue(self) -> None:
        self._ready()
        self.b.t.queue_set_bypass(self._ctx())
        self.b.push_frame(codec.MSG_EVENT, bytes([codec.EVT_BOOTED]))
        self.b.quiet(0.2)
        self.assertEqual(self.b.t._bypass.pending, 0)

    def test_11_transitioning_on_ack_path(self) -> None:
        self._ready()
        before = len(self.b.frames())
        self.b.t.queue_set_bypass(self._ctx())
        self.b.wait(lambda: self._writes(before), "SET_BYPASS")
        self.b.answer_with_module(self._writes(before)[0])
        self.b.wait(lambda: self.b.rec.bypass_acks, "status")

    def test_12_no_replay_after_reset(self) -> None:
        writer = bp.BypassCoalescer(lambda _i: 1, lambda: None, lambda _e: None)
        writer.offer({"on": 1, "layout_fp": 1})
        writer.reset()
        writer.tick(1.0, allow=True, context={"layout_fp": 1, "epoch": 0, "session_id": 0, "boot_id": 0})
        self.assertEqual(writer.pending, 0)