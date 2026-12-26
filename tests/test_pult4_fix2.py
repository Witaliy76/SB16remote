"""PULT-4.FIX2: transmission admission, write recovery, block_live, integration."""

from __future__ import annotations

import pathlib
import struct
import sys
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import block_read  # noqa: E402
import block_write  # noqa: E402
import codec  # noqa: E402
import demo_chain  # noqa: E402
import param_write  # noqa: E402
import proto_v1  # noqa: E402
from test_block_control import GET_BLOCK_DESC, SET_BLOCK, _slot_by_name  # noqa: E402
from test_handshake_ordering import (  # noqa: E402
    Bench,
    GET_CAPS,
    GET_DESC,
    GET_STATE,
    MODEL_TYPES,
)
from test_param_control import SET_PARAM, _index, _value_of  # noqa: E402

BLOCK_CONFIRM_S = block_write.BLOCK_CONFIRM_S
PARAM_CONFIRM_S = param_write.PARAM_CONFIRM_S


def _sets_param(b: Bench, since: int = 0):
    return [
        f for f in b.frames()[since:]
        if f.type == SET_PARAM and not (f.flags & codec.FLAG_IS_ACK)
    ]


def _sets_block(b: Bench, since: int = 0):
    return [
        f for f in b.frames()[since:]
        if f.type == SET_BLOCK and not (f.flags & codec.FLAG_IS_ACK)
    ]


def _ready_blocks(b: Bench) -> None:
    b.bring_up()
    _i, frame = b.take({GET_BLOCK_DESC}, "GET_BLOCK_DESC")
    b.answer_with_module(frame)
    b.wait(lambda: b.rec.blocks and b.rec.blocks[-1], "BLOCK_DESC catalog")


def _serve_outstanding_model_and_blocks(b: Bench) -> None:
    """Answer any unserved CAPS/DESC/STATE/BLOCK_DESC while recovery runs."""
    deadline = time.time() + 5.0
    while b.t._write_recovery and not b.t._write_recovery_ready():
        if time.time() > deadline:
            raise AssertionError("write recovery timed out")
        hit = b._find_unserved(MODEL_TYPES)
        if hit:
            i, f = hit
            b._served_set().add(i)
            b.answer_with_module(f)
            b.quiet(0.02)
            continue
        hit = b._find_unserved({GET_BLOCK_DESC})
        if hit:
            i, f = hit
            b._served_set().add(i)
            b.answer_with_module(f)
            b.quiet(0.02)
            continue
        b.clock.advance(0.25)
        b.quiet(0.04)


class TestBlockTransmissionAdmission(unittest.TestCase):
    def setUp(self) -> None:
        self.b = Bench()

    def tearDown(self) -> None:
        self.b.stop()

    def _intent(self, **kw):
        live = self.b.t._model.model
        link = self.b.t._link
        base = {
            "slot": 0,
            "slot_name": "tone",
            "enabled": 0,
            "layout_fp": int(live.layout_fp),
            "epoch": int(live.epoch),
            "session_id": int(link.session_id),
            "boot_id": int(link.device.boot_id),
            "state_revision": int(getattr(live, "state_revision", 0) or 0),
            "can_disable": True,
        }
        base.update(kw)
        return base

    def _inject_slot_zero_out(self) -> None:
        flags = (
            proto_v1.SLOT_FLAG_IS_BLOCK
            | proto_v1.SLOT_FLAG_PRESENT
            | proto_v1.SLOT_FLAG_ENABLED
            | proto_v1.SLOT_FLAG_PERSISTED
        )
        rec = proto_v1.SlotRecord(0, flags, "out", "out")
        cat = self.b.t._block_catalog
        assert cat is not None
        self.b.t._block_catalog = block_read.BlockCatalog(
            layout_fp=int(cat.layout_fp),
            state_revision=int(cat.state_revision),
            records=(rec,) + tuple(
                r for r in cat.records if int(r.slot) != 0
            ),
        )

    def test_admit_rejects_forged_can_disable_on_slot_zero(self) -> None:
        _ready_blocks(self.b)
        self._inject_slot_zero_out()
        before = len(self.b.frames())
        self.b.t.queue_set_block(self._intent(
            slot=0, slot_name="out", enabled=0, can_disable=True,
        ))
        self.b.quiet(0.2)
        self.assertEqual(_sets_block(self.b, before), [])

    def test_admit_accepts_legal_slot_zero(self) -> None:
        _ready_blocks(self.b)
        first = _slot_by_name(self.b.module, "mono")
        self.assertEqual(first, 0)
        before = len(self.b.frames())
        self.b.t.queue_set_block(self._intent(slot=first, slot_name="mono", enabled=0))
        self.b.wait(lambda: _sets_block(self.b, before), "SET_BLOCK slot 0")
        slot_wire = struct.unpack_from("<H", _sets_block(self.b, before)[0].payload, 0)[0]
        self.assertEqual(slot_wire, 0)

    def test_admit_rejects_invalid_enabled_without_coerce(self) -> None:
        _ready_blocks(self.b)
        tone = _slot_by_name(self.b.module, "tone")
        before = len(self.b.frames())
        self.b.t.queue_set_block(self._intent(slot=tone, enabled=2))
        self.b.quiet(0.2)
        self.assertEqual(_sets_block(self.b, before), [])

    def test_admit_rejects_without_validated_catalog(self) -> None:
        self.b.bring_up()
        live = self.b.t._model.model
        link = self.b.t._link
        self.b.t._block_catalog = None
        self.b.t._stop_block_desc_read()
        before = len(self.b.frames())
        self.b.t.queue_set_block({
            "slot": 1,
            "slot_name": "tone",
            "enabled": 0,
            "layout_fp": int(live.layout_fp),
            "epoch": int(live.epoch),
            "session_id": int(link.session_id),
            "boot_id": int(link.device.boot_id),
            "can_disable": True,
        })
        self.b.quiet(0.2)
        self.assertEqual(_sets_block(self.b, before), [])


