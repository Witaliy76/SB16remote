"""Fake module protocol tests (codec + transport, no real COM)."""

from __future__ import annotations

import pathlib
import struct
import sys
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import codec  # noqa: E402
import transport as tr  # noqa: E402
from demo_module import DEMO_FW_MAJOR, DEMO_FW_MINOR, DEMO_FW_BUILD, FakeModule, make_demo_transport_hooks  # noqa: E402


def decode_all(buf: bytes):
    dec = codec.SlipDecoder()
    frames = []
    for b in buf:
        f = dec.feed(b)
        if f is not None:
            frames.append(f)
    return frames


class TestFakeModule(unittest.TestCase):
    def test_ping_pong_and_booted(self):
        m = FakeModule()
        m.on_host_connected()
        m.feed_from_host(codec.encode_frame(codec.MSG_PING))
        frames = decode_all(m.pop_to_host(4096))
        types = [f.type for f in frames]
        self.assertIn(codec.MSG_EVENT, types)
        self.assertIn(codec.MSG_PONG, types)
        pong = next(f for f in frames if f.type == codec.MSG_PONG)
        proto, maj, minor, build = struct.unpack_from("<BBBH", pong.payload, 0)
        # The demo emulates v0.1 by default, so PONG reports protocol 1 (§3.2).
        self.assertEqual((proto, maj, minor, build), (1, DEMO_FW_MAJOR, DEMO_FW_MINOR, DEMO_FW_BUILD))
        booted = next(f for f in frames if f.type == codec.MSG_EVENT)
        self.assertEqual(booted.payload[0], codec.EVT_BOOTED)

    def test_ping_pong_in_v0_mode_reports_zero(self):
        # --demo-v0 must look exactly like today's firmware down to the PONG.
        m = FakeModule(model_version=0)
        m.on_host_connected()
        m.feed_from_host(codec.encode_frame(codec.MSG_PING))
        frames = decode_all(m.pop_to_host(4096))
        pong = next(f for f in frames if f.type == codec.MSG_PONG)
        proto = struct.unpack_from("<BBBH", pong.payload, 0)[0]
        self.assertEqual(proto, 0)

    def test_subscribe_meters_no_volume_by_default(self):
        m = FakeModule(volume_on_subscribe=False)
        m.on_host_connected()
        m.pop_to_host(4096)
        sub = codec.encode_frame(
            codec.MSG_DSP_SUBSCRIBE,
            codec.pack_subscribe(codec.STREAM_LEVELS, 20),
            codec.FLAG_WANT_ACK,
            seq=1,
        )
        m.feed_from_host(sub)
        frames = decode_all(m.pop_to_host(4096))
        self.assertTrue(any(f.flags & codec.FLAG_IS_ACK for f in frames))
        self.assertFalse(any(f.type == codec.MSG_DSP_VOLUME for f in frames))
        m.tick(time.monotonic() + 1.0)
        meters = decode_all(m.pop_to_host(4096))
        self.assertTrue(any(f.type == codec.MSG_DSP_METERS for f in meters))

    def test_volume_on_subscribe_option(self):
        m = FakeModule(volume_on_subscribe=True)
        m.on_host_connected()
        m.pop_to_host(4096)
        m.feed_from_host(codec.encode_frame(
            codec.MSG_DSP_SUBSCRIBE,
            codec.pack_subscribe(codec.STREAM_LEVELS, 10),
            codec.FLAG_WANT_ACK,
        ))
        frames = decode_all(m.pop_to_host(4096))
        self.assertTrue(any(f.type == codec.MSG_DSP_VOLUME for f in frames))

    def test_set_volume_acks_and_echoes(self):
        m = FakeModule()
        m.on_host_connected()
        m.pop_to_host(4096)
        m.feed_from_host(codec.encode_frame(
            codec.MSG_DSP_SET_VOLUME,
            codec.pack_set_volume(-1500, 1, -2),
            codec.FLAG_WANT_ACK,
            seq=5,
        ))
        frames = decode_all(m.pop_to_host(4096))
        ack = next(f for f in frames if f.flags & codec.FLAG_IS_ACK)
        self.assertEqual(ack.payload[0], 5)
        self.assertEqual(ack.payload[1], codec.ACK_OK)
        vol = next(f for f in frames if f.type == codec.MSG_DSP_VOLUME)
        got = codec.unpack_volume(vol.payload)
        self.assertEqual(got["volume_cdb"], -1500)
        self.assertEqual(got["mute"], 1)
        self.assertEqual(got["balance_db"], -2)

    def test_demo_never_opens_real_serial(self):
        mod, factory, find_port, opened = make_demo_transport_hooks()
        self.assertEqual(find_port(), "DEMO")
        ser = factory(port="DEMO")
        self.assertEqual(ser.port, "DEMO")
        self.assertFalse(hasattr(ser, "is_open") and getattr(ser, "_port", None))
        # Must not be pyserial.Serial
        import serial
        self.assertNotIsInstance(ser, serial.Serial)

    def test_transport_with_demo_gets_meters(self):
        from test_transport import FakeClock, RecordingCallbacks, wait_until

        clock = FakeClock()
        cbs = RecordingCallbacks()
        mod, factory, find_port, _ = make_demo_transport_hooks()
        # Drive meters with wall clock inside FakeModule; inject clock into module.
        mod._clock = clock
        t = tr.PultTransport(
            cbs.as_callbacks(),
            clock=clock,
            serial_factory=factory,
            find_port=find_port,
        )
        try:
            t.start(port=None)
            self.assertTrue(wait_until(lambda: any(
                e.get("code") == codec.EVT_BOOTED for e in cbs.events
            ), timeout_s=2.0))
            self.assertTrue(wait_until(lambda: bool(cbs.pongs), timeout_s=2.0))
            clock.advance(0.2)
            self.assertTrue(wait_until(lambda: len(cbs.meters) >= 1, timeout_s=2.0))
            self.assertTrue(cbs.connections[0][0])
        finally:
            t.stop()

    def test_format_change_and_reboot_controls(self):
        m = FakeModule()
        m.on_host_connected()
        m.pop_to_host(4096)
        m.format_change(44100, 24)
        frames = decode_all(m.pop_to_host(4096))
        ev = next(f for f in frames if f.type == codec.MSG_EVENT)
        parsed = codec.unpack_event(ev.payload)
        self.assertEqual(parsed["name"], "FORMAT_CHANGED")
        self.assertEqual(parsed["rate_hz"], 44100)
        self.assertEqual(parsed["slot_bits"], 24)
        m.reboot()
        frames = decode_all(m.pop_to_host(4096))
        self.assertTrue(any(
            f.type == codec.MSG_EVENT and f.payload[0] == codec.EVT_BOOTED for f in frames
        ))


if __name__ == "__main__":
    unittest.main()
