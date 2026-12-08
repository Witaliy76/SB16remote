"""Tests for :mod:`proto_v1` — DFE protocol v1.0, READ side.

Every payload in this file is a **hand vector**: the bytes are written out from
the text of ``DFE_proto/docs/PROTOCOL.md`` at commit ``997f688``, field by
field, and never produced by calling an encoder from :mod:`proto_v1`. Where a
vector is long, the helper functions below only concatenate primitives with
``struct.pack`` in the order the section table gives; they know nothing about
the decoders.

HAND VECTORS, TO BE REPLACED/CHECKED BY THE PROTOCOL GOLDEN FRAMES. The golden
frames do not exist yet; when they arrive these vectors should be reconciled
against them, and any disagreement is a bug in one of the two.

A vector marked *max* is built to the documented worst case so the limits of
§8/§9 are exercised, not just a comfortable small frame.
"""

from __future__ import annotations

import pathlib
import struct
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import codec  # noqa: E402
import proto_v1  # noqa: E402
from proto_v1 import (  # noqa: E402
    AckResult,
    ProtoDecodeError,
    decode_ack,
    decode_block_desc,
    decode_caps,
    decode_desc,
    decode_device_info,
    decode_event,
    decode_log,
    decode_meter_desc,
    decode_pong,
    decode_protocol_info,
    decode_state,
    layout_fingerprint,
    meters_fingerprint,
)

# ---- primitive builders (struct.pack only: independent of the decoders) ----


def u8(v):
    return bytes([v])


def u16(v):
    return struct.pack("<H", v)


def u32(v):
    return struct.pack("<I", v)


def f32(v):
    return struct.pack("<f", v)


def tlv(tag, value):
    """One TLV: tag, u8 length, value (§ "Общие правила" / §31)."""
    return bytes([tag, len(value)]) + value


def txt(s):
    return s.encode("utf-8")


# Identity TLVs of §6, reused by CAPS and the first DESC page.
NAME_SB16 = tlv(0x34, txt("SB16"))
CORE_1_0_0 = tlv(0x35, txt("1.0.0"))
FW_0_1_1 = tlv(0x36, txt("0.1.1"))
IDENTITY = NAME_SB16 + CORE_1_0_0 + FW_0_1_1

# Reference chain of §13: mono(mode), tone(ls_gain, hs_gain), out(norm_on).
REF_CHAIN = [
    ("mono", ["mono.mode"]),
    ("tone", ["tone.ls_gain", "tone.hs_gain"]),
    ("out", ["out.norm_on"]),
]


class TestFrameLayerIsReused(unittest.TestCase):
    """§14: the frame layer is not duplicated here, it is taken from :mod:`codec`."""

    def test_reexports_are_the_codec_objects(self):
        self.assertIs(proto_v1.SlipDecoder, codec.SlipDecoder)
        self.assertIs(proto_v1.Frame, codec.Frame)
        self.assertIs(proto_v1.ProtoDecodeError, codec.ProtoDecodeError)
        self.assertIs(proto_v1.crc16, codec.crc16)

    def test_constants_match_the_frame_layer(self):
        self.assertEqual(proto_v1.MAX_PAYLOAD, 520)
        self.assertEqual(proto_v1.MAX_PAYLOAD, codec.MAX_PAYLOAD)
        self.assertEqual((proto_v1.FLAG_WANT_ACK, proto_v1.FLAG_IS_ACK), (0x01, 0x02))

    def test_crc_reference_value(self):
        """§14: CRC-16/CCITT-FALSE of "123456789" is 0x29B1."""
        self.assertEqual(codec.crc16(b"123456789"), 0x29B1)

    def test_a_v1_payload_travels_in_a_v0_frame(self):
        """The v1 payload rides the unchanged envelope: SLIP -> CRC -> header."""
        pong = b"\x03\x00\x01\x01\x00"
        wire = codec.encode_frame(proto_v1.MSG_PONG, pong, flags=0, seq=7)
        self.assertTrue(wire.startswith(b"\xC0"))
        self.assertTrue(wire.endswith(b"\xC0"))

        dec = codec.SlipDecoder()
        frame = None
        for byte in wire:
            got = dec.feed(byte)
            if got is not None:
                frame = got
        self.assertIsNotNone(frame)
        self.assertEqual(frame.type, proto_v1.MSG_PONG)
        self.assertEqual(frame.seq, 7)
        self.assertEqual(frame.payload, pong)
        self.assertEqual(decode_pong(frame.payload).protocol, 3)

    def test_slip_escaping_of_a_payload_byte_c0(self):
        """A payload byte 0xC0 must survive as an escape and come back intact."""
        payload = bytes([0xC0, 0xDB, 0x00])
        wire = codec.encode_frame(proto_v1.MSG_ACK, payload)
        self.assertIn(b"\xDB\xDC", wire)  # 0xC0 escaped
        self.assertIn(b"\xDB\xDD", wire)  # 0xDB escaped
        dec = codec.SlipDecoder()
        out = None
        for byte in wire:
            got = dec.feed(byte)
            if got is not None:
                out = got
        self.assertIsNotNone(out)
        self.assertEqual(out.payload, payload)


class TestPong(unittest.TestCase):
    """§1.2: PONG is 5 bytes, ``u8 protocol | u8 fw_major | u8 fw_minor | u16 fw_build``."""

    # hand vector
    PONG = b"\x03\x00\x01\x01\x00"

    def test_decodes_all_fields(self):
        pong = decode_pong(self.PONG)
        self.assertEqual((pong.protocol, pong.fw_major, pong.fw_minor, pong.fw_build),
                         (3, 0, 1, 1))
        self.assertTrue(pong.is_v1)

    def test_fw_build_is_little_endian(self):
        """build 0x0102 must read as 258, not 513."""
        pong = decode_pong(b"\x03\x01\x02\x02\x01")
        self.assertEqual(pong.fw_build, 258)

    def test_protocol_2_is_not_v1(self):
        """§1.2: only protocol = 3 is v1.0."""
        self.assertFalse(decode_pong(b"\x02\x00\x01\x01\x00").is_v1)

    def test_truncated_is_rejected(self):
        for n in range(0, 5):
            with self.subTest(n=n):
                with self.assertRaises(ProtoDecodeError):
                    decode_pong(self.PONG[:n])

    def test_trailing_byte_is_accepted_and_ignored(self):
        """§31: a response may be longer; the host skips the extra bytes.

        Golden vector ``pong_longer`` is exactly this case.
        """
        pong = decode_pong(self.PONG + b"\x55")
        self.assertEqual((pong.protocol, pong.fw_major, pong.fw_minor, pong.fw_build),
                         (3, 0, 1, 1))

    def test_raises_only_the_shared_error_type(self):
        with self.assertRaises(ValueError):
            decode_pong(b"")


