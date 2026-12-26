"""PULT-4.FIX3: recovery fail-closed, block UI, BLOCK_EVENT during pages."""

from __future__ import annotations

import pathlib
import shutil
import struct
import subprocess
import sys
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import codec  # noqa: E402
import demo_chain  # noqa: E402
import demo_module  # noqa: E402
import proto_v1  # noqa: E402
import transport as tr  # noqa: E402
from test_block_control import SET_BLOCK, _slot_by_name  # noqa: E402
from test_handshake_ordering import MODEL_TYPES, Bench  # noqa: E402
from test_param_control import SET_PARAM, _index  # noqa: E402
from test_pult4_fix2 import (  # noqa: E402
    _ready_blocks,
    _serve_outstanding_model_and_blocks,
    _sets_block,
    _sets_param,
)

GET_BLOCK_DESC = proto_v1.MSG_GET_BLOCK_DESC
GET_LOAD = proto_v1.MSG_GET_LOAD
GET_EQ_CURVE = proto_v1.MSG_GET_EQ_CURVE
BLOCK_EVENT = proto_v1.MSG_BLOCK_EVENT


def _record(slot: int, flags: int, name: str, type_id: str) -> bytes:
    name_b = name.encode("utf-8")
    type_b = type_id.encode("utf-8")
    return (
        struct.pack("<HB", int(slot) & 0xFFFF, int(flags) & 0xFF)
        + bytes([len(name_b)])
        + name_b
        + bytes([len(type_b)])
        + type_b
        + bytes([0])
    )


def _page(first: int, records: list, slots_left: int, layout: int, rev: int) -> bytes:
    body = b"".join(records)
    return struct.pack(
        "<HHHII",
        int(first) & 0xFFFF,
        len(records) & 0xFFFF,
        int(slots_left) & 0xFFFF,
        int(layout) & 0xFFFFFFFF,
        int(rev) & 0xFFFFFFFF,
    ) + body


def _serve_state_only(b: Bench) -> None:
    """Finish the fresh STATE pass and leave BLOCK_DESC unanswered."""
    deadline = time.time() + 5.0
    while b.t._write_recovery_need_state and not getattr(b.t, "_write_recovery_failed", False):
        if time.time() > deadline:
            raise AssertionError("STATE recovery did not finish")
        hit = b._find_unserved(MODEL_TYPES)
        if hit:
            i, frame = hit
            b._served_set().add(i)
            b.answer_with_module(frame)
            b.quiet(0.02)
            continue
        b.clock.advance(0.05)
        b.quiet(0.02)


def _queue_tone_writes(b: Bench) -> None:
    layout = b.module.layout_fp
    idx = _index(b.module, "tone.ls_gain")
    tone = _slot_by_name(b.module, "tone")
    b.t.queue_set_param(idx, 4.0, layout)
    b.t.queue_set_block({
        "slot": tone,
        "slot_name": "tone",
        "enabled": 0,
        "layout_fp": layout,
        "can_disable": True,
    })


class TestRecoveryFailClosed(unittest.TestCase):
    def setUp(self) -> None:
        self.b = Bench()

    def tearDown(self) -> None:
        self.b.stop()

    def test_block_desc_exhaustion_after_state_blocks_writes(self) -> None:
        _ready_blocks(self.b)
        self.b.t._arm_write_recovery(self.b.clock())
        _serve_state_only(self.b)
        self.assertFalse(self.b.t._write_recovery_need_state)
        if self.b.t._block_reader.active:
            for _ in range(4):
                self.b.clock.advance(tr.METER_LIST_TIMEOUT_S + 0.05)
                self.b.quiet(0.05)
        self.assertTrue(getattr(self.b.t, "_write_recovery_failed", False))
        self.assertFalse(self.b.t._write_recovery_ready())
        self.assertIsNone(self.b.t._block_catalog)
        self.assertTrue(any(
            isinstance(err, dict) and err.get("kind") == "write_recovery"
            for err in self.b.rec.errors
        ))
        mid = len(self.b.frames())
        gets = sum(1 for f in self.b.frames() if f.type == GET_BLOCK_DESC)
        _queue_tone_writes(self.b)
        self.b.quiet(0.2)
        self.b.clock.advance(2.0)
        self.b.quiet(0.1)
        self.assertEqual(_sets_param(self.b, mid), [])
        self.assertEqual(_sets_block(self.b, mid), [])
        later = sum(1 for f in self.b.frames() if f.type == GET_BLOCK_DESC)
        self.assertEqual(later, gets)
        self.assertFalse(self.b.t._write_recovery_ready())

    def test_failed_state_acquisition_blocks_writes(self) -> None:
        _ready_blocks(self.b)
        self.b.t._arm_write_recovery(self.b.clock())
        for _ in range(6):
            self.b.clock.advance(0.35)
            self.b.quiet(0.04)
        self.assertTrue(getattr(self.b.t, "_write_recovery_failed", False))
        self.assertFalse(self.b.t._write_recovery_ready())
        caps = sum(1 for f in self.b.frames() if f.type == codec.MSG_DSP_GET_CAPS)
        mid = len(self.b.frames())
        _queue_tone_writes(self.b)
        self.b.clock.advance(2.0)
        self.b.quiet(0.1)
        self.assertEqual(_sets_param(self.b, mid), [])
        self.assertEqual(_sets_block(self.b, mid), [])
        caps_later = sum(1 for f in self.b.frames() if f.type == codec.MSG_DSP_GET_CAPS)
        self.assertEqual(caps_later, caps)
        self.assertTrue(any(
            isinstance(err, dict) and err.get("detail") == "state_unavailable"
            for err in self.b.rec.errors
        ))

    def test_successful_recovery_restores_write_readiness(self) -> None:
        _ready_blocks(self.b)
        self.b.t._arm_write_recovery(self.b.clock())
        self.assertFalse(self.b.t._write_recovery_ready())
        _serve_outstanding_model_and_blocks(self.b)
        self.assertFalse(self.b.t._write_recovery)
        self.assertTrue(self.b.t._write_recovery_ready())
        self.assertIsNotNone(self.b.t._block_catalog)
        mid = len(self.b.frames())
        _queue_tone_writes(self.b)
        self.b.wait(lambda: _sets_param(self.b, mid), "SET_PARAM after recovery")
        self.b.wait(lambda: _sets_block(self.b, mid), "SET_BLOCK after recovery")