class TestReadbackRecovery(unittest.TestCase):
    def setUp(self) -> None:
        self.b = Bench()

    def tearDown(self) -> None:
        self.b.stop()

    def _ack(self, seq: int, result: int) -> None:
        self.b.push_frame(
            codec.MSG_ACK,
            bytes([int(seq) & 0xFF, int(result) & 0xFF]),
            flags=codec.FLAG_IS_ACK,
        )

    def test_param_exhaust_readback_blocks_new_write_until_recovery(self) -> None:
        _ready_blocks(self.b)
        idx = _index(self.b.module, "tone.ls_gain")
        layout = self.b.module.layout_fp
        before = len(self.b.frames())
        self.b.t.queue_set_param(idx, 2.5, layout)
        self.b.wait(lambda: _sets_param(self.b, before), "SET_PARAM A")
        seq = _sets_param(self.b, before)[0].seq
        self._ack(seq, proto_v1.AckResult.OK)
        self.b.quiet(0.05)
        self.b.clock.advance(PARAM_CONFIRM_S + 0.05)
        self.b.quiet(0.05)
        for _ in range(4):
            reads = [
                f for f in self.b.frames()[before:]
                if f.type == codec.MSG_DSP_GET_STATE
            ]
            if not reads:
                self.b.clock.advance(param_write.ACK_TIMEOUT_S)
                self.b.quiet(0.05)
                continue
            for f in reads[-1:]:
                self._ack(f.seq, proto_v1.AckResult.FAILED)
            self.b.clock.advance(param_write.ACK_TIMEOUT_S + 0.05)
            self.b.quiet(0.05)
        self.b.wait(lambda: self.b.t._write_recovery, "write recovery armed")
        mid = len(self.b.frames())
        self.b.t.queue_set_param(idx, 9.0, layout)
        tone = _slot_by_name(self.b.module, "tone")
        self.b.t.queue_set_block({
            "slot": tone, "slot_name": "tone", "enabled": 0,
            "layout_fp": layout, "can_disable": True,
        })
        self.b.quiet(0.15)
        self.assertEqual(_sets_param(self.b, mid), [])
        self.assertEqual(_sets_block(self.b, mid), [])
        _serve_outstanding_model_and_blocks(self.b)
        self.assertFalse(self.b.t._write_recovery)
        self.b.wait(lambda: _sets_param(self.b, mid), "SET_PARAM B after recovery")
        self.assertEqual(len(_sets_param(self.b, mid)), 1)
        self.assertAlmostEqual(_value_of(_sets_param(self.b, mid)[0]), 9.0)

    def test_block_exhaust_readback_blocks_new_write_until_recovery(self) -> None:
        _ready_blocks(self.b)
        tone = _slot_by_name(self.b.module, "tone")
        layout = self.b.module.layout_fp
        before = len(self.b.frames())
        self.b.t.queue_set_block({
            "slot": tone, "slot_name": "tone", "enabled": 0,
            "layout_fp": layout, "can_disable": True,
        })
        self.b.wait(lambda: _sets_block(self.b, before), "SET_BLOCK A")
        seq = _sets_block(self.b, before)[0].seq
        self._ack(seq, proto_v1.AckResult.OK)
        self.b.clock.advance(BLOCK_CONFIRM_S + 0.05)
        self.b.quiet(0.05)
        for _ in range(4):
            reads = [f for f in self.b.frames()[before:] if f.type == GET_BLOCK_DESC]
            if not reads:
                self.b.clock.advance(block_write.ACK_TIMEOUT_S)
                self.b.quiet(0.05)
                continue
            for f in reads[-1:]:
                self._ack(f.seq, proto_v1.AckResult.FAILED)
            self.b.clock.advance(block_write.ACK_TIMEOUT_S + 0.05)
            self.b.quiet(0.05)
        self.b.wait(lambda: self.b.t._write_recovery, "write recovery armed")
        mid = len(self.b.frames())
        self.b.t.queue_set_block({
            "slot": tone, "slot_name": "tone", "enabled": 1,
            "layout_fp": layout, "can_disable": True,
        })
        self.b.quiet(0.15)
        self.assertEqual(_sets_block(self.b, mid), [])
        _serve_outstanding_model_and_blocks(self.b)
        self.b.wait(lambda: _sets_block(self.b, mid), "SET_BLOCK B after recovery")


