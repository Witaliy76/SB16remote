"""PRE-G2: DSP_CAPS bit 23 (METER_DESC) and v1 device-state reads (§16, §17)."""

from __future__ import annotations

import dataclasses
import pathlib
import struct
import sys
import time
import unittest
from typing import List

_TESTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(_TESTS.parent))
sys.path.insert(0, str(_TESTS))

import codec  # noqa: E402
import demo_module as dm  # noqa: E402
import proto_v1  # noqa: E402
import transport as tr  # noqa: E402
from test_handshake_ordering import (  # noqa: E402
    Bench,
    GET_BYPASS,
    GET_METER_DESC,
    GET_VOLUME_STATE,
    MODEL_TYPES,
    SET_VOLUME,
    SUBSCRIBE,
    decode_tx,
    make_module,
)
from test_transport import RecordingCallbacks  # noqa: E402

WAIT_S = 2.5

STALE_VOL_CDB = -1111
STALE_BYPASS = struct.pack("<BBII", 1, 0, 0xA11CE, 0xDEAD)


def _is_set_volume_write(f: codec.Frame) -> bool:
    return f.type == SET_VOLUME and len(f.payload) >= 4


def _volume_state_payload(cdb: int) -> bytes:
    return struct.pack("<hBbBII", cdb, 0, 0, proto_v1.OWNER_SHARED, 9, 1)


class PreG2Bench(Bench):
    def __init__(self, **kwargs) -> None:
        self.bypass_events: List[dict] = []
        self.volume_events: List[dict] = []
        super().__init__(**kwargs)
        prev = self.t._cb
        self.t._cb = dataclasses.replace(
            prev,
            on_volume=lambda v: (
                self.volume_events.append(dict(v)),
                prev.on_volume(v) if prev.on_volume else None,
            ),
            on_bypass=lambda b: self.bypass_events.append(dict(b)),
        )


class TestMeterDescCapsGate(unittest.TestCase):
    def test_c1_meter_desc_when_bit_23_set(self):
        b = PreG2Bench(v1=True)
        b.start()
        b.serve_handshake()
        b.serve_until("model", MODEL_TYPES)
        types = {t for f in b.frames() for t in [f.type]}
        self.assertIn(GET_METER_DESC, types)
        b.serve_until("meter_list", {GET_METER_DESC})
        b.serve_device_state_reads()
        b.stop()

    def test_c2_no_meter_desc_without_bit_23(self):
        b = PreG2Bench(v1=True)
        b.module.caps_feature_bits = (
            codec.FEAT_STATE | codec.FEAT_ENUM_ITEMS | codec.FEAT_METERS
        )
        b.start()
        b.serve_handshake()
        b.serve_until("model", MODEL_TYPES)
        b.serve_device_state_reads()
        b.wait(
            lambda: any(f.type == SUBSCRIBE for f in b.frames()),
            "LEVELS SUBSCRIBE without METER_DESC",
        )
        self.assertFalse(
            any(f.type == GET_METER_DESC for f in b.frames()),
            f"unexpected METER_DESC\n  {b.dump()}",
        )
        b.stop()


class TestBypassAndVolumeReads(unittest.TestCase):
    def test_c3_bypass_read_when_supported(self):
        b = PreG2Bench(v1=True)
        b.module._bypass_on = 1
        b.start()
        b.serve_handshake()
        b.serve_until("model", MODEL_TYPES)
        b.serve_until("meter_list", {GET_METER_DESC})
        b.serve_device_state_reads()
        self.assertTrue(b.bypass_events)
        self.assertTrue(b.bypass_events[-1].get("available"))
        self.assertEqual(int(b.bypass_events[-1]["on"]), 1)
        b.stop()

    def test_c4_bypass_unavailable_without_cap(self):
        b = PreG2Bench(v1=True)
        b.module.caps_feature_bits = (
            codec.FEAT_STATE
            | codec.FEAT_ENUM_ITEMS
            | codec.FEAT_METERS
            | proto_v1.FEAT_METER_DESC
        )
        b.start()
        b.serve_handshake()
        b.serve_until("model", MODEL_TYPES)
        b.serve_until("meter_list", {GET_METER_DESC})
        b.serve_device_state_reads()
        self.assertTrue(b.bypass_events)
        self.assertFalse(b.bypass_events[-1].get("available"))
        self.assertFalse(any(f.type == GET_BYPASS for f in b.frames()))
        b.stop()

    def test_c5_volume_read_unlocks_actual_value(self):
        b = PreG2Bench(v1=True)
        b.module._vol_cdb = -950
        b.module._mute = 1
        b.module._balance = 4
        b.module._volume_owner = proto_v1.OWNER_HOST
        b.start()
        b.serve_handshake()
        b.serve_until("model", MODEL_TYPES)
        b.serve_until("meter_list", {GET_METER_DESC})
        b.serve_device_state_reads()
        vols = [v for v in b.volume_events if v.get("state_revision") is not None]
        self.assertTrue(vols, "expected a §17 volume state")
        last = vols[-1]
        self.assertEqual(last["volume_cdb"], -950)
        self.assertEqual(last["mute"], 1)
        self.assertEqual(last["balance_db"], 4)
        self.assertEqual(last["owner"], proto_v1.OWNER_HOST)
        b.stop()