class TestProtocolInfo(unittest.TestCase):
    """§1.3: 21 bytes, offsets 0..20."""

    # hand vector, built by offsets from the §1.3 table
    INFO = (
        u8(1)          # 0  major
        + u8(0)        # 1  minor
        + u8(0)        # 2  patch
        + u8(0)        # 3  min_compatible_minor
        + u16(520)     # 4  max_payload
        + u8(2)        # 6  max_inflight
        + u16(1)       # 7  transport_bits (UART)
        + u32(0x08)    # 9  protocol_feature_bits (STATE_REVISION)
        + u32(0x11223344)  # 13 session_id
        + u32(1)       # 17 state_revision
    )

    def test_vector_is_21_bytes(self):
        self.assertEqual(len(self.INFO), 21)

    def test_decodes_every_field(self):
        info = decode_protocol_info(self.INFO)
        self.assertEqual(info.major, 1)
        self.assertEqual(info.minor, 0)
        self.assertEqual(info.patch, 0)
        self.assertEqual(info.min_compatible_minor, 0)
        self.assertEqual(info.max_payload, 520)
        self.assertEqual(info.max_inflight, 2)
        self.assertEqual(info.transport_bits, 1)
        self.assertEqual(info.protocol_feature_bits, 0x08)
        self.assertEqual(info.session_id, 0x11223344)
        self.assertEqual(info.state_revision, 1)
        self.assertTrue(info.is_v1)

    def test_feature_bit_state_revision(self):
        """§1.3: bit 3 is STATE_REVISION and is mandatory at the base level."""
        info = decode_protocol_info(self.INFO)
        self.assertTrue(info.has(proto_v1.PROTO_FEAT_STATE_REVISION))
        self.assertFalse(info.has(proto_v1.PROTO_FEAT_SESSION))

    def test_session_id_is_not_byte_swapped(self):
        """LE decoding: 44 33 22 11 must be 0x11223344."""
        self.assertEqual(self.INFO[13:17], b"\x44\x33\x22\x11")

    def test_truncated_is_rejected(self):
        for n in (0, 4, 20):
            with self.subTest(n=n):
                with self.assertRaises(ProtoDecodeError):
                    decode_protocol_info(self.INFO[:n])

    def test_trailing_bytes_are_accepted_and_ignored(self):
        """§31: a longer PROTOCOL_INFO is read up to the known fields.

        Golden vector ``protocol_info_longer`` is exactly this case.
        """
        info = decode_protocol_info(self.INFO + b"\x01\x02")
        self.assertEqual(info.major, 1)
        self.assertEqual(info.state_revision, 1)


class TestDeviceInfo(unittest.TestCase):
    """§1.4: 24 fixed bytes then TLV; NAME and FW_VERSION are mandatory."""

    DEVICE_ID = bytes(range(16))

    # hand vector
    BASE = (
        DEVICE_ID          # 0  device_id, 16 bytes
        + u32(0x0000002A)  # 16 boot_id
        + u8(1)            # 20 device_class: DSP module in the audio path
        + u8(4)            # 21 max_sessions
        + u8(2)            # 22 active_sessions
        + u8(0)            # 23 flags, reserved
    )

    def test_vector_fixed_part_is_24_bytes(self):
        self.assertEqual(len(self.BASE), 24)

    def test_required_tlvs_only(self):
        info = decode_device_info(self.BASE + NAME_SB16 + FW_0_1_1)
        self.assertEqual(info.device_id, self.DEVICE_ID)
        self.assertEqual(info.boot_id, 0x2A)
        self.assertEqual(info.device_class, 1)
        self.assertEqual(info.max_sessions, 4)
        self.assertEqual(info.active_sessions, 2)
        self.assertEqual(info.flags, 0)
        self.assertEqual(info.name, "SB16")
        self.assertEqual(info.fw_version, "0.1.1")
        self.assertEqual((info.model, info.hw_version, info.manufacturer, info.serial_number),
                         ("", "", "", ""))

    def test_optional_tlvs_use_their_own_tags_in_this_message(self):
        """§1.4: 0x38 MODEL, 0x39 HW_VERSION, 0x3A MANUFACTURER, 0x3B SERIAL.

        These bytes mean something else in DSP_DESC (§8), so this checks that the
        tags are read per message and not globally.
        """
        payload = self.BASE + NAME_SB16 + FW_0_1_1 + tlv(0x38, txt("SB16-M1")) \
            + tlv(0x39, txt("rev.B")) + tlv(0x3A, txt("Witaliy")) + tlv(0x3B, txt("SN-0001"))
        info = decode_device_info(payload)
        self.assertEqual(info.model, "SB16-M1")
        self.assertEqual(info.hw_version, "rev.B")
        self.assertEqual(info.manufacturer, "Witaliy")
        self.assertEqual(info.serial_number, "SN-0001")

    def test_unknown_tlv_is_skipped(self):
        """§31: unknown TLVs in responses are skipped."""
        payload = self.BASE + tlv(0x7E, b"\x01\x02\x03") + NAME_SB16 + FW_0_1_1
        self.assertEqual(decode_device_info(payload).name, "SB16")

    def test_trailing_extra_bytes_accepted(self):
        """§31: NAME/FW_VERSION bound the known fields; extra TLVs are skipped."""
        payload = self.BASE + NAME_SB16 + FW_0_1_1 + tlv(0x7F, b"\xAA" * 10)
        self.assertEqual(decode_device_info(payload).fw_version, "0.1.1")

    def test_missing_name_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_device_info(self.BASE + FW_0_1_1)

    def test_missing_fw_version_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_device_info(self.BASE + NAME_SB16)

    def test_truncated_fixed_part_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_device_info(self.BASE[:23] + NAME_SB16 + FW_0_1_1)

    def test_tlv_past_the_end_rejects_the_whole_frame(self):
        """A TLV length that leaves the frame is a damaged frame (§31)."""
        broken = self.BASE + bytes([0x34, 200]) + b"SB16"
        with self.assertRaises(ProtoDecodeError):
            decode_device_info(broken)

    def test_over_long_name_rejected(self):
        """§1.4: NAME is 1..31 bytes; 32 is a firmware defect."""
        with self.assertRaises(ProtoDecodeError):
            decode_device_info(self.BASE + tlv(0x34, b"N" * 32) + FW_0_1_1)

    def test_empty_name_rejected(self):
        """§1.4: NAME is 1..31, so zero length is not a valid NAME."""
        with self.assertRaises(ProtoDecodeError):
            decode_device_info(self.BASE + tlv(0x34, b"") + FW_0_1_1)

    def test_invalid_utf8_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_device_info(self.BASE + tlv(0x34, b"\xFF\xFE") + FW_0_1_1)