class TestBlockLivePresentation(unittest.TestCase):
    def setUp(self) -> None:
        self.b = Bench()

    def tearDown(self) -> None:
        self.b.stop()

    def test_block_live_exposes_effective_and_auto_off(self) -> None:
        _ready_blocks(self.b)
        from bridge import PultBridge
        from pult_test_support import temp_settings_path

        bridge = PultBridge(clock=self.b.clock, settings_path=temp_settings_path("bl"))
        bridge._transport = self.b.t
        bridge._blocks_catalog = dict(self.b.rec.blocks[-1])
        bridge._model = self.b.t._model.model
        bridge._state["link"] = {
            "role": proto_v1.ROLE_CONTROLLER,
            "can_write": True,
            "session_id": 1,
            "boot_id": 1,
        }
        tone = _slot_by_name(self.b.module, "tone")
        cat = bridge._blocks_catalog
        recs = []
        for rec in cat["records"]:
            if int(rec["slot"]) == tone:
                flags = int(rec.get("flags") or 0) | proto_v1.SLOT_FLAG_AUTO_OFF
                recs.append({**rec, "flags": flags, "auto_off": True, "enabled": True})
            else:
                recs.append(dict(rec))
        bridge._blocks_catalog = {**cat, "records": recs}
        live = bridge.get_state()["block_live"]
        item = live["by_name"]["tone"]
        self.assertTrue(item["enabled"])
        self.assertTrue(item["auto_off"])
        self.assertFalse(item["effective"])

    def test_late_block_desc_does_not_bump_model_epoch(self) -> None:
        self.b.bring_up()
        from bridge import PultBridge
        from pult_test_support import temp_settings_path

        bridge = PultBridge(clock=self.b.clock, settings_path=temp_settings_path("late"))
        bridge._on_model(self.b.t._model.model)
        epoch_before = bridge.get_model(-1)["epoch"]
        _i, frame = self.b.take({GET_BLOCK_DESC}, "GET_BLOCK_DESC")
        self.b.answer_with_module(frame)
        self.b.wait(lambda: self.b.rec.blocks, "BLOCK_DESC")
        bridge._on_blocks(dict(self.b.rec.blocks[-1]))
        got = bridge.get_model(epoch_before)
        self.assertEqual(got["epoch"], epoch_before)
        self.assertFalse(got["changed"])


class TestPult4Fix2Integration(unittest.TestCase):
    def setUp(self) -> None:
        self.b = Bench()

    def tearDown(self) -> None:
        self.b.stop()

    def test_block_event_during_block_desc_acquisition_updates_catalog(self) -> None:
        self.b.bring_up()
        tone = _slot_by_name(self.b.module, "tone")
        _i, frame = self.b.take({GET_BLOCK_DESC}, "GET_BLOCK_DESC")
        self.b.module.emit_block_event(tone, enabled=False, origin=0)
        from test_handshake_ordering import drain

        self.b.ser.push(drain(self.b.module))
        self.b.answer_with_module(frame)
        self.b.wait(lambda: self.b.rec.block_events, "BLOCK_EVENT")
        self.b.wait(lambda: self.b.rec.blocks, "catalog")

    def test_cumulative_block_authorization_and_recovery_smoke(self) -> None:
        _ready_blocks(self.b)
        tone = _slot_by_name(self.b.module, "tone")
        self.assertIsNone(self.b.t._admit_block({
            "slot": tone,
            "slot_name": "tone",
            "enabled": 0,
            "layout_fp": self.b.module.layout_fp,
            "epoch": int(self.b.t._model.model.epoch),
            "session_id": int(self.b.t._link.session_id),
            "boot_id": int(self.b.t._link.device.boot_id),
        }))


if __name__ == "__main__":
    unittest.main()