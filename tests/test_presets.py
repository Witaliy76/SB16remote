"""Preset transfer tests: BEGIN -> CHUNK* -> COMMIT (§26), and paged reads.

``DFE_proto`` ``docs/PROTOCOL.md`` (``v1.0.0-rc1``) §26. Each test drives
:class:`presets.PresetTransfer` directly with frames and a fake clock, and a
scripted ``send`` that records what went out: no threads, no ports.

What the cases pin down:

* the three-step order, with the chunk size taken from the module's reply;
* a content body that needs several chunks, and one that fits in a single chunk;
* ACK BUSY waits and retries, a lost answer retries with the same ``seq``;
* TOO_LARGE / BAD_ARG / FAILED abort and leave nothing stored;
* content that §26 calls damaged is refused before anything goes on the wire.

The read side (list pages, content pieces) is checked separately: it is plain
data handling, not a state machine.
"""

import pathlib
import struct
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import codec  # noqa: E402
import presets  # noqa: E402
import proto_v1  # noqa: E402

PRESET_ID = bytes(range(0x10, 0x20))


def frame(msg_type: int, payload: bytes = b"", seq: int = 0, flags: int = 0) -> codec.Frame:
    return codec.Frame(type=msg_type, flags=flags, seq=seq, payload=payload)


def ack_frame(seq: int, result: int) -> codec.Frame:
    return frame(codec.MSG_ACK, bytes([seq, result]), flags=codec.FLAG_IS_ACK)


def transfer_reply(transfer_id: int = 3, max_chunk: int = 510) -> codec.Frame:
    return frame(
        proto_v1.MSG_PRESET_TRANSFER, struct.pack("<IH", transfer_id, max_chunk)
    )


def content(block: str = "tone", param: str = "tone.ls_gain", value: float = 3.5) -> bytes:
    """A small legal preset body: one block, one parameter, one check, one switch."""
    rec = proto_v1.PresetContentFrame(
        records=(
            proto_v1.PresetContentRecord(type=1, name=block, on=1),
            proto_v1.PresetContentRecord(type=2, name=param, value=value),
            proto_v1.PresetContentRecord(type=3, name="tone.hs_gain"),
            proto_v1.PresetContentRecord(type=4, on=1),
        )
    )
    return proto_v1.encode_preset_content(rec)


class Harness:
    """A transfer plus the frames it sent and the outcomes it reported."""

    def __init__(self, now: float = 1000.0) -> None:
        self.now = now
        self.sent = []          # (msg_type, payload, want_ack, seq)
        self.done = []
        self.errors = []
        self.seq = 0
        self.transfer = presets.PresetTransfer(
            self._send,
            clock=self.clock,
            on_done=self.done.append,
            on_error=self.errors.append,
        )

    def clock(self) -> float:
        return self.now

    def _send(self, msg_type: int, payload: bytes, want_ack: bool, seq=None):
        if seq is None:
            self.seq = (self.seq + 1) & 0xFF
            seq = self.seq
        self.sent.append((msg_type, payload, want_ack, seq))
        return seq

    def feed(self, f: codec.Frame) -> bool:
        return self.transfer.on_frame(f, self.now)

    def tick(self) -> None:
        self.transfer.tick(self.now)

    def advance(self, dt: float) -> None:
        self.now += dt

    def last_seq(self) -> int:
        return self.sent[-1][3]

    def sent_types(self):
        return [t for t, _p, _a, _s in self.sent]