class TestCaps(unittest.TestCase):
    """§6: 18 fixed bytes then NAME/CORE_VERSION/FW_VERSION, all mandatory."""

    # hand vector, bytes written out explicitly
    CAPS = (
        b"\x03"              # 0  dsp_proto_version = 3
        b"\xD4\xB3\x95\x00"  # 1  layout_fp = 0x0095B3D4 (the §13 reference chain)
        b"\x86\x00"          # 5  param_count = 134
        b"\x04\x00"          # 7  slot_count = 4
        b"\x6B\x00\x80\x00"  # 9  feature_bits: 0,1,3,5,6,23 -> 0x0080006B
        b"\x80\xBB\x00\x00"  # 13 max_rate_hz = 48000
        b"\x03"              # 17 slot_bits_mask: 16 and 32 bit
    )

    def test_vector_is_18_bytes(self):
        self.assertEqual(len(self.CAPS), 18)

    def test_decodes_every_field(self):
        caps = decode_caps(self.CAPS + IDENTITY)
        self.assertEqual(caps.dsp_proto_version, 3)
        self.assertEqual(caps.layout_fp, 0x0095B3D4)
        self.assertEqual(caps.param_count, 134)
        self.assertEqual(caps.slot_count, 4)
        self.assertEqual(caps.max_rate_hz, 48000)
        self.assertEqual(caps.slot_bits_mask, 0x03)
        self.assertEqual(caps.name, "SB16")
        self.assertEqual(caps.core_version, "1.0.0")
        self.assertEqual(caps.fw_version, "0.1.1")
        self.assertTrue(caps.is_v1)

    def test_feature_bits_are_looked_up_not_the_version(self):
        """§6.1: capability comes from bits; the version number alone proves nothing."""
        caps = decode_caps(self.CAPS + IDENTITY)
        self.assertTrue(caps.has(proto_v1.FEAT_EQ_CURVE))
        self.assertTrue(caps.has(proto_v1.FEAT_STATE))
        self.assertTrue(caps.has(proto_v1.FEAT_METER_DESC))
        self.assertFalse(caps.has(1 << 21))  # bit 21 FORMAT: not set in this vector

    def test_all_three_tlvs_are_mandatory(self):
        """§6: each of the three is required in every CAPS."""
        for drop, name in ((NAME_SB16, "NAME"),
                           (CORE_1_0_0, "CORE_VERSION"),
                           (FW_0_1_1, "FW_VERSION")):
            with self.subTest(missing=name):
                payload = self.CAPS + IDENTITY.replace(drop, b"")
                with self.assertRaises(ProtoDecodeError):
                    decode_caps(payload)

    def test_no_tlvs_at_all_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_caps(self.CAPS)

    def test_unknown_tlv_skipped(self):
        payload = self.CAPS + tlv(0x55, b"\x00\x01") + IDENTITY
        self.assertEqual(decode_caps(payload).name, "SB16")

    def test_trailing_extra_bytes_accepted(self):
        payload = self.CAPS + IDENTITY + tlv(0x60, b"\xAA" * 20)
        self.assertEqual(decode_caps(payload).fw_version, "0.1.1")

    def test_truncated_fixed_part_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_caps(self.CAPS[:17] + IDENTITY)

    def test_tlv_length_past_the_end_rejects_the_frame(self):
        broken = self.CAPS + bytes([0x34, 0xFF]) + b"SB"
        with self.assertRaises(ProtoDecodeError):
            decode_caps(broken)

    def test_half_a_tlv_header_rejects_the_frame(self):
        """A lone tag byte with no length byte is a damaged frame, not an end."""
        with self.assertRaises(ProtoDecodeError):
            decode_caps(self.CAPS + NAME_SB16 + CORE_1_0_0 + FW_0_1_1 + b"\x60")

    def test_over_long_core_version_rejected(self):
        """§6: CORE_VERSION is 1..23 bytes."""
        payload = self.CAPS + NAME_SB16 + tlv(0x35, b"1" * 24) + FW_0_1_1
        with self.assertRaises(ProtoDecodeError):
            decode_caps(payload)

    def test_utf8_name_decoded(self):
        payload = self.CAPS + tlv(0x34, txt("Пульт СБ16")) + CORE_1_0_0 + FW_0_1_1
        self.assertEqual(decode_caps(payload).name, "Пульт СБ16")


class TestBlockDesc(unittest.TestCase):
    """§7: 14-byte header, then slot records with name_len / type_len / tlv_len."""

    HEADER = (
        u16(0)          # first_index
        + u16(2)        # count
        + u16(0)        # slots_left
        + u32(0x0095B3D4)  # layout_fp
        + u32(5)        # state_revision
    )

    # hand vector: slot 0 "tone"/"dfe.eq" block, enabled+persisted; slot 3 "out"
    REC_TONE = (
        u16(0)
        + b"\x2F"                 # flags: IS_BLOCK|PRESENT|ENABLED|CAN_DISABLE|PERSISTED
        + bytes([4]) + b"tone"
        + bytes([6]) + b"dfe.eq"
        + b"\x00"                 # tlv_len = 0 in v1.0
    )
    REC_OUT = (
        u16(3)
        + b"\x02"                 # flags: PRESENT only — §5: out is not a block
        + bytes([3]) + b"out"
        + bytes([3]) + b"out"
        + b"\x00"
    )

    def test_header_is_14_bytes(self):
        self.assertEqual(len(self.HEADER), 14)

    def test_decodes_header_and_records(self):
        frame = decode_block_desc(self.HEADER + self.REC_TONE + self.REC_OUT)
        self.assertEqual(frame.first_index, 0)
        self.assertEqual(frame.count, 2)
        self.assertEqual(frame.slots_left, 0)
        self.assertEqual(frame.layout_fp, 0x0095B3D4)
        self.assertEqual(frame.state_revision, 5)
        self.assertEqual([r.slot for r in frame.records], [0, 3])
        self.assertEqual([r.name for r in frame.records], ["tone", "out"])
        self.assertEqual([r.type_id for r in frame.records], ["dfe.eq", "out"])

    def test_flags_bits_0_to_5(self):
        """§7: IS_BLOCK 0, PRESENT 1, ENABLED 2, CAN_DISABLE 3, AUTO_OFF 4, PERSISTED 5."""
        tone, out = decode_block_desc(self.HEADER + self.REC_TONE + self.REC_OUT).records
        self.assertTrue(tone.is_block)
        self.assertTrue(tone.is_present)
        self.assertTrue(tone.is_enabled)
        self.assertTrue(tone.can_disable)
        self.assertFalse(tone.auto_off)
        self.assertTrue(tone.persisted)
        self.assertTrue(tone.is_running)
        self.assertFalse(out.is_block)      # §5: out is not a block
        self.assertFalse(out.is_enabled)    # §5: out is not switched off either
        self.assertFalse(out.can_disable)   # §7: limiter and out have CAN_DISABLE = 0

    def test_reserved_flag_bits_rejected(self):
        """§7: bits 6-7 are reserved and must be 0."""
        bad = u16(0) + b"\xC1" + bytes([4]) + b"tone" + bytes([6]) + b"dfe.eq" + b"\x00"
        with self.assertRaises(ProtoDecodeError):
            decode_block_desc(self.HEADER + bad)

    def test_record_tlvs_are_read_from_tlv_len(self):
        """§7: tlv_len is the extension slot; unknown TLVs inside it are skipped."""
        rec = (u16(1) + b"\x2E" + bytes([4]) + b"mono" + bytes([6]) + b"dfe.eq"
               + b"\x03" + tlv(0x70, b"\xAA"))
        frame = decode_block_desc(u16(0) + u16(1) + u16(0) + u32(0) + u32(1) + rec)
        self.assertEqual(frame.records[0].extra_tlvs, ((0x70, b"\xAA"),))

    def test_name_len_past_the_end_rejects_the_frame(self):
        """A name_len that leaves the frame is a firmware defect: whole frame out."""
        bad = u16(0) + b"\x2E" + bytes([31]) + b"tone" + bytes([6]) + b"dfe.eq" + b"\x00"
        with self.assertRaises(ProtoDecodeError):
            decode_block_desc(u16(0) + u16(1) + u16(0) + u32(0) + u32(1) + bad)

    def test_tlv_len_past_the_end_rejects_the_frame(self):
        rec = u16(0) + b"\x2E" + bytes([4]) + b"tone" + bytes([6]) + b"dfe.eq" + b"\x20"
        with self.assertRaises(ProtoDecodeError):
            decode_block_desc(u16(0) + u16(1) + u16(0) + u32(0) + u32(1) + rec)

    def test_record_that_does_not_fit_rejects_the_frame(self):
        """count = 2 but only one record present: the second cannot fit."""
        with self.assertRaises(ProtoDecodeError):
            decode_block_desc(self.HEADER + self.REC_TONE)

    def test_truncated_header_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_block_desc(self.HEADER[:13] + self.REC_TONE)

    def test_trailing_extra_bytes_accepted(self):
        """§31: count bounds the records, so a longer frame is skipped."""
        frame = decode_block_desc(self.HEADER + self.REC_TONE + self.REC_OUT + b"\xDE\xAD")
        self.assertEqual(frame.count, 2)

    def test_zero_name_len_rejected(self):
        bad = u16(0) + b"\x2E" + b"\x00" + bytes([6]) + b"dfe.eq" + b"\x00"
        with self.assertRaises(ProtoDecodeError):
            decode_block_desc(u16(0) + u16(1) + u16(0) + u32(0) + u32(1) + bad)

    def test_zero_type_len_rejected(self):
        bad = u16(0) + b"\x2E" + bytes([4]) + b"tone" + b"\x00" + b"\x00"
        with self.assertRaises(ProtoDecodeError):
            decode_block_desc(u16(0) + u16(1) + u16(0) + u32(0) + u32(1) + bad)


