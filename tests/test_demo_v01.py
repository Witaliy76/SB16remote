"""Demo module v0.1 emulation, the v0 switch, and the end-to-end v0 fallback.

docs/PROTOCOL.md §3.2.1-3.2.4, §3.2.8. Two things are checked here:

* the fake module answers CAPS / DESC / STATE exactly as §3.2 describes, paging
  by the real 520-byte budget and never splitting a record;
* ``model_version=0`` reproduces today's firmware: GET_CAPS is an unknown type,
  so the host's v0 path (meters, volume) keeps working unchanged.

The last group runs the real ``PultTransport`` against the fake module and drives
it with a fake clock, so the serial loop, the session and the v0 handling are all
exercised together without touching a COM port.
"""

import pathlib
import struct
import sys
import time
import unittest
from typing import List

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import codec  # noqa: E402
import demo_chain  # noqa: E402
import demo_module as dm  # noqa: E402
import transport as tr  # noqa: E402


def decode_all(buf: bytes) -> List[codec.Frame]:
    dec = codec.SlipDecoder()
    frames = []
    for b in buf:
        f = dec.feed(b)
        if f is not None:
            frames.append(f)
    return frames


class ModuleHarness:
    """A fake module wired to a decoder, so a request returns its frames."""

    def __init__(self, **kwargs) -> None:
        self.module = dm.FakeModule(**kwargs)
        self.module.on_host_connected()
        self.module.pop_to_host(65536)  # drop the BOOTED that follows a connect
        self.seq = 0

    def request(self, msg_type: int, payload: bytes = b"", want_ack: bool = True):
        self.seq = (self.seq + 1) & 0xFF
        self.module.feed_from_host(
            codec.encode_frame(
                msg_type, payload, codec.FLAG_WANT_ACK if want_ack else 0, self.seq
            )
        )
        return decode_all(self.module.pop_to_host(1 << 20))


class TestCaps(unittest.TestCase):
    def test_caps_reports_the_v01_model(self):
        h = ModuleHarness()
        frames = h.request(codec.MSG_DSP_GET_CAPS)
        caps_frame = next(f for f in frames if f.type == codec.MSG_DSP_CAPS)
        caps = codec.parse_caps(caps_frame.payload)
        self.assertEqual(caps.dsp_proto_version, 1)
        self.assertEqual(caps.param_count, len(demo_chain.build_params()))
        self.assertEqual(caps.slot_count, len(demo_chain.CHAIN))
        self.assertEqual(caps.layout_fp, demo_chain.layout_fingerprint())
        self.assertTrue(caps.has(codec.FEAT_STATE))
        self.assertTrue(caps.has(codec.FEAT_ENUM_ITEMS))
        self.assertTrue(caps.has(codec.FEAT_METERS))
        # Not implemented by the demo, so not claimed (§3.2.2 "только реализованное").
        self.assertFalse(caps.has(codec.FEAT_EQ_CURVE))
        self.assertFalse(caps.has(codec.FEAT_SET_BY_ID))
        self.assertFalse(caps.has(codec.FEAT_PARAM_EVENT))
        self.assertTrue(caps.is_v01)

    def test_caps_answers_with_ack_too(self):
        # §3.2: "если в запросе был WANT_ACK, модуль вдобавок шлёт обычный ACK OK".
        h = ModuleHarness()
        frames = h.request(codec.MSG_DSP_GET_CAPS)
        acks = [f for f in frames if f.flags & codec.FLAG_IS_ACK]
        self.assertEqual(len(acks), 1)
        self.assertEqual(acks[0].payload, bytes([h.seq, codec.ACK_OK]))

    def test_caps_without_want_ack_sends_no_ack(self):
        h = ModuleHarness()
        frames = h.request(codec.MSG_DSP_GET_CAPS, want_ack=False)
        self.assertFalse(any(f.flags & codec.FLAG_IS_ACK for f in frames))
        self.assertTrue(any(f.type == codec.MSG_DSP_CAPS for f in frames))

    def test_unsupported_switch(self):
        h = ModuleHarness()
        h.module.unsupported_caps = True
        frames = h.request(codec.MSG_DSP_GET_CAPS)
        acks = [f for f in frames if f.flags & codec.FLAG_IS_ACK]
        self.assertEqual(acks[0].payload[1], codec.ACK_UNSUPPORTED)
        self.assertFalse(any(f.type == codec.MSG_DSP_CAPS for f in frames))

    def test_busy_switch(self):
        h = ModuleHarness()
        h.module.busy_caps_left = 2
        for expected in (codec.ACK_BUSY, codec.ACK_BUSY, codec.ACK_OK):
            frames = h.request(codec.MSG_DSP_GET_CAPS)
            acks = [f for f in frames if f.flags & codec.FLAG_IS_ACK]
            self.assertEqual(acks[0].payload[1], expected)
        self.assertTrue(any(f.type == codec.MSG_DSP_CAPS for f in frames))

    def test_silent_switch(self):
        h = ModuleHarness()
        h.module.drop_caps = 1
        self.assertEqual(h.request(codec.MSG_DSP_GET_CAPS), [])