class TestHappyPath(unittest.TestCase):
    def test_begin_chunk_commit_order(self):
        h = Harness()
        body = content()
        h.transfer.start(h.now, PRESET_ID, "Evening", body)
        h.tick()
        self.assertEqual(h.sent_types(), [proto_v1.MSG_PRESET_BEGIN])
        self.assertTrue(h.sent[0][2], "BEGIN must ask for an ACK")

        begin = h.sent[0][1]
        self.assertEqual(begin[:16], PRESET_ID)
        self.assertEqual(struct.unpack_from("<H", begin, 16)[0], 1)
        self.assertEqual(struct.unpack_from("<I", begin, 18)[0], len(body))
        self.assertEqual(
            struct.unpack_from("<I", begin, 22)[0], proto_v1.preset_crc32(body)
        )

        # The module answers with a transfer id and a chunk size.
        h.feed(transfer_reply(transfer_id=3, max_chunk=510))
        h.tick()
        self.assertEqual(h.sent_types()[-1], proto_v1.MSG_PRESET_CHUNK)

        chunk = h.sent[-1][1]
        self.assertEqual(struct.unpack_from("<I", chunk, 0)[0], 3, "transfer_id")
        self.assertEqual(struct.unpack_from("<I", chunk, 4)[0], 0, "offset")
        self.assertEqual(struct.unpack_from("<H", chunk, 8)[0], len(body))

        h.feed(ack_frame(h.last_seq(), codec.ACK_OK))
        h.tick()
        self.assertEqual(h.sent_types()[-1], proto_v1.MSG_PRESET_COMMIT)

        commit = h.sent[-1][1]
        self.assertEqual(struct.unpack_from("<I", commit, 0)[0], 3)
        self.assertEqual(
            struct.unpack_from("<I", commit, 4)[0], proto_v1.preset_crc32(body)
        )

        h.feed(ack_frame(h.last_seq(), codec.ACK_OK))
        self.assertTrue(h.transfer.phase == presets.DONE)
        self.assertEqual(len(h.done), 1)
        self.assertEqual(h.done[0].name, "Evening")
        self.assertEqual(h.done[0].size, len(body))
        self.assertEqual(h.errors, [])

    def test_empty_content_is_one_empty_transfer(self):
        """An empty preset is legal (§26 content_empty) and still needs COMMIT."""
        h = Harness()
        h.transfer.start(h.now, PRESET_ID, "Empty", b"")
        h.tick()
        self.assertEqual(h.sent_types(), [proto_v1.MSG_PRESET_BEGIN])
        begin = h.sent[0][1]
        self.assertEqual(struct.unpack_from("<I", begin, 18)[0], 0, "total_size 0")

        h.feed(transfer_reply())
        h.tick()
        # Nothing to send: an empty body goes straight to COMMIT.
        self.assertEqual(h.sent_types()[-1], proto_v1.MSG_PRESET_COMMIT)
        h.feed(ack_frame(h.last_seq(), codec.ACK_OK))
        self.assertEqual(h.done[0].size, 0)

    def test_large_content_is_split_by_max_chunk(self):
        """The module's max_chunk decides the pieces; every offset is contiguous."""
        h = Harness()
        body = content(param="tone.ls_gain", value=3.5)
        # Force a small chunk size so one body needs several pieces.
        h.transfer.start(h.now, PRESET_ID, "P", body)
        h.tick()
        h.feed(transfer_reply(transfer_id=9, max_chunk=8))
        h.tick()

        offsets = []
        while h.transfer.phase == presets.CHUNK:
            payload = h.sent[-1][1]
            offsets.append(struct.unpack_from("<I", payload, 4)[0])
            length = struct.unpack_from("<H", payload, 8)[0]
            self.assertLessEqual(length, 8, "a chunk must not exceed max_chunk")
            h.feed(ack_frame(h.last_seq(), codec.ACK_OK))
            h.tick()

        self.assertEqual(offsets[0], 0)
        self.assertEqual(offsets, sorted(offsets), "offsets must be in order")
        self.assertGreater(len(offsets), 1, "8-byte chunks must split this body")
        # Reassembled from the sent chunks, the body must match exactly.
        joined = b"".join(
            p[10:] for (t, p, _a, _s) in h.sent if t == proto_v1.MSG_PRESET_CHUNK
        )
        self.assertEqual(joined, body)
        self.assertEqual(h.sent_types()[-1], proto_v1.MSG_PRESET_COMMIT)


class TestFailures(unittest.TestCase):
    def test_too_large_aborts_and_stores_nothing(self):
        h = Harness()
        h.transfer.start(h.now, PRESET_ID, "Big", content())
        h.tick()
        h.feed(ack_frame(h.last_seq(), int(proto_v1.AckResult.TOO_LARGE)))
        self.assertEqual(h.transfer.phase, presets.FAILED)
        self.assertIsNone(h.transfer.stored)
        self.assertEqual(len(h.errors), 1)
        self.assertIn("TOO_LARGE", h.errors[0])

    def test_failed_commit_keeps_nothing(self):
        """§26: a bad CRC or size is FAILED, and the stored preset is untouched."""
        h = Harness()
        h.transfer.start(h.now, PRESET_ID, "P", content())
        h.tick()
        h.feed(transfer_reply())
        h.tick()
        h.feed(ack_frame(h.last_seq(), codec.ACK_OK))
        h.tick()
        self.assertEqual(h.sent_types()[-1], proto_v1.MSG_PRESET_COMMIT)
        h.feed(ack_frame(h.last_seq(), codec.ACK_FAILED))
        self.assertEqual(h.transfer.phase, presets.FAILED)
        self.assertIsNone(h.transfer.stored)
        self.assertEqual(h.done, [])

    def test_bad_arg_aborts(self):
        h = Harness()
        h.transfer.start(h.now, PRESET_ID, "P", content())
        h.tick()
        h.feed(ack_frame(h.last_seq(), codec.ACK_BAD_ARG))
        self.assertEqual(h.transfer.phase, presets.FAILED)

    def test_lost_begin_retries_with_the_same_seq(self):
        h = Harness()
        h.transfer.start(h.now, PRESET_ID, "P", content())
        h.tick()
        first = h.sent[0]
        for _ in range(presets.MAX_ATTEMPTS):
            h.advance(presets.REQUEST_TIMEOUT_S + 0.01)
            h.tick()
        self.assertEqual(h.transfer.phase, presets.FAILED)
        self.assertEqual(h.sent[1][3], first[3], "a retry repeats the seq")
        self.assertEqual(h.sent[1][1], first[1], "a retry repeats the payload")

    def test_busy_waits_then_retries(self):
        h = Harness()
        h.transfer.start(h.now, PRESET_ID, "P", content())
        h.tick()
        seq = h.last_seq()
        h.feed(ack_frame(seq, codec.ACK_BUSY))
        self.assertTrue(h.transfer.active, "BUSY is not a failure")
        h.advance(presets.BUSY_WAIT_S / 2)
        before = len(h.sent)
        h.tick()
        self.assertEqual(len(h.sent), before, "nothing goes out during the wait")
        h.advance(presets.BUSY_WAIT_S)
        h.tick()
        self.assertEqual(h.sent_types()[-1], proto_v1.MSG_PRESET_BEGIN)

    def test_transfer_reply_zero_max_chunk_is_malformed(self):
        h = Harness()
        h.transfer.start(h.now, PRESET_ID, "P", content())
        h.tick()
        h.feed(frame(proto_v1.MSG_PRESET_TRANSFER, struct.pack("<IH", 3, 0)))
        self.assertEqual(h.transfer.phase, presets.FAILED)