class TestMeterDesc(unittest.TestCase):
    """§19: 10-byte header, records with id_len / unit_len / tlv_len."""

    HEADER = u16(0) + u16(2) + u16(0) + u32(0x54A641E2)

    REC_LEVEL = (
        u16(0)                      # index
        + u16(0)                    # slot
        + b"\x01"                   # kind LEVEL
        + b"\x00"                   # value_type f32
        + f32(-60.0) + f32(0.0)
        + bytes([12]) + b"out.peak_out"
        + bytes([2]) + b"dB"
        + b"\x00"
    )
    REC_COUNTER = (
        u16(1)
        + u16(1)
        + b"\x04"                   # kind COUNTER
        + b"\x01"                   # value_type u32
        + f32(0.0) + f32(4294967295.0)
        + bytes([14]) + b"limiter.clips_"
        + bytes([0])                # unit_len 0 is allowed here (0..15)
        + b"\x00"
    )

    def test_header_is_10_bytes(self):
        self.assertEqual(len(self.HEADER), 10)

    def test_decodes_records(self):
        frame = decode_meter_desc(self.HEADER + self.REC_LEVEL + self.REC_COUNTER)
        self.assertEqual(frame.first_index, 0)
        self.assertEqual(frame.count, 2)
        self.assertEqual(frame.meters_left, 0)
        self.assertEqual(frame.meters_fp, 0x54A641E2)
        level, counter = frame.records
        self.assertEqual(level.meter_id, "out.peak_out")
        self.assertEqual(level.kind, proto_v1.METER_KIND_LEVEL)
        self.assertEqual(level.value_type, proto_v1.METER_VALUE_F32)
        self.assertEqual(level.unit, "dB")
        self.assertAlmostEqual(level.min, -60.0, places=4)
        self.assertEqual(counter.meter_id, "limiter.clips_")
        self.assertEqual(counter.value_type, proto_v1.METER_VALUE_U32)
        self.assertEqual(counter.unit, "")

    def test_unknown_kind_reads_as_common(self):
        """§19: an unknown kind is treated as common (0) by the host."""
        rec = (u16(0) + u16(0) + b"\x09" + b"\x00" + f32(0.0) + f32(1.0)
               + bytes([4]) + b"s.x_" + b"\x00" + b"\x00")
        got = decode_meter_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec).records[0]
        self.assertEqual(got.kind, 9)
        self.assertEqual(got.kind_known, proto_v1.METER_KIND_COMMON)

    def test_bad_value_type_rejected(self):
        """§19: value_type is 0 (f32) or 1 (u32)."""
        rec = (u16(0) + u16(0) + b"\x01" + b"\x02" + f32(0.0) + f32(1.0)
               + bytes([4]) + b"s.x_" + b"\x00" + b"\x00")
        with self.assertRaises(ProtoDecodeError):
            decode_meter_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec)

    def test_unit_len_above_15_rejected(self):
        rec = (u16(0) + u16(0) + b"\x01" + b"\x00" + f32(0.0) + f32(1.0)
               + bytes([4]) + b"s.x_" + bytes([16]) + b"u" * 16 + b"\x00")
        with self.assertRaises(ProtoDecodeError):
            decode_meter_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec)

    def test_id_len_past_the_end_rejects_the_frame(self):
        rec = (u16(0) + u16(0) + b"\x01" + b"\x00" + f32(0.0) + f32(1.0)
               + bytes([63]) + b"short")
        with self.assertRaises(ProtoDecodeError):
            decode_meter_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec)

    def test_tlv_len_past_the_end_rejects_the_frame(self):
        rec = (u16(0) + u16(0) + b"\x01" + b"\x00" + f32(0.0) + f32(1.0)
               + bytes([4]) + b"s.x_" + b"\x00" + b"\x10")
        with self.assertRaises(ProtoDecodeError):
            decode_meter_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec)

    def test_truncated_header_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_meter_desc(self.HEADER[:9] + self.REC_LEVEL)

    def test_trailing_extra_bytes_accepted(self):
        frame = decode_meter_desc(self.HEADER + self.REC_LEVEL + self.REC_COUNTER + b"\x00\x00")
        self.assertEqual(frame.count, 2)