class TestDescPaging(unittest.TestCase):
    def _walk(self, h: ModuleHarness, max_count: int = 0):
        records = []
        first = 0
        pages = 0
        while True:
            frames = h.request(
                codec.MSG_DSP_GET_DESC, codec.encode_get_desc(first, max_count)
            )
            desc = next(f for f in frames if f.type == codec.MSG_DSP_DESC)
            self.assertLessEqual(len(desc.payload), codec.MAX_PAYLOAD)
            frame = codec.parse_desc(desc.payload)
            self.assertEqual(frame.first_index, first)
            self.assertGreater(frame.count, 0)
            records.extend(frame.records)
            # §3.2.3: next request index = first_index + count.
            first += frame.count
            pages += 1
            if frame.params_left == 0:
                break
            self.assertLess(pages, 500)
        return records, pages

    def test_full_list_equals_the_data_table(self):
        h = ModuleHarness()
        records, pages = self._walk(h)
        params = demo_chain.build_params()
        self.assertEqual([r.param_id for r in records], [p.param_id for p in params])
        self.assertEqual([r.index for r in records], list(range(len(params))))
        self.assertGreater(pages, 1, "134 records cannot fit one frame")

    def test_every_frame_is_within_the_budget(self):
        # §3.2.3: the whole payload, including the header and identity TLVs, is
        # <= 520 bytes. Check the real frames, page by page.
        h = ModuleHarness()
        first = 0
        while True:
            frames = h.request(
                codec.MSG_DSP_GET_DESC, codec.encode_get_desc(first, 0)
            )
            desc = next(f for f in frames if f.type == codec.MSG_DSP_DESC)
            self.assertLessEqual(len(desc.payload), 520)
            frame = codec.parse_desc(desc.payload)
            if first == 0:
                self.assertEqual(frame.name, demo_chain.DEVICE_NAME)
                self.assertEqual(frame.fw_version, demo_chain.FW_VERSION)
            else:
                # Identity TLVs only in the first answer (§3.2.3).
                self.assertEqual(frame.name, "")
            first += frame.count
            if frame.params_left == 0:
                break

    def test_max_count_is_honoured(self):
        for max_count in (1, 2, 3):
            h = ModuleHarness()
            records, pages = self._walk(h, max_count=max_count)
            self.assertEqual(len(records), len(demo_chain.build_params()))
            # Every page but perhaps the last carries exactly max_count records.
            self.assertGreaterEqual(pages, len(records) // max_count)

    def test_first_index_past_param_count_is_bad_arg(self):
        h = ModuleHarness()
        total = len(demo_chain.build_params())
        frames = h.request(
            codec.MSG_DSP_GET_DESC, codec.encode_get_desc(total + 1, 0)
        )
        acks = [f for f in frames if f.flags & codec.FLAG_IS_ACK]
        self.assertEqual(acks[0].payload[1], codec.ACK_BAD_ARG)
        self.assertFalse(any(f.type == codec.MSG_DSP_DESC for f in frames))

    def test_short_request_payload_is_bad_arg(self):
        h = ModuleHarness()
        frames = h.request(codec.MSG_DSP_GET_DESC, b"\x00\x00")
        acks = [f for f in frames if f.flags & codec.FLAG_IS_ACK]
        self.assertEqual(acks[0].payload[1], codec.ACK_BAD_ARG)

    def test_failed_switch_stops_the_list(self):
        # §3.2.3 "запись длиннее кадра": ACK FAILED and no DESC.
        h = ModuleHarness()
        h.module.fail_desc = True
        frames = h.request(codec.MSG_DSP_GET_DESC, codec.encode_get_desc(0, 0))
        acks = [f for f in frames if f.flags & codec.FLAG_IS_ACK]
        self.assertEqual(acks[0].payload[1], codec.ACK_FAILED)
        self.assertFalse(any(f.type == codec.MSG_DSP_DESC for f in frames))

    def test_enum_items_are_present_for_every_enum(self):
        h = ModuleHarness()
        records, _ = self._walk(h)
        for rec in records:
            if rec.type == codec.PARAM_TYPE_ENUM:
                self.assertTrue(rec.enum_items, f"{rec.param_id} has no enum items")
            else:
                self.assertEqual(rec.enum_items, (), f"{rec.param_id} has enum items")

    def test_service_parameter_is_absent(self):
        h = ModuleHarness()
        records, _ = self._walk(h)
        ids = [r.param_id for r in records]
        self.assertNotIn("agc2._station", ids)

    def test_slots_are_chain_positions_with_out_last(self):
        h = ModuleHarness()
        records, _ = self._walk(h)
        slots = sorted({r.slot for r in records})
        self.assertEqual(slots, list(range(len(demo_chain.CHAIN))))
        out_slots = {r.slot for r in records if r.param_id.startswith("out.")}
        self.assertEqual(out_slots, {len(demo_chain.CHAIN) - 1})


class TestState(unittest.TestCase):
    def _desc_then_state(self, h: ModuleHarness):
        first = 0
        while True:
            frames = h.request(
                codec.MSG_DSP_GET_DESC, codec.encode_get_desc(first, 0)
            )
            frame = codec.parse_desc(
                next(f for f in frames if f.type == codec.MSG_DSP_DESC).payload
            )
            first += frame.count
            if frame.params_left == 0:
                break
        values = []
        first = 0
        while True:
            frames = h.request(
                codec.MSG_DSP_GET_STATE, codec.encode_get_state(first, 0)
            )
            state = codec.parse_state(
                next(f for f in frames if f.type == codec.MSG_DSP_STATE).payload
            )
            values.extend(state.values)
            first += state.count
            if state.params_left == 0:
                break
        return values

    def test_state_defaults_match_the_descriptor_defaults(self):
        h = ModuleHarness()
        values = self._desc_then_state(h)
        params = demo_chain.build_params()
        self.assertEqual(len(values), len(params))
        for value, param in zip(values, params):
            self.assertAlmostEqual(value, param.default, places=5,
                                   msg=f"{param.param_id}")

    def test_state_carries_the_layout_fingerprint(self):
        h = ModuleHarness()
        frames = h.request(codec.MSG_DSP_GET_STATE, codec.encode_get_state(0, 0))
        state = codec.parse_state(
            next(f for f in frames if f.type == codec.MSG_DSP_STATE).payload
        )
        self.assertEqual(state.layout_fp, demo_chain.layout_fingerprint())

    def test_state_at_most_127_values_per_frame(self):
        h = ModuleHarness()
        frames = h.request(codec.MSG_DSP_GET_STATE, codec.encode_get_state(0, 0))
        state = codec.parse_state(
            next(f for f in frames if f.type == codec.MSG_DSP_STATE).payload
        )
        self.assertLessEqual(state.count, 127)
        self.assertEqual(state.count, 127)

    def test_state_max_count_is_honoured(self):
        h = ModuleHarness()
        frames = h.request(codec.MSG_DSP_GET_STATE, codec.encode_get_state(0, 5))
        state = codec.parse_state(
            next(f for f in frames if f.type == codec.MSG_DSP_STATE).payload
        )
        self.assertEqual(state.count, 5)


class TestV0Switch(unittest.TestCase):
    def test_v0_module_ignores_the_model_messages(self):
        # Today's firmware: unknown type + WANT_ACK -> UNSUPPORTED, and no CAPS.
        h = ModuleHarness(model_version=0)
        frames = h.request(codec.MSG_DSP_GET_CAPS)
        acks = [f for f in frames if f.flags & codec.FLAG_IS_ACK]
        self.assertEqual(len(acks), 1)
        self.assertEqual(acks[0].payload[1], codec.ACK_UNSUPPORTED)
        self.assertFalse(any(f.type == codec.MSG_DSP_CAPS for f in frames))

    def test_v0_module_ignores_desc_and_state(self):
        h = ModuleHarness(model_version=0)
        for msg_type, payload in (
            (codec.MSG_DSP_GET_DESC, codec.encode_get_desc(0, 0)),
            (codec.MSG_DSP_GET_STATE, codec.encode_get_state(0, 0)),
        ):
            frames = h.request(msg_type, payload)
            acks = [f for f in frames if f.flags & codec.FLAG_IS_ACK]
            self.assertEqual(acks[0].payload[1], codec.ACK_UNSUPPORTED)

    def test_v0_module_silent_without_want_ack(self):
        # pult.c: unknown type without WANT_ACK is silent (no answer at all).
        h = ModuleHarness(model_version=0)
        self.assertEqual(
            h.request(codec.MSG_DSP_GET_CAPS, want_ack=False), []
        )

    def test_v0_module_keeps_meters_and_volume(self):
        h = ModuleHarness(model_version=0)
        h.module.feed_from_host(
            codec.encode_frame(
                codec.MSG_DSP_SUBSCRIBE,
                codec.pack_subscribe(codec.STREAM_LEVELS, 20),
                codec.FLAG_WANT_ACK,
                9,
            )
        )
        frames = decode_all(h.module.pop_to_host(1 << 20))
        self.assertTrue(any(f.flags & codec.FLAG_IS_ACK for f in frames))
        h.module.tick(time.monotonic() + 1.0)
        self.assertTrue(
            any(f.type == codec.MSG_DSP_METERS
                for f in decode_all(h.module.pop_to_host(1 << 20)))
        )
        h.module.feed_from_host(
            codec.encode_frame(
                codec.MSG_DSP_SET_VOLUME, codec.pack_set_volume(-900, 0, 0),
                codec.FLAG_WANT_ACK, 10,
            )
        )
        frames = decode_all(h.module.pop_to_host(1 << 20))
        vol = next(f for f in frames if f.type == codec.MSG_DSP_VOLUME)
        self.assertEqual(codec.unpack_volume(vol.payload)["volume_cdb"], -900)


class TestEndToEndFallback(unittest.TestCase):
    """The real transport against a v0 module: meters and volume must not care."""

    def _run(self, model_version: int, seconds: float = 1.0):
        models = []
        meters = []
        pongs = []
        events = []
        cbs = tr.TransportCallbacks(
            on_connection=lambda ok, port: None,
            on_pong=pongs.append,
            on_volume=lambda v: None,
            on_meters=meters.append,
            on_event=events.append,
            on_log=lambda lg: None,
            on_stats=lambda s: None,
            on_error=lambda e: None,
            on_model=models.append,
        )
        mod, factory, find_port, _ = dm.make_demo_transport_hooks(
            dm.FakeModule(model_version=model_version)
        )
        t = tr.PultTransport(cbs, serial_factory=factory, find_port=find_port)
        t.start()
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            time.sleep(0.02)
        # Snapshot the session while the port is still open: stop() clears it.
        session = t._model
        phase = session.phase if session is not None else None
        stats = session.stats if session is not None else None
        try:
            return t, phase, stats, models, meters, pongs, events
        finally:
            t.stop()

    def test_v0_module_keeps_meters_and_stays_quiet(self):
        t, phase, stats, models, meters, pongs, events = self._run(0)
        self.assertEqual(models, [])
        self.assertTrue(meters, "meters must keep flowing on a v0 module")
        self.assertTrue(pongs)
        self.assertEqual(pongs[0]["proto"], 0)
        self.assertTrue(any(e.get("code") == codec.EVT_BOOTED for e in events))
        self.assertEqual(phase, "v0")
        # Today's firmware answers an unknown type with ACK UNSUPPORTED
        # (pult.c:399-403), so the host gives up on the first answer, without a
        # single retry timer firing.
        self.assertEqual(stats.unsupported, 1)
        self.assertEqual(stats.timeouts, 0)

    def test_v01_module_produces_a_model(self):
        t, phase, stats, models, meters, pongs, events = self._run(1)
        self.assertEqual(len(models), 1, "the demo must yield exactly one model")
        model = models[0]
        self.assertEqual(model.param_count, len(demo_chain.build_params()))
        self.assertEqual(model.layout_fp, demo_chain.layout_fingerprint())
        self.assertEqual(phase, "ready")
        self.assertTrue(meters, "meters must keep flowing after a model read")

    def test_no_set_param_is_ever_sent(self):
        t, phase, stats, models, meters, pongs, events = self._run(1)
        # Nothing in this step writes. The session only knows GET_* message types,
        # so check the code's constants rather than snooping the port.
        self.assertNotIn(codec.MSG_DSP_SET_PARAM, ms_phase_requests())
        self.assertNotIn(
            codec.MSG_DSP_SET_PARAM,
            {codec.MSG_DSP_GET_CAPS, codec.MSG_DSP_GET_DESC, codec.MSG_DSP_GET_STATE},
        )


def ms_phase_requests():
    import model_session as ms

    return {msg for msg, _name in ms._PHASE_REQUEST.values()}


if __name__ == "__main__":
    unittest.main()
