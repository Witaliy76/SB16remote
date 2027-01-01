"""A user slot the module cannot read is shown as an error, not as empty."""
import dataclasses
import struct
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import codec
import demo_module as dm
import preset_rc5 as rc
import proto_v1
from bridge import PultBridge
from test_device_presets_ui import bench_v1_demo

PIDS = [bytes([0xA0 + n]) * 16 for n in (1, 2, 3)]
FAILED = int(proto_v1.AckResult.FAILED)
NOT_FOUND = int(proto_v1.AckResult.NOT_FOUND)
BUSY = int(proto_v1.AckResult.BUSY)


def list_payload(used):
    """One PRESET_LIST page with the rc5 tail and the given populated flags."""
    users = bytes([3])
    committed = bytes([3])
    for n, (pid, flag) in enumerate(zip(PIDS, used), 1):
        users += bytes([n]) + pid + bytes([flag])
        committed += bytes([n]) + bytes(20)
    tail = b""
    for tag, value in ((64, users), (65, bytes(59)), (66, bytes(35)), (67, committed)):
        tail += bytes([tag, len(value)]) + value
    return struct.pack("<HHHIH", 0, 0, 0, 4096, 6) + tail


class Link:
    """The real transport job machine with a scripted module and a fake clock."""

    def __init__(self):
        self.t = t = bench_v1_demo(dm.FakeModule(model_version=1, v1_handshake=True)).t
        t._preset_storage_advertised = t._preset_op_ready = lambda: True
        self.events = []
        t._cb = dataclasses.replace(t._cb, on_device_presets=self.events.append)
        t._conn = t._model = None
        self.seq = 0
        self.now = 1.0
        self.sent = []
        t._clock = lambda: self.now
        t._send_frame = self._send

    def _send(self, kind, payload, flags=0):
        self.seq += 1
        self.sent.append((kind, bytes(payload)))
        return self.seq

    def ack(self, result):
        self.t._handle_ack(SimpleNamespace(payload=bytes([self.seq, result])))

    def refresh(self, used, answers):
        """One list read; ``answers`` maps a slot id to its GET_PRESET result."""
        assert self.t.request_device_preset_list()
        for _ in range(40):
            before = len(self.sent)
            self.t._tick_preset_ops(self.now)
            self.now += 1.0
            if len(self.sent) > before:
                kind, payload = self.sent[-1]
                if kind == proto_v1.MSG_GET_PRESET_LIST:
                    self.t._handle_frame(codec.Frame(
                        type=proto_v1.MSG_PRESET_LIST, flags=0, seq=9, payload=list_payload(used)))
                elif answers.get(payload[:16]) is not None:
                    self.ack(answers[payload[:16]])
            if self.t._preset_job is None:
                break
        assert self.t._preset_job is None
        return [s["state"] for s in self.events[-1]["meta"]["slots"]]

    def probes(self):
        return [p[:16] for k, p in self.sent if k == proto_v1.MSG_GET_PRESET]


class DamagedSlot(unittest.TestCase):
    def test_damaged_and_empty_are_told_apart(self):
        link = Link()
        states = link.refresh((1, 0, 0), {PIDS[1]: FAILED, PIDS[2]: NOT_FOUND})
        self.assertEqual(states, ["ok", "error", "empty"])
        self.assertEqual(link.probes(), PIDS[1:])
        self.assertEqual([e["kind"] for e in link.events], ["list"])

    def test_refresh_does_not_ask_again(self):
        link = Link()
        answers = {PIDS[1]: FAILED, PIDS[2]: NOT_FOUND}
        for _ in range(3):
            self.assertEqual(link.refresh((1, 0, 0), answers), ["ok", "error", "empty"])
        self.assertEqual(len(link.probes()), 2)

    def test_successful_write_heals_slot(self):
        link = Link()
        link.refresh((1, 0, 1), {PIDS[1]: FAILED})
        self.assertEqual(link.refresh((1, 1, 1), {}), ["ok", "ok", "ok"])
        # Deleted later: the old error must not come back from the cache.
        self.assertEqual(link.refresh((1, 0, 1), {PIDS[1]: NOT_FOUND}), ["ok", "empty", "ok"])

    def test_finished_write_event_drops_the_old_answer(self):
        link = Link()
        link.refresh((1, 0, 1), {PIDS[1]: NOT_FOUND})
        event = b"K"
        for tag, value in ((54, PIDS[1]), (64, b"r" * 16), (65, b"\x01"), (66, b"\x04"), (67, b"\x04")):
            event += bytes([tag, len(value)]) + value
        link.t._handle_frame(codec.Frame(type=codec.MSG_EVENT, flags=0, seq=9, payload=event))
        self.assertEqual(link.refresh((1, 0, 1), {PIDS[1]: FAILED}), ["ok", "error", "ok"])

    def test_no_clear_answer_is_unknown_and_list_still_arrives(self):
        for answers in ({}, {PIDS[1]: BUSY}):
            with self.subTest(answers=answers):
                link = Link()
                self.assertEqual(link.refresh((1, 0, 1), answers), ["ok", "unknown", "ok"])
                self.assertEqual(link.refresh((1, 0, 1), {PIDS[1]: FAILED}), ["ok", "error", "ok"])

    def test_new_session_asks_again(self):
        link = Link()
        link.refresh((1, 0, 1), {PIDS[1]: FAILED})
        link.t._reset_preset_ops()
        self.assertEqual(link.refresh((1, 0, 1), {PIDS[1]: NOT_FOUND}), ["ok", "empty", "ok"])

    def test_bridge_allows_only_a_new_save(self):
        b = PultBridge(demo=True, v1_handshake=True)
        b._transport = Mock()
        pid, token = PIDS[0].hex(), "bb" * 16
        b._state.update(port_open=True, last_frame_at=b._clock(),
                        link=dict(implicit_session=True, can_write=True, role=2),
                        model=dict(feature_bits=rc.STORAGE | rc.CAPTURE | rc.MANAGE, epoch=1))
        b._on_device_presets(dict(kind="list", items=[], meta=dict(
            slots=[dict(id=pid, populated=False, state="error")])))
        self.assertFalse(b.apply_device_preset(pid)["ok"])
        self.assertFalse(b.store_preset("delete", pid, token, "", False)["ok"])
        self.assertFalse(b.store_preset("rename", pid, token, "Test", False)["ok"])
        b._transport.request_device_preset_apply.assert_not_called()
        b._transport.request_preset_store.assert_not_called()
        self.assertTrue(b.store_preset("save", pid, token, "Test", False)["ok"])


if __name__ == "__main__":
    unittest.main()