class TestDesc(unittest.TestCase):
    """§8: 10-byte header, self-delimiting records, identity TLVs on the first page."""

    HEADER = u16(0) + u16(1) + u16(0) + u32(0x0095B3D4)

    # hand vector: one FLOAT record, no record TLVs (29 fixed + id 12 = 42 bytes)
    REC_FLOAT = (
        u16(0)                # index
        + u16(1)              # slot
        + b"\x00"             # type FLOAT
        + b"\x00"             # scale LIN
        + b"\x00"             # flags
        + b"\x04"             # value_size 4
        + f32(-60.0) + f32(0.0) + f32(-18.0) + f32(0.5) + f32(20.0)
        + bytes([12]) + b"tone.ls_gain"
        + bytes([0])          # tlv_len 0 for the bare record
    )
    REC_FLOAT_HEAD = 29  # §8 fixed part, including the id_len byte
    REC_FLOAT_TLVS = tlv(0x37, txt("Низкая полка")) + tlv(0x3A, txt("дБ"))

    def test_header_is_10_bytes(self):
        self.assertEqual(len(self.HEADER), 10)

    def test_record_fixed_part_is_29_bytes(self):
        """§8: fixed part before the id body is 29 bytes, id_len included."""
        self.assertEqual(len(self.REC_FLOAT[:self.REC_FLOAT_HEAD]), 29)

    def test_decodes_a_float_record_with_identity(self):
        payload = (u16(0) + u16(1) + u16(0) + u32(0x0095B3D4)
                   + self.REC_FLOAT[:-1] + bytes([len(self.REC_FLOAT_TLVS)]) + self.REC_FLOAT_TLVS
                   + IDENTITY)
        frame = decode_desc(payload)
        self.assertEqual(frame.first_index, 0)
        self.assertEqual(frame.count, 1)
        self.assertEqual(frame.params_left, 0)
        self.assertEqual(frame.layout_fp, 0x0095B3D4)
        self.assertEqual(frame.name, "SB16")
        self.assertEqual(frame.core_version, "1.0.0")
        self.assertEqual(frame.fw_version, "0.1.1")
        rec = frame.records[0]
        self.assertEqual(rec.param_id, "tone.ls_gain")
        self.assertEqual(rec.type, proto_v1.PARAM_TYPE_FLOAT)
        self.assertEqual(rec.scale, proto_v1.PARAM_SCALE_LIN)
        self.assertEqual(rec.label, "Низкая полка")
        self.assertEqual(rec.unit, "дБ")
        self.assertAlmostEqual(rec.min, -60.0, places=4)
        self.assertAlmostEqual(rec.default, -18.0, places=4)
        self.assertAlmostEqual(rec.step, 0.5, places=4)
        self.assertAlmostEqual(rec.smooth_ms, 20.0, places=4)

    def test_all_optional_record_tlvs(self):
        """§8: LABEL, ENUM_ITEMS, GROUP, UNIT, UI_HINT, PRECISION."""
        enum_val = u8(3) + bytes([4]) + b"auto" + bytes([6]) + b"speech" + bytes([5]) + b"music"
        rec_tlvs = (tlv(0x37, txt("Режим")) + tlv(0x38, enum_val) + tlv(0x39, txt("Основные"))
                    + tlv(0x3A, txt("дБ")) + tlv(0x3C, b"\x04\x00") + tlv(0x3D, b"\x02"))
        rec = (u16(0) + u16(0) + b"\x03" + b"\x00" + b"\x00" + b"\x04"
               + f32(0.0) + f32(3.0) + f32(0.0) + f32(1.0) + f32(0.0)
               + bytes([9]) + b"agc2.mode" + bytes([len(rec_tlvs)]) + rec_tlvs)
        payload = u16(0) + u16(1) + u16(0) + u32(0) + rec + IDENTITY
        got = decode_desc(payload).records[0]
        self.assertEqual(got.label, "Режим")
        self.assertEqual(got.enum_items, ("auto", "speech", "music"))
        self.assertEqual(got.group, "Основные")
        self.assertEqual(got.unit, "дБ")
        self.assertEqual(got.ui_widget, proto_v1.UI_WIDGET_SELECT)
        self.assertEqual(got.ui_flags, 0)
        self.assertEqual(got.precision, 2)
        self.assertEqual(got.type_name, "ENUM")

    def test_enum_without_enum_items_rejected(self):
        """§8: ENUM_ITEMS is mandatory for ENUM."""
        rec = (u16(0) + u16(1) + b"\x03" + b"\x00" + b"\x00" + b"\x04"
               + f32(0.0) + f32(1.0) + f32(0.0) + f32(0.0) + f32(0.0)
               + bytes([4]) + b"a.mo" + b"\x00")
        with self.assertRaises(ProtoDecodeError):
            decode_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec + IDENTITY)

    def test_enum_items_on_a_non_enum_record_rejected(self):
        """A FLOAT record carrying ENUM_ITEMS contradicts §8; strict reading: reject."""
        rec_tlvs = tlv(0x38, u8(1) + bytes([1]) + b"x")
        rec = (u16(0) + u16(1) + b"\x00" + b"\x00" + b"\x00" + b"\x04"
               + f32(0.0) + f32(1.0) + f32(0.0) + f32(0.0) + f32(0.0)
               + bytes([4]) + b"a.mo" + bytes([len(rec_tlvs)]) + rec_tlvs)
        with self.assertRaises(ProtoDecodeError):
            decode_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec + IDENTITY)

    def test_tlv_len_past_the_end_rejects_the_whole_frame(self):
        """§8: tlv_len outside the frame → the whole frame is dropped."""
        rec = (u16(0) + u16(1) + b"\x00" + b"\x00" + b"\x00" + b"\x04"
               + f32(0.0) + f32(1.0) + f32(0.0) + f32(0.0) + f32(0.0)
               + bytes([4]) + b"a.mo" + b"\x40")
        with self.assertRaises(ProtoDecodeError):
            decode_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec + IDENTITY)

    def test_id_len_past_the_end_rejects_the_frame(self):
        rec = (u16(0) + u16(1) + b"\x00" + b"\x00" + b"\x00" + b"\x04"
               + f32(0.0) + f32(1.0) + f32(0.0) + f32(0.0) + f32(0.0)
               + bytes([63]) + b"a.mo")
        with self.assertRaises(ProtoDecodeError):
            decode_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec + IDENTITY)

    def test_record_that_does_not_fit_rejects_the_frame(self):
        """count = 2, only one record present: the second is a firmware defect."""
        payload = u16(0) + u16(2) + u16(0) + u32(0) + self.REC_FLOAT + IDENTITY
        with self.assertRaises(ProtoDecodeError):
            decode_desc(payload)

    def test_bad_type_rejected(self):
        rec = (u16(0) + u16(1) + b"\x04" + b"\x00" + b"\x00" + b"\x04"
               + f32(0.0) + f32(1.0) + f32(0.0) + f32(0.0) + f32(0.0)
               + bytes([4]) + b"a.mo" + b"\x00")
        with self.assertRaises(ProtoDecodeError):
            decode_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec + IDENTITY)

    def test_bad_scale_rejected(self):
        rec = (u16(0) + u16(1) + b"\x00" + b"\x02" + b"\x00" + b"\x04"
               + f32(0.0) + f32(1.0) + f32(0.0) + f32(0.0) + f32(0.0)
               + bytes([4]) + b"a.mo" + b"\x00")
        with self.assertRaises(ProtoDecodeError):
            decode_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec + IDENTITY)

    def test_value_size_other_than_4_rejected(self):
        rec = (u16(0) + u16(1) + b"\x00" + b"\x00" + b"\x00" + b"\x02"
               + f32(0.0) + f32(1.0) + f32(0.0) + f32(0.0) + f32(0.0)
               + bytes([4]) + b"a.mo" + b"\x00")
        with self.assertRaises(ProtoDecodeError):
            decode_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec + IDENTITY)

    def test_reserved_param_flag_bits_rejected(self):
        """§8: flags bits 6-7 are reserved (0)."""
        rec = (u16(0) + u16(1) + b"\x00" + b"\x00" + b"\x40" + b"\x04"
               + f32(0.0) + f32(1.0) + f32(0.0) + f32(0.0) + f32(0.0)
               + bytes([4]) + b"a.mo" + b"\x00")
        with self.assertRaises(ProtoDecodeError):
            decode_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec + IDENTITY)

    def test_first_page_without_identity_tlvs_rejected(self):
        payload = u16(0) + u16(1) + u16(0) + u32(0) + self.REC_FLOAT
        with self.assertRaises(ProtoDecodeError):
            decode_desc(payload)

    def test_later_page_has_no_identity_block(self):
        rec = self.REC_FLOAT.replace(u16(0) + u16(1), u16(1) + u16(1), 1)
        frame = decode_desc(u16(1) + u16(1) + u16(0) + u32(0) + rec)
        self.assertEqual(frame.first_index, 1)
        self.assertEqual(frame.name, "")

    def test_later_page_trailing_bytes_are_skipped(self):
        """§31: a longer frame is skipped at the end; a later page carries no identity.

        This reading treats the pages after the first as bounded by `count` and
        the record lengths alone; see the report for the alternative.
        """
        rec = self.REC_FLOAT.replace(u16(0) + u16(1), u16(1) + u16(1), 1)
        frame = decode_desc(u16(1) + u16(1) + u16(0) + u32(0) + rec + IDENTITY)
        self.assertEqual(frame.first_index, 1)
        self.assertEqual(frame.name, "")

    def test_truncated_header_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_desc(self.HEADER[:9] + self.REC_FLOAT + IDENTITY)

    def test_trailing_extra_bytes_accepted(self):
        """§31: count and record lengths bound the records; extra bytes are skipped."""
        payload = (u16(0) + u16(1) + u16(0) + u32(0) + self.REC_FLOAT
                   + IDENTITY + tlv(0x77, b"\xAA\xBB"))
        self.assertEqual(decode_desc(payload).count, 1)

    def test_maximum_record_is_321_bytes(self):
        """§8 *max*: the worst legal record is 321 bytes and must decode.

        fixed 29 + id 63 + tlv_len 1 + TLVs 228
        (LABEL 33, ENUM_ITEMS 130, GROUP 41, UNIT 17, UI_HINT 4, PRECISION 3).
        """
        items = b""
        for _ in range(15):
            items += bytes([7]) + b"item007"          # 8 bytes each -> 120
        items += bytes([6]) + b"item06"               # 7 bytes        -> 127
        enum_value = bytes([16]) + items              # n + 127 = 128
        self.assertEqual(len(enum_value), 128)

        rec_tlvs = (tlv(0x37, b"L" * 31) + tlv(0x38, enum_value) + tlv(0x39, b"G" * 39)
                    + tlv(0x3A, b"U" * 15) + tlv(0x3C, b"\x01\x00") + tlv(0x3D, b"\x06"))
        self.assertEqual(len(rec_tlvs), 228)

        rec = (u16(0) + u16(0) + b"\x03" + b"\x00" + b"\x00" + b"\x04"
               + f32(0.0) + f32(1.0) + f32(0.0) + f32(0.0) + f32(0.0)
               + bytes([63]) + b"p" * 63 + bytes([len(rec_tlvs)]) + rec_tlvs)
        self.assertEqual(len(rec), proto_v1.DESC_RECORD_MAX)
        self.assertEqual(len(rec), 321)

        payload = u16(0) + u16(1) + u16(0) + u32(0) + rec + IDENTITY
        self.assertLessEqual(len(payload), proto_v1.MAX_PAYLOAD)
        got = decode_desc(payload).records[0]
        self.assertEqual(len(got.param_id), 63)
        self.assertEqual(len(got.label), 31)
        self.assertEqual(len(got.enum_items), 16)
        self.assertEqual(len(got.group), 39)
        self.assertEqual(len(got.unit), 15)
        self.assertEqual(got.precision, 6)

    def test_enum_items_over_16_rejected(self):
        """§8: n <= 16."""
        value = bytes([17]) + b"".join(bytes([1]) + b"x" for _ in range(17))
        rec = (u16(0) + u16(0) + b"\x03" + b"\x00" + b"\x00" + b"\x04"
               + f32(0.0) + f32(1.0) + f32(0.0) + f32(0.0) + f32(0.0)
               + bytes([4]) + b"a.mo" + b"\x05" + tlv(0x38, value)[1:])
        with self.assertRaises(ProtoDecodeError):
            decode_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec + IDENTITY)

    def test_ui_hint_wrong_size_rejected(self):
        rec_tlvs = tlv(0x3C, b"\x01")
        rec = (u16(0) + u16(1) + b"\x00" + b"\x00" + b"\x00" + b"\x04"
               + f32(0.0) + f32(1.0) + f32(0.0) + f32(0.0) + f32(0.0)
               + bytes([4]) + b"a.mo" + bytes([len(rec_tlvs)]) + rec_tlvs)
        with self.assertRaises(ProtoDecodeError):
            decode_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec + IDENTITY)

    def test_precision_above_6_rejected(self):
        """§8: PRECISION is 0..6."""
        rec_tlvs = tlv(0x3D, b"\x07")
        rec = (u16(0) + u16(1) + b"\x00" + b"\x00" + b"\x00" + b"\x04"
               + f32(0.0) + f32(1.0) + f32(0.0) + f32(0.0) + f32(0.0)
               + bytes([4]) + b"a.mo" + bytes([len(rec_tlvs)]) + rec_tlvs)
        with self.assertRaises(ProtoDecodeError):
            decode_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec + IDENTITY)

    def test_unknown_record_tlv_skipped(self):
        rec_tlvs = tlv(0x55, b"\x01\x02")
        rec = (u16(0) + u16(1) + b"\x00" + b"\x00" + b"\x00" + b"\x04"
               + f32(0.0) + f32(1.0) + f32(0.0) + f32(0.0) + f32(0.0)
               + bytes([4]) + b"a.mo" + bytes([len(rec_tlvs)]) + rec_tlvs)
        got = decode_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec + IDENTITY).records[0]
        self.assertEqual((got.label, got.unit), ("", ""))

    def test_flag_helpers(self):
        rec = (u16(0) + u16(1) + b"\x00" + b"\x00" + b"\x28" + b"\x04"
               + f32(0.0) + f32(1.0) + f32(0.0) + f32(0.0) + f32(0.0)
               + bytes([4]) + b"a.mo" + b"\x00")
        got = decode_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec + IDENTITY).records[0]
        self.assertTrue(got.is_hidden)
        self.assertTrue(got.is_auto_capable)
        self.assertFalse(got.is_advanced)
        self.assertFalse(got.is_read_only)