class TestBlockEventDuringPages(unittest.TestCase):
    def setUp(self) -> None:
        self.b = Bench()

    def tearDown(self) -> None:
        self.b.stop()

    def test_event_on_first_page_survives_final_page(self) -> None:
        self.b.bring_up()
        _i, _frame = self.b.take({GET_BLOCK_DESC}, "GET_BLOCK_DESC")
        live = self.b.t._model.model
        layout = int(live.layout_fp)
        rev = 5
        blobs = []
        tone_flags = tone_slot = 0
        for slot, (name, type_id, _params) in enumerate(demo_chain.CHAIN):
            flags = demo_module._slot_block_flags(name)
            if name == "tone":
                tone_flags, tone_slot = flags, slot
            blobs.append(_record(slot, flags, name, type_id))
        event_flags = (tone_flags & ~proto_v1.SLOT_FLAG_ENABLED) | proto_v1.SLOT_FLAG_AUTO_OFF
        split = tone_slot + 1
        self.b.push_frame(
            proto_v1.MSG_BLOCK_DESC, _page(0, blobs[:split], len(blobs) - split, layout, rev))
        self.b.quiet(0.05)
        self.b.push_frame(
            BLOCK_EVENT,
            struct.pack("<HBIII", tone_slot, event_flags & 0xFF, layout, rev + 1, 99),
        )
        self.b.quiet(0.05)
        self.b.push_frame(proto_v1.MSG_BLOCK_DESC, _page(split, blobs[split:], 0, layout, rev))
        self.b.wait(lambda: self.b.rec.blocks and self.b.rec.blocks[-1], "completed catalog")
        cat = self.b.t._block_catalog
        self.assertIsNotNone(cat)
        tone = next(rec for rec in cat.records if rec.name == "tone")
        self.assertEqual(int(tone.flags) & 0xFF, event_flags & 0xFF)
        self.assertFalse(tone.is_enabled)
        self.assertTrue(tone.auto_off)

        from bridge import PultBridge
        from pult_test_support import temp_settings_path

        bridge = PultBridge(clock=self.b.clock, settings_path=temp_settings_path("ev"))
        bridge._on_blocks(dict(self.b.rec.blocks[-1]))
        exposed = bridge.get_state()["block_live"]["by_name"]["tone"]
        self.assertFalse(exposed["enabled"])
        self.assertTrue(exposed["auto_off"])
        self.assertFalse(exposed["effective"])


class TestInflightLoadParamBlock(unittest.TestCase):
    def setUp(self) -> None:
        self.b = Bench()

    def tearDown(self) -> None:
        self.b.stop()

    def test_load_holds_the_budget_without_disabling_writes(self) -> None:
        _ready_blocks(self.b)
        original = self.b.t._max_inflight
        self.b.t._max_inflight = lambda: 1
        try:
            if not self.b.t._load_poller.outstanding:
                self.b.clock.advance(0.5)
                self.b.quiet(0.1)
            self.assertTrue(self.b.t._load_poller.outstanding)
            self.assertIs(self.b.t._tick_load_poll.__func__, tr.PultTransport._tick_load_poll)
            mid = len(self.b.frames())
            _queue_tone_writes(self.b)
            self.b.quiet(0.15)
            self.assertEqual(_sets_param(self.b, mid), [])
            self.assertEqual(_sets_block(self.b, mid), [])
            hit = self.b._find_unserved({GET_LOAD})
            self.assertIsNotNone(hit)
            i, frame = hit
            self.b._served_set().add(i)
            self.b.answer_with_module(frame)

            def _service_reads() -> None:
                for types in ({GET_LOAD}, {GET_EQ_CURVE}):
                    found = self.b._find_unserved(types)
                    if not found:
                        continue
                    idx, req = found
                    self.b._served_set().add(idx)
                    self.b.answer_with_module(req)
                    return
                for idx, req in enumerate(self.b.frames()):
                    if idx in self.b._served_set():
                        continue
                    if req.type != proto_v1.MSG_BYPASS or req.payload:
                        continue
                    if req.flags & codec.FLAG_IS_ACK:
                        continue
                    self.b._served_set().add(idx)
                    self.b.answer_with_module(req)
                    return

            def _landed() -> bool:
                _service_reads()
                return bool(_sets_param(self.b, mid) or _sets_block(self.b, mid))

            self.b.wait(_landed, "a write after LOAD")
            self.b.wait(
                lambda: (_service_reads(), _sets_param(self.b, mid))[1],
                "SET_PARAM still admitted",
            )
            self.b.wait(
                lambda: (_service_reads(), _sets_block(self.b, mid))[1],
                "SET_BLOCK still admitted",
            )
        finally:
            self.b.t._max_inflight = original


class TestBlockUiDom(unittest.TestCase):
    def test_real_app_creates_and_updates_block_toggles(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required for the DOM regression")
        script = pathlib.Path(__file__).with_name("pult_block_ui_dom.js")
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
        self.assertIn("OK block ui dom", proc.stdout)


if __name__ == "__main__":
    unittest.main()