class TestRaceGuards(unittest.TestCase):
    def test_set_volume_held_until_device_state_reads_finish(self):
        """A: SET must not go out while the initial §17 read is pending."""
        b = PreG2Bench(v1=True)
        vol_acks: List[dict] = []
        prev = b.t._cb
        b.t._cb = dataclasses.replace(
            prev,
            on_volume_ack=lambda info: vol_acks.append(dict(info)),
        )
        b.start()
        b.serve_handshake()
        b.serve_until("model", MODEL_TYPES)
        b.serve_until("meter_list", {GET_METER_DESC})
        _i, fb = b.take({GET_BYPASS}, "GET_BYPASS")
        b.answer_with_module(fb)
        _i, fv = b.take({GET_VOLUME_STATE}, "GET_VOLUME_READ")
        b.t.set_volume(-777, 0, 0, gen=1)
        b.quiet()
        writes = b.frames()
        self.assertFalse(
            any(_is_set_volume_write(f) for f in writes),
            f"SET before initial read completes\n  {b.dump()}",
        )
        b.answer_with_module(fv)
        b.wait(
            lambda: any(_is_set_volume_write(f) for f in b.frames()),
            "SET after device-state pass",
        )
        self.assertEqual(vol_acks, [], "read ACK must not surface as SET_VOLUME ack")
        b.stop()

    def test_stale_device_state_ignored_mid_rehandshake(self):
        """B: late BYPASS_STATE / DSP_VOLUME must not land before the new read pass."""
        b = PreG2Bench(v1=True)
        b.bring_up()
        bypass_before = len(b.bypass_events)
        vol_before = len(b.volume_events)
        b.boot(make_module(b.clock, v1=True))
        b.push_frame(proto_v1.MSG_BYPASS_STATE, STALE_BYPASS)
        b.push_frame(codec.MSG_DSP_VOLUME, _volume_state_payload(STALE_VOL_CDB))
        b.quiet()
        self.assertEqual(len(b.bypass_events), bypass_before)
        self.assertEqual(len(b.volume_events), vol_before)
        vols = [v for v in b.volume_events if v.get("volume_cdb") == STALE_VOL_CDB]
        self.assertEqual(vols, [])
        b.serve_handshake()
        b.serve_until("model", MODEL_TYPES)
        b.serve_until("meter_list", {GET_METER_DESC})
        b.serve_device_state_reads()
        self.assertGreater(len(b.bypass_events), bypass_before)
        self.assertGreater(len(b.volume_events), vol_before)
        b.stop()


class TestLifecycle(unittest.TestCase):
    def test_c6_booted_clears_caps_and_bypass(self):
        b = PreG2Bench(v1=True)
        b.bring_up()
        self.assertTrue(b.bypass_events)
        boot = b.boot(make_module(b.clock, v1=True))
        b.quiet()
        self.assertFalse(
            any(f.type == GET_METER_DESC for f in decode_tx(b.ser.writes)[boot:]),
            "no stale METER_DESC right after BOOTED",
        )
        b.stop()

    def test_c7_volume_read_failure_does_not_block_levels(self):
        b = PreG2Bench(v1=True)
        b.start()
        b.serve_handshake()
        b.serve_until("model", MODEL_TYPES)
        b.serve_until("meter_list", {GET_METER_DESC})
        _i, fb = b.take({GET_BYPASS}, "GET_BYPASS")
        b.answer_with_module(fb)
        _i, fv = b.take({GET_VOLUME_STATE}, "GET_VOLUME_READ")
        b.push_frame(
            codec.MSG_ACK,
            bytes([fv.seq, codec.ACK_UNSUPPORTED]),
            flags=codec.FLAG_IS_ACK,
        )
        b.clock.advance(0.5)
        b.serve_subscribe_with_tail()
        b.pump_meters()
        self.assertTrue(b.rec.meters, "levels must arrive after a failed volume read")
        b.stop()

    def test_c8_v01_without_handshake_unchanged(self):
        from test_meters import TestTransportMeterPath

        seen, _wanted, _phase = TestTransportMeterPath()._run(
            model_version=0, v1=False,
        )
        self.assertTrue(seen["meters"])


if __name__ == "__main__":
    unittest.main()