class TestState(unittest.TestCase):
    """§9: 14-byte header with state_revision, then count x f32."""

    HEADER = u16(0) + u16(3) + u16(0) + u32(0x0095B3D4) + u32(7)

    def test_header_is_14_bytes(self):
        self.assertEqual(len(self.HEADER), 14)

    def test_decodes_values_in_order(self):
        payload = self.HEADER + f32(-18.0) + f32(0.5) + f32(1.0)
        frame = decode_state(payload)
        self.assertEqual(frame.first_index, 0)
        self.assertEqual(frame.count, 3)
        self.assertEqual(frame.params_left, 0)
        self.assertEqual(frame.layout_fp, 0x0095B3D4)
        self.assertEqual(frame.state_revision, 7)
        self.assertEqual(len(frame.values), 3)
        self.assertAlmostEqual(frame.values[0], -18.0, places=4)
        self.assertAlmostEqual(frame.values[1], 0.5, places=4)
        self.assertAlmostEqual(frame.values[2], 1.0, places=4)

    def test_nan_survives_as_nan(self):
        """§20 uses NaN for "no data"; STATE itself must not mangle a bit pattern."""
        payload = self.HEADER.replace(u16(3), u16(1)) + b"\x00\x00\xC0\x7F"
        value = decode_state(payload).values[0]
        self.assertNotEqual(value, value)  # NaN

    def test_count_beyond_the_frame_rejected(self):
        payload = self.HEADER + f32(1.0)  # says 3, carries 1
        with self.assertRaises(ProtoDecodeError):
            decode_state(payload)

    def test_count_above_126_rejected(self):
        """§9: no more than 126 values fit one frame."""
        header = u16(0) + u16(127) + u16(0) + u32(0) + u32(1)
        with self.assertRaises(ProtoDecodeError):
            decode_state(header + b"\x00" * (127 * 4))

    def test_126_values_fit(self):
        header = u16(0) + u16(126) + u16(1) + u32(0) + u32(1)
        frame = decode_state(header + f32(0.0) * 126)
        self.assertEqual(len(frame.values), 126)
        self.assertEqual(frame.params_left, 1)

    def test_trailing_extra_bytes_accepted(self):
        payload = self.HEADER.replace(u16(3), u16(1)) + f32(1.0) + b"\x00\x00"
        self.assertEqual(decode_state(payload).values[0], 1.0)

    def test_truncated_header_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_state(self.HEADER[:13] + f32(1.0))

    def test_empty_count_with_identity_header(self):
        frame = decode_state(u16(0) + u16(0) + u16(0) + u32(0) + u32(1))
        self.assertEqual(frame.values, ())


