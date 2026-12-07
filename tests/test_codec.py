import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import codec  # noqa: E402


class TestCodec(unittest.TestCase):
    def test_crc16_standard_vector(self):
        self.assertEqual(codec.crc16(b"123456789"), 0x29B1)

    def test_roundtrip_with_slip_escapes(self):
        payload = bytes([0xC0, 0xDB, 0xDC, 0xDD, 0x00, 0xFF])
        raw = codec.encode_frame(codec.MSG_DSP_SET_VOLUME, payload, flags=codec.FLAG_WANT_ACK, seq=42)
        dec = codec.SlipDecoder()
        frames = [f for b in raw if (f := dec.feed(b)) is not None]
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].type, codec.MSG_DSP_SET_VOLUME)
        self.assertEqual(frames[0].flags, codec.FLAG_WANT_ACK)
        self.assertEqual(frames[0].seq, 42)
        self.assertEqual(frames[0].payload, payload)
        self.assertEqual(dec.frames_ok, 1)

    def test_bad_crc_is_dropped_and_counted(self):
        raw = bytearray(codec.encode_frame(codec.MSG_PING, b"", seq=1))
        raw[-2] ^= 0x01  # corrupt CRC byte before trailing END
        dec = codec.SlipDecoder()
        frames = [f for b in raw if (f := dec.feed(b)) is not None]
        self.assertEqual(frames, [])
        self.assertEqual(dec.err_crc, 1)

    def test_bad_escape_does_not_break_next_frame(self):
        bad = bytes([codec.END, codec.MSG_PING, codec.ESC, 0x99, 0x01, codec.END])
        good = codec.encode_frame(codec.MSG_PING, b"", seq=7)
        dec = codec.SlipDecoder()
        frames = [f for b in (bad + good) if (f := dec.feed(b)) is not None]
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].seq, 7)
        self.assertEqual(dec.err_escape, 1)

    def test_dangling_esc_before_end_counts_escape_and_keeps_next_frame(self):
        # Match proto/dfe_proto.c: ESC immediately before END is an escape error
        # for that frame only; esc state must clear so the next good frame survives.
        dangling = bytes([codec.END, codec.MSG_PING, 0x00, 0x01, codec.ESC, codec.END])
        good = codec.encode_frame(codec.MSG_PING, b"", seq=9)
        dec = codec.SlipDecoder()
        frames = [f for b in (dangling + good) if (f := dec.feed(b)) is not None]
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].seq, 9)
        self.assertEqual(dec.err_escape, 1)
        self.assertFalse(dec._esc)
        self.assertFalse(dec._dropping)

    def test_volume_and_meters_unpack(self):
        v = codec.unpack_volume(codec.pack_set_volume(-1400, 0, -3) + b"\x00")
        self.assertEqual(v, {"volume_cdb": -1400, "mute": 0, "balance_db": -3, "owner": 0})

        m_payload = codec.struct.pack("<Hhhhh", codec.STREAM_LEVELS, -600, -32768, -1250, -32768)
        m = codec.unpack_meters(m_payload)
        self.assertEqual(m["out_peak_db"], [-6.0, None])
        self.assertEqual(m["out_rms_db"], [-12.5, None])


if __name__ == "__main__":
    unittest.main()