class TestRefusedBeforeTheWire(unittest.TestCase):
    """§26 lists what makes content damaged; none of it may reach the port."""

    def _rejects(self, body: bytes) -> None:
        h = Harness()
        with self.assertRaises(proto_v1.ProtoDecodeError):
            h.transfer.start(h.now, PRESET_ID, "P", body)
        self.assertEqual(h.sent, [], "nothing may be sent for damaged content")

    def test_nan_value_is_refused(self):
        # type 2, len 8, id "a.b", value = NaN
        self._rejects(bytes.fromhex("02080003612e620000c07f"))

    def test_flag_other_than_0_or_1_is_refused(self):
        self._rejects(bytes.fromhex("01060004746f6e6502"))

    def test_empty_id_is_refused(self):
        self._rejects(bytes.fromhex("03010000"))

    def test_record_past_the_end_is_refused(self):
        self._rejects(bytes.fromhex("0109"))

    def test_bad_preset_id_is_refused(self):
        h = Harness()
        with self.assertRaises(ValueError):
            h.transfer.start(h.now, bytes(15), "P", content())
        self.assertEqual(h.sent, [])


class TestReadSide(unittest.TestCase):
    """Paged list and content reads are plain handling, checked directly."""

    def test_list_pages_merge(self):
        first = proto_v1.decode_preset_list(
            struct.pack("<HHHIH", 0, 1, 1, 4096, 16)
            + PRESET_ID + bytes([1]) + b"A"
        )
        self.assertEqual(first.left, 1)
        req = presets.next_list_request(first)
        self.assertEqual(req, proto_v1.encode_get_preset_list(1, 0))

        last = proto_v1.decode_preset_list(
            struct.pack("<HHHIH", 1, 1, 0, 4096, 16)
            + bytes(range(0x20, 0x30)) + bytes([1]) + b"B"
        )
        self.assertIsNone(presets.next_list_request(last), "no request after the last page")

        merged = presets.collect_list_pages([first, last])
        self.assertEqual([p.name for p in merged.presets], ["A", "B"])
        self.assertEqual(merged.items_left, 0)
        self.assertEqual(merged.max_size, 4096)

    def test_content_pieces_tile_the_whole_body(self):
        body = content()
        half = len(body) // 2
        p1 = proto_v1.decode_preset_data(
            PRESET_ID + struct.pack("<II", len(body), 0) + body[:half]
        )
        p2 = proto_v1.decode_preset_data(
            PRESET_ID + struct.pack("<II", len(body), half) + body[half:]
        )
        self.assertEqual(presets.assemble_content([p1, p2]), body)
        self.assertIsNone(presets.next_read_request(p2), "the body is complete")
        self.assertIsNotNone(presets.next_read_request(p1))

    def test_out_of_order_pieces_still_assemble(self):
        body = content()
        cut = 10
        p1 = proto_v1.decode_preset_data(
            PRESET_ID + struct.pack("<II", len(body), 0) + body[:cut]
        )
        p2 = proto_v1.decode_preset_data(
            PRESET_ID + struct.pack("<II", len(body), cut) + body[cut:]
        )
        self.assertEqual(presets.assemble_content([p2, p1]), body)

    def test_a_hole_in_the_body_is_an_error(self):
        body = content()
        p1 = proto_v1.decode_preset_data(
            PRESET_ID + struct.pack("<II", len(body), 0) + body[:5]
        )
        p2 = proto_v1.decode_preset_data(
            PRESET_ID + struct.pack("<II", len(body), 8) + body[8:]
        )
        with self.assertRaises(ValueError):
            presets.assemble_content([p1, p2])

    def test_pieces_of_different_presets_are_an_error(self):
        body = b"\x04\x01\x00\x01"
        p1 = proto_v1.decode_preset_data(
            PRESET_ID + struct.pack("<II", len(body), 0) + body
        )
        p2 = proto_v1.decode_preset_data(
            bytes(16) + struct.pack("<II", len(body), 0) + body
        )
        with self.assertRaises(ValueError):
            presets.assemble_content([p1, p2])


if __name__ == "__main__":
    unittest.main()