class TestAck(unittest.TestCase):
    """§15: ``u8 seq | u8 result | TLV``, IS_ACK flag, codes 0..11."""

    def test_codes_0_to_11(self):
        for code, expect in (
            (0, AckResult.OK), (1, AckResult.BAD_ARG), (2, AckResult.BUSY),
            (3, AckResult.UNSUPPORTED), (4, AckResult.FAILED),
            (5, AckResult.UNAUTHORIZED), (6, AckResult.CONFLICT),
            (7, AckResult.NOT_FOUND), (8, AckResult.RATE_LIMITED),
            (9, AckResult.STALE_LAYOUT), (10, AckResult.TOO_LARGE),
            (11, AckResult.INTERNAL),
        ):
            with self.subTest(code=code):
                got = decode_ack(bytes([0x21, code]))
                self.assertIs(got.result, expect)
                self.assertEqual(got.result_code, code)

    def test_stale_layout_is_nine(self):
        """§15: STALE_LAYOUT is 9; 5 is UNAUTHORIZED."""
        self.assertEqual(int(AckResult.STALE_LAYOUT), 9)
        self.assertEqual(int(AckResult.UNAUTHORIZED), 5)

    def test_unknown_code_is_failed(self):
        got = decode_ack(bytes([1, 99]))
        self.assertIs(got.result, AckResult.FAILED)
        self.assertEqual(got.result_code, 99)

    def test_seq_and_ok(self):
        got = decode_ack(b"\x07\x00")
        self.assertEqual(got.seq, 7)
        self.assertTrue(got.ok)

    def test_actual_rate_tlv(self):
        """§15: TLV 0x3F ACTUAL_RATE_HZ is u8."""
        got = decode_ack(b"\x01\x02" + tlv(0x3F, b"\x1E"))
        self.assertEqual(got.actual_rate_hz, 30)
        self.assertEqual(got.result, AckResult.BUSY)

    def test_actual_rate_wrong_size_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_ack(b"\x01\x02" + tlv(0x3F, b"\x00\x00"))

    def test_unknown_tlv_skipped(self):
        got = decode_ack(b"\x01\x00" + tlv(0x50, b"\xAA"))
        self.assertIsNone(got.actual_rate_hz)
        self.assertTrue(got.ok)

    def test_trailing_extra_bytes_accepted(self):
        self.assertTrue(decode_ack(b"\x01\x00" + tlv(0x51, b"\x01\x02\x03")).ok)

    def test_truncated_rejected(self):
        for n in (0, 1):
            with self.subTest(n=n):
                with self.assertRaises(ProtoDecodeError):
                    decode_ack(b"\x01\x00"[:n])

    def test_tlv_past_the_end_rejects_the_frame(self):
        with self.assertRaises(ProtoDecodeError):
            decode_ack(b"\x01\x00\x3F\x05\x01")


class TestLog(unittest.TestCase):
    """§23: ``u8 level (1 ERROR, 2 WARN) | TLV 0x20 TEXT``; 0x31 is not a v1 tag."""

    def test_error_level(self):
        got = decode_log(b"\x01" + tlv(0x20, txt("переполнение очереди")))
        self.assertEqual(got.level, 1)
        self.assertEqual(got.level_name, "ERROR")
        self.assertEqual(got.text, "переполнение очереди")

    def test_warn_level(self):
        got = decode_log(b"\x02" + tlv(0x20, b"warn text"))
        self.assertEqual(got.level_name, "WARN")
        self.assertEqual(got.text, "warn text")

    def test_text_tag_0x20_only(self):
        """v1.0 uses 0x20; 0x31 (the v0 draft tag) must not be read as text."""
        with self.assertRaises(ProtoDecodeError):
            decode_log(b"\x01" + tlv(0x31, b"old style"))

    def test_0x31_is_skipped_when_0x20_is_present(self):
        got = decode_log(b"\x01" + tlv(0x31, b"old") + tlv(0x20, b"new"))
        self.assertEqual(got.text, "new")

    def test_unknown_tlv_skipped(self):
        got = decode_log(b"\x02" + tlv(0x60, b"\x01") + tlv(0x20, b"t"))
        self.assertEqual(got.text, "t")

    def test_missing_text_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_log(b"\x01")

    def test_unknown_level_rejected(self):
        """§23 defines exactly two levels; anything else cannot be displayed."""
        for level in (0, 3, 255):
            with self.subTest(level=level):
                with self.assertRaises(ProtoDecodeError):
                    decode_log(bytes([level]) + tlv(0x20, b"t"))

    def test_empty_payload_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_log(b"")

    def test_tlv_past_the_end_rejects_the_frame(self):
        with self.assertRaises(ProtoDecodeError):
            decode_log(b"\x01\x20\x40short")

    def test_empty_text_is_allowed(self):
        """The document gives TEXT no minimum length, so 0 bytes decodes."""
        self.assertEqual(decode_log(b"\x01" + tlv(0x20, b"")).text, "")

    def test_trailing_extra_bytes_accepted(self):
        self.assertEqual(decode_log(b"\x01" + tlv(0x20, b"t") + tlv(0x70, b"\x00")).text, "t")


class TestEvent(unittest.TestCase):
    """§23: ``u8 code | TLV``."""

    def test_booted(self):
        got = decode_event(b"\x04")
        self.assertEqual(got.code, 0x04)
        self.assertEqual(got.name, "BOOTED")
        self.assertTrue(got.is_known)

    def test_format_changed(self):
        """§23: 0x41 FORMAT_CHANGED carries 0x32 RATE_HZ u32 and 0x33 SLOT_BITS u8."""
        got = decode_event(b"\x41" + tlv(0x32, u32(48000)) + tlv(0x33, b"\x10"))
        self.assertEqual(got.name, "FORMAT_CHANGED")
        self.assertEqual(got.rate_hz, 48000)
        self.assertEqual(got.slot_bits, 16)

    def test_format_changed_bad_rate_length_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_event(b"\x41" + tlv(0x32, b"\x00\x00"))

    def test_format_changed_bad_slot_bits_length_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_event(b"\x41" + tlv(0x33, b"\x00\x00"))

    def test_layout_changed(self):
        got = decode_event(b"\x48")
        self.assertEqual(got.name, "DSP_LAYOUT_CHANGED")
        self.assertEqual(got.raw_tlvs, ())

    def test_state_resync(self):
        """§3.3: code 0x4A, TLV 0x34 revision u32, TLV 0x35 reason u8."""
        got = decode_event(b"\x4A" + tlv(0x34, u32(42)) + tlv(0x35, b"\x03"))
        self.assertEqual(got.name, "STATE_RESYNC")
        self.assertEqual(got.state_revision, 42)
        self.assertEqual(got.resync_reason, proto_v1.RESYNC_REASON_PRESET)
        self.assertEqual(got.resync_reason_name, "PRESET")

    def test_state_resync_bad_reason_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_event(b"\x4A" + tlv(0x34, u32(1)) + tlv(0x35, b"\x09"))

    def test_state_resync_bad_revision_length_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_event(b"\x4A" + tlv(0x34, b"\x01"))

    def test_unknown_code_is_kept_not_rejected(self):
        """§31: a later minor version may add events, so an unknown code is not malformed."""
        got = decode_event(b"\x7A" + tlv(0x20, b"\x01"))
        self.assertEqual(got.code, 0x7A)
        self.assertFalse(got.is_known)
        self.assertEqual(got.name, "0x7A")
        self.assertEqual(got.raw_tlvs, ((0x20, b"\x01"),))

    def test_empty_payload_rejected(self):
        with self.assertRaises(ProtoDecodeError):
            decode_event(b"")

    def test_tlv_past_the_end_rejects_the_frame(self):
        with self.assertRaises(ProtoDecodeError):
            decode_event(b"\x41\x32\x08\x00")

    def test_trailing_extra_bytes_accepted(self):
        self.assertEqual(decode_event(b"\x04" + tlv(0x6F, b"\xAA")).name, "BOOTED")


