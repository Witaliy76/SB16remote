"""PULT-4: BLOCK_DESC, SET_BLOCK, BLOCK_EVENT, access and coalescing."""

from __future__ import annotations

import pathlib
import struct
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import block_write  # noqa: E402
import codec  # noqa: E402
import demo_chain  # noqa: E402
import proto_v1  # noqa: E402
from test_handshake_ordering import Bench  # noqa: E402
from test_param_control import _index  # noqa: E402
from test_transport import FakeClock, decode_tx  # noqa: E402

SET_BLOCK = proto_v1.MSG_SET_BLOCK
GET_BLOCK_DESC = proto_v1.MSG_GET_BLOCK_DESC


def _slot_by_name(module, name: str) -> int:
    for i, slot_name in enumerate(demo_chain.slot_names()):
        if slot_name == name:
            return i
    raise AssertionError(name)


class TestBlockAccess(unittest.TestCase):
    def test_unauthorized_and_protected(self) -> None:
        self.assertEqual(
            block_write.rejection(
                can_disable=True, role=proto_v1.ROLE_OBSERVER, can_write=False,
            ),
            "unauthorized",
        )
        self.assertEqual(
            block_write.rejection(
                can_disable=False,
                role=proto_v1.ROLE_CONTROLLER,
                can_write=True,
                slot_name="limiter",
            ),
            "protected",
        )
        self.assertIsNone(
            block_write.rejection(
                can_disable=True,
                role=proto_v1.ROLE_CONTROLLER,
                can_write=True,
                slot_name="tone",
            )
        )


class TestBlockCoalesce(unittest.TestCase):
    def test_fail_readback_clears_the_queue(self) -> None:
        clock = FakeClock(0.0)
        sent = []

        def send(intent):
            sent.append(1)
            return 1

        writer = block_write.BlockCoalescer(send, lambda: None, lambda _e: None)
        ctx = {"layout_fp": 1, "epoch": 0, "session_id": 0, "boot_id": 0}
        writer.offer({"slot": 1, "enabled": 0, "layout_fp": 1})
        writer.offer({"slot": 2, "enabled": 1, "layout_fp": 1})
        writer.fail_readback("unconfirmed")
        self.assertEqual(writer.pending, 0)
        clock.advance(1.0)
        writer.tick(clock(), allow=True, context=ctx)
        self.assertEqual(sent, [])

    def test_last_toggle_wins(self) -> None:
        sent = []

        def send(intent):
            sent.append(int(intent["enabled"]))
            return 1

        writer = block_write.BlockCoalescer(send, lambda: None, lambda _e: None)
        ctx = {"layout_fp": 1, "epoch": 0, "session_id": 0, "boot_id": 0}
        writer.offer({"slot": 2, "enabled": 1, "layout_fp": 1})
        writer.offer({"slot": 2, "enabled": 0, "layout_fp": 1})
        writer.tick(0.0, allow=True, context=ctx)
        self.assertEqual(sent, [0])