class TestFingerprints(unittest.TestCase):
    """§13 layout_fp and §19 meters_fp: FNV-1a 32 over NUL-terminated names."""

    def test_reference_chain(self):
        """§13: mono(mode), tone(ls_gain, hs_gain), out(norm_on) = 0x0095B3D4, 62 bytes."""
        stream = (b"mono\x00mono.mode\x00tone\x00tone.ls_gain\x00"
                  b"tone.hs_gain\x00out\x00out.norm_on\x00")
        self.assertEqual(len(stream), 62)
        self.assertEqual(proto_v1.fnv1a32(stream), 0x0095B3D4)
        self.assertEqual(layout_fingerprint(REF_CHAIN), 0x0095B3D4)

    def test_same_chain_without_out(self):
        self.assertEqual(layout_fingerprint(REF_CHAIN[:2]), 0x63FD69D0)

    def test_empty_chain(self):
        self.assertEqual(layout_fingerprint([]), 0x811C9DC5)

    def test_fnv_offset_basis(self):
        self.assertEqual(proto_v1.fnv1a32(b""), 0x811C9DC5)

    def test_service_params_are_skipped(self):
        """§13: a service param (after the first dot starts with "_") is not hashed."""
        with_service = [
            ("tone", ["tone.ls_gain", "tone._station", "tone.hs_gain"]),
            ("out", ["out.norm_on"]),
        ]
        base = [("tone", ["tone.ls_gain", "tone.hs_gain"]), ("out", ["out.norm_on"])]
        self.assertEqual(layout_fingerprint(with_service), layout_fingerprint(base))

    def test_service_param_detection(self):
        self.assertTrue(proto_v1.is_service_param("agc2._station"))
        self.assertTrue(proto_v1.is_service_param("tone._x"))
        self.assertFalse(proto_v1.is_service_param("tone.ls_gain"))
        self.assertFalse(proto_v1.is_service_param("tone.gain_x"))
        self.assertFalse(proto_v1.is_service_param("nodot"))

    def test_slot_name_is_hashed_even_with_no_params(self):
        self.assertNotEqual(layout_fingerprint([("mono", [])]), 0x811C9DC5)

    def test_meters_fingerprint_matches_fnv_of_ids(self):
        ids = ["out.peak_out", "out.rms_out", "limiter.clips_"]
        stream = b"".join(m.encode("utf-8") + b"\x00" for m in ids)
        self.assertEqual(meters_fingerprint(ids), proto_v1.fnv1a32(stream))

    def test_meters_fingerprint_empty(self):
        self.assertEqual(meters_fingerprint([]), 0x811C9DC5)

    def test_meters_fingerprint_reference_value(self):
        """Hand-computed FNV-1a of the single id "out.peak_out" + NUL."""
        self.assertEqual(meters_fingerprint(["out.peak_out"]), 0x512E65A9)


class TestRequestEncoders(unittest.TestCase):
    """§1, §6-§9, §19: host -> module requests. Exact bytes, no extras."""

    def test_ping_is_empty(self):
        self.assertEqual(proto_v1.encode_ping(), b"")

    def test_get_protocol_info_is_empty(self):
        self.assertEqual(proto_v1.encode_get_protocol_info(), b"")

    def test_get_device_info_is_empty(self):
        self.assertEqual(proto_v1.encode_get_device_info(), b"")

    def test_get_caps_is_empty(self):
        self.assertEqual(proto_v1.encode_get_caps(), b"")

    def test_paged_requests_are_two_u16(self):
        """§7/§8/§9/§19: ``u16 first_index | u16 max_count``."""
        self.assertEqual(proto_v1.encode_get_block_desc(0, 0), b"\x00\x00\x00\x00")
        self.assertEqual(proto_v1.encode_get_meter_desc(0, 0), b"\x00\x00\x00\x00")
        self.assertEqual(proto_v1.encode_get_desc(0, 0), b"\x00\x00\x00\x00")
        self.assertEqual(proto_v1.encode_get_state(0, 0), b"\x00\x00\x00\x00")

    def test_paged_request_values(self):
        self.assertEqual(proto_v1.encode_get_desc(1, 5), b"\x01\x00\x05\x00")
        self.assertEqual(proto_v1.encode_get_state(300, 126), b"\x2C\x01\x7E\x00")
        self.assertEqual(proto_v1.encode_get_block_desc(4, 8), b"\x04\x00\x08\x00")
        self.assertEqual(proto_v1.encode_get_meter_desc(2, 3), b"\x02\x00\x03\x00")

    def test_out_of_range_rejected(self):
        for args in ((-1, 0), (0, -1), (0x10000, 0), (0, 0x10000)):
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    proto_v1.encode_get_desc(*args)

    def test_bool_is_not_an_index(self):
        with self.assertRaises(ValueError):
            proto_v1.encode_get_desc(True, 0)

    def test_message_type_constants_match_the_registry(self):
        """§32: values from the code registry."""
        self.assertEqual(proto_v1.MSG_PING, 0x0D)
        self.assertEqual(proto_v1.MSG_GET_CAPS, 0x40)
        self.assertEqual(proto_v1.MSG_GET_DESC, 0x41)
        self.assertEqual(proto_v1.MSG_GET_STATE, 0x42)
        self.assertEqual(proto_v1.MSG_GET_BLOCK_DESC, 0x4F)
        self.assertEqual(proto_v1.MSG_GET_DEVICE_INFO, 0x51)
        self.assertEqual(proto_v1.MSG_GET_PROTOCOL_INFO, 0x52)
        self.assertEqual(proto_v1.MSG_GET_METER_DESC, 0x5C)
        self.assertEqual(proto_v1.MSG_PONG, 0x8B)
        self.assertEqual(proto_v1.MSG_EVENT, 0x89)
        self.assertEqual(proto_v1.MSG_LOG, 0x8A)
        self.assertEqual(proto_v1.MSG_CAPS, 0xC0)
        self.assertEqual(proto_v1.MSG_DESC, 0xC1)
        self.assertEqual(proto_v1.MSG_STATE, 0xC2)
        self.assertEqual(proto_v1.MSG_BLOCK_DESC, 0xCB)
        self.assertEqual(proto_v1.MSG_DEVICE_INFO, 0xD0)
        self.assertEqual(proto_v1.MSG_PROTOCOL_INFO, 0xD1)
        self.assertEqual(proto_v1.MSG_METER_DESC, 0xD7)
        self.assertEqual(proto_v1.MSG_ACK, 0xFE)


class TestCrossMessageTagOverloads(unittest.TestCase):
    """§31: a TLV tag lives inside its message, so 0x34/0x35/0x38/0x39/0x3A differ."""

    def test_0x34_is_name_in_device_info_but_revision_in_state_resync(self):
        dev = (bytes(16) + u32(1) + b"\x01\x01\x01\x00" + tlv(0x34, b"SB16")
               + tlv(0x36, b"0.1.1"))
        self.assertEqual(decode_device_info(dev).name, "SB16")

        ev = decode_event(b"\x4A" + tlv(0x34, u32(9)) + tlv(0x35, b"\x02"))
        self.assertEqual(ev.state_revision, 9)
        self.assertEqual(ev.resync_reason, proto_v1.RESYNC_REASON_MASS_CHANGE)

    def test_0x38_is_model_in_device_info_but_enum_items_in_desc(self):
        dev = (bytes(16) + u32(1) + b"\x01\x01\x01\x00" + tlv(0x34, b"SB16")
               + tlv(0x36, b"0.1.1") + tlv(0x38, txt("M1")))
        self.assertEqual(decode_device_info(dev).model, "M1")

        enum_val = u8(2) + bytes([2]) + b"on" + bytes([3]) + b"off"
        rec_tlvs = tlv(0x38, enum_val)
        rec = (u16(0) + u16(0) + b"\x03" + b"\x00" + b"\x00" + b"\x04"
               + f32(0.0) + f32(1.0) + f32(0.0) + f32(0.0) + f32(0.0)
               + bytes([4]) + b"a.mo" + bytes([len(rec_tlvs)]) + rec_tlvs)
        got = decode_desc(u16(0) + u16(1) + u16(0) + u32(0) + rec + IDENTITY).records[0]
        self.assertEqual(got.enum_items, ("on", "off"))


if __name__ == "__main__":
    unittest.main()