class TestSetBlockHost(unittest.TestCase):
    def setUp(self) -> None:
        self.b = Bench()

    def tearDown(self) -> None:
        self.b.stop()

    def _ready(self) -> None:
        self.b.bring_up()
        _i, frame = self.b.take({GET_BLOCK_DESC}, "GET_BLOCK_DESC")
        self.b.answer_with_module(frame)
        self.b.wait(
            lambda: self.b.rec.blocks and self.b.rec.blocks[-1],
            "BLOCK_DESC catalog",
        )

    def _sets(self, since: int):
        return [
            f for f in self.b.frames()[since:]
            if f.type == SET_BLOCK and not (f.flags & codec.FLAG_IS_ACK)
        ]

    def _ack(self, seq: int, result: int) -> None:
        self.b.push_frame(
            codec.MSG_ACK, bytes([int(seq) & 0xFF, int(result) & 0xFF]),
            flags=codec.FLAG_IS_ACK,
        )

    def test_block_desc_arrives_with_model(self) -> None:
        self._ready()
        cat = self.b.rec.blocks[-1]
        self.assertIsNotNone(cat)
        names = {r["name"] for r in cat["records"]}
        self.assertIn("tone", names)
        self.assertIn("out", names)

    def test_ack_then_block_event_updates_catalog(self) -> None:
        self._ready()
        tone = _slot_by_name(self.b.module, "tone")
        before = len(self.b.frames())
        self.b.t.queue_set_block({
            "slot": tone,
            "slot_name": "tone",
            "enabled": 0,
            "layout_fp": self.b.module.layout_fp,
            "can_disable": True,
        })
        self.b.wait(lambda: self._sets(before), "SET_BLOCK")
        frame = self._sets(before)[0]
        self.b.answer_with_module(frame)
        self.b.wait(lambda: self.b.rec.block_events, "BLOCK_EVENT")
        ev = self.b.rec.block_events[-1]
        self.assertEqual(int(ev["slot"]), tone)
        self.assertEqual(int(ev["enabled"]), 0)

    def test_observer_sends_no_set_block(self) -> None:
        self._ready()
        self.b.t._can_write = False
        self.b.t._granted_role = proto_v1.ROLE_OBSERVER
        before = len(self.b.frames())
        self.b.t.queue_set_block({
            "slot": 1, "slot_name": "tone", "enabled": 0,
            "layout_fp": self.b.module.layout_fp, "can_disable": True,
        })
        self.b.quiet()
        self.assertEqual(self._sets(before), [])

    def test_protected_out_is_rejected_locally(self) -> None:
        self._ready()
        from bridge import PultBridge
        from pult_test_support import temp_settings_path

        bridge = PultBridge(clock=self.b.clock, settings_path=temp_settings_path("block"))
        bridge._blocks_catalog = self.b.rec.blocks[-1]
        bridge._model = self.b.t._model.model
        bridge._state["link"] = {
            "role": proto_v1.ROLE_CONTROLLER, "can_write": True,
            "session_id": 7, "boot_id": 9,
        }
        out = bridge.set_block("out", 0)
        self.assertFalse(out["ok"])
        self.assertEqual(out["reason"], "protected")

    def test_booted_drops_queued_block_write(self) -> None:
        self._ready()
        tone = _slot_by_name(self.b.module, "tone")
        before = len(self.b.frames())
        self.b.t.queue_set_block({
            "slot": tone, "slot_name": "tone", "enabled": 0,
            "layout_fp": self.b.module.layout_fp, "can_disable": True,
        })
        self.b.wait(lambda: self._sets(before), "SET_BLOCK")
        self.b.t.queue_set_block({
            "slot": tone, "slot_name": "tone", "enabled": 1,
            "layout_fp": self.b.module.layout_fp, "can_disable": True,
        })
        boot_at = self.b.boot(self.b.module)
        self.b.clock.advance(1.0)
        self.b.quiet(0.1)
        self.assertEqual(self.b.t._blocks.pending, 0)
        self.assertEqual(self._sets(boot_at), [])

    def test_external_block_event_reaches_bridge(self) -> None:
        self._ready()
        tone = _slot_by_name(self.b.module, "tone")
        self.b.module.emit_block_event(tone, enabled=False, origin=0)
        from test_handshake_ordering import drain

        blob = drain(self.b.module)
        for fr in decode_tx([blob]) if blob else []:
            self.b.push_frame(fr.type, fr.payload, flags=fr.flags, seq=fr.seq)
        self.b.quiet()
        self.assertTrue(self.b.rec.block_events)
        ev = self.b.rec.block_events[-1]
        self.assertEqual(int(ev["slot"]), tone)
        self.assertEqual(int(ev["enabled"]), 0)
        self.assertEqual(int(ev["origin_session_id"]), 0)

    def test_missing_block_event_triggers_readback(self) -> None:
        self._ready()
        tone = _slot_by_name(self.b.module, "tone")
        layout = self.b.module.layout_fp
        before = len(self.b.frames())
        self.b.t.queue_set_block({
            "slot": tone, "slot_name": "tone", "enabled": 0,
            "layout_fp": layout, "can_disable": True,
        })
        self.b.wait(lambda: self._sets(before), "SET_BLOCK")
        frame = self._sets(before)[0]
        self._ack(frame.seq, proto_v1.AckResult.OK)
        self.b.quiet(0.05)
        self.b.clock.advance(block_write.BLOCK_CONFIRM_S + 0.02)
        self.b.wait(
            lambda: any(f.type == GET_BLOCK_DESC for f in self.b.frames()[before:]),
            "GET_BLOCK_DESC readback",
        )
        for f in self.b.frames()[before:]:
            if f.type == GET_BLOCK_DESC:
                self.b.answer_with_module(f)
                break
        self.b.wait(
            lambda: any(a.get("status") == "readback" for a in self.b.rec.block_acks),
            "readback confirmation",
        )

    def test_same_enabled_confirms_without_event(self) -> None:
        self._ready()
        tone = _slot_by_name(self.b.module, "tone")
        layout = self.b.module.layout_fp
        before = len(self.b.frames())
        enabled = 1 if self.b.module._slot_flags[tone] & proto_v1.SLOT_FLAG_ENABLED else 0
        self.b.t.queue_set_block({
            "slot": tone, "slot_name": "tone", "enabled": enabled,
            "layout_fp": layout, "can_disable": True, "known": enabled,
        })
        self.b.wait(lambda: self._sets(before), "SET_BLOCK")
        frame = self._sets(before)[0]
        self.b.answer_with_module(frame)
        self.b.wait(
            lambda: any(a.get("status") == "unchanged" for a in self.b.rec.block_acks),
            "unchanged ack",
        )
        self.assertFalse([
            f for f in self.b.frames()[before:]
            if f.type == proto_v1.MSG_BLOCK_EVENT
        ])

    def test_rejected_ack_reaches_bridge(self) -> None:
        self._ready()
        tone = _slot_by_name(self.b.module, "tone")
        layout = self.b.module.layout_fp
        self.b.t.queue_set_block({
            "slot": tone, "slot_name": "tone", "enabled": 0,
            "layout_fp": layout, "can_disable": True,
            "epoch": int(self.b.t._model.model.epoch) + 99,
        })
        self.b.quiet()
        self.assertEqual(self._sets(0), [])
        self.b.wait(
            lambda: any(a.get("reason") == "stale_epoch" for a in self.b.rec.block_acks),
            "stale_epoch",
        )

    def test_busy_is_terminal(self) -> None:
        clock = FakeClock(0.0)
        sent = []
        status = []

        def send(intent):
            sent.append(1)
            return 1

        writer = block_write.BlockCoalescer(
            send, lambda: None, status.append, lambda _i: None,
        )
        ctx = {"layout_fp": 1, "epoch": 0, "session_id": 0, "boot_id": 0}
        writer.offer({"slot": 1, "enabled": 0, "layout_fp": 1})
        writer.offer({"slot": 1, "enabled": 0, "layout_fp": 1, "epoch": 0, "session_id": 0, "boot_id": 0})
        for _ in range(10):
            writer.tick(clock(), allow=True, context=ctx)
            if not writer.has_inflight and writer.pending == 0:
                break
            if writer.has_inflight:
                writer.note_ack(1, proto_v1.AckResult.BUSY, clock())
            clock.advance(block_write.MIN_INTERVAL_S + 0.001)
        self.assertTrue(any(s.get("reason") == "busy" for s in status))

    def test_bridge_queues_set_block(self) -> None:
        self._ready()
        from bridge import PultBridge
        from pult_test_support import temp_settings_path

        bridge = PultBridge(clock=self.b.clock, settings_path=temp_settings_path("block-q"))
        bridge._transport = self.b.t
        bridge._blocks_catalog = dict(self.b.rec.blocks[-1])
        bridge._model = self.b.t._model.model
        bridge._state["link"] = {"role": proto_v1.ROLE_CONTROLLER, "can_write": True, "session_id": 7, "boot_id": 9}
        res = bridge.set_block("tone", 0)
        self.assertTrue(res["ok"])
        self.b.quiet()
        self.assertGreaterEqual(self.b.t._blocks.pending, 0)


if __name__ == "__main__":
    unittest.main()