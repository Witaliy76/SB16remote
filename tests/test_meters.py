"""Meter registry tests: the published ids of §19.1 and the BLOCK_METERS readings.

``DFE_proto`` ``docs/PROTOCOL.md`` (``v1.0.0-rc2``) §19.1 fixes the **names** of the
meters the pult draws; §19/§20 keep the numbers per-session and send readings as
``(index, 4 bytes)``. Everything here is plain data handling, so the tests drive
:mod:`meters` directly with frames — no port, no thread, no clock.

The cases that matter:

* every published id is present, and nothing unpinned sneaks in;
* a reading resolves by id, never by position;
* NaN is "no data", an absent stream leaves the widget blank;
* the clip counter uses ``limiter.clips_total`` and differences modulo 2^32, with
  the first reading of a boot/subscription as the base (never as new clips);
* ``safety_clips`` is display only and is never differenced;
* multiband always has six bands whatever ``quality`` says, the tail neutral.
"""

import pathlib
import struct
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import demo_module  # noqa: E402
import meters  # noqa: E402
import proto_v1  # noqa: E402

#: §20: f32 "no data".
NAN_BITS = 0x7FC00000


def f32(value: float) -> int:
    return struct.unpack("<I", struct.pack("<f", value))[0]


def meter_records(ids=None):
    """A meter list as a module declares it, numbered from 0 in the given order."""
    source = meters.PUBLISHED_METERS if ids is None else [
        meters.published(i) for i in ids
    ]
    return [
        proto_v1.MeterRecord(
            index=i, slot=1, kind=m.kind, value_type=m.value_type,
            min=m.min, max=m.max, meter_id=m.meter_id, unit=m.unit,
            extra_tlvs=(),
        )
        for i, m in enumerate(source)
    ]


def book_with(records=None, fp=0xABCD1234) -> meters.MeterBook:
    book = meters.MeterBook()
    book.load(meter_records() if records is None else records, fp)
    return book


def frame(pairs, mask=proto_v1.STREAM_BLOCK_METERS, fp=0xABCD1234):
    return proto_v1.MetersFrame(
        streams_mask=mask, peak_l=None, peak_r=None, rms_l=None, rms_r=None,
        layout_fp=None, effective=(), meters_fp=fp, block=tuple(pairs),
    )


def index_of(book, meter_id: str) -> int:
    rec = next(r for _i, r in book.items() if r.meter_id == meter_id)
    return rec.index


class TestPublishedTable(unittest.TestCase):
    """§19.1 is a fixed list; these tests pin it."""

    def test_row_count(self):
        # 4 agc2 + 6 in + 6 out + 6 gr + gr_db + 2 counters + 3 lufs + station_valid
        self.assertEqual(len(meters.PUBLISHED_METERS), 29)

    def test_agc2_ids(self):
        self.assertEqual(
            meters.agc_ids(),
            ("agc2.gain_low_db", "agc2.gain_high_db",
             "agc2.gain_s_low_db", "agc2.gain_s_high_db"),
        )
        for meter_id in meters.agc_ids():
            row = meters.published(meter_id)
            self.assertEqual(row.kind, proto_v1.METER_KIND_GAIN)
            self.assertEqual(row.unit, "dB")
            self.assertEqual((row.min, row.max), (-18.0, 18.0))

    def test_multiband_is_always_eighteen(self):
        for kind in ("in", "out", "gr"):
            ids = meters.multiband_ids(kind)
            self.assertEqual(len(ids), 6, kind)
            self.assertEqual(ids[0], f"multiband.{kind}_1_db")
            self.assertEqual(ids[-1], f"multiband.{kind}_6_db")
        self.assertEqual(meters.published("multiband.in_1_db").kind,
                         proto_v1.METER_KIND_LEVEL)
        self.assertEqual(meters.published("multiband.in_1_db").min, -120.0)
        self.assertEqual(meters.published("multiband.gr_1_db").kind,
                         proto_v1.METER_KIND_REDUCTION)
        self.assertEqual(meters.published("multiband.gr_1_db").min, -24.0)

    def test_limiter_ids(self):
        gr = meters.published(meters.LIMITER_GR_ID)
        self.assertEqual(gr.kind, proto_v1.METER_KIND_REDUCTION)
        self.assertEqual((gr.min, gr.max), (-60.0, 0.0))
        # §19.1: the counter widget takes clips_total, which is the u32 one.
        total = meters.published(meters.CLIP_COUNTER_ID)
        display = meters.published(meters.CLIP_DISPLAY_ID)
        self.assertEqual(total.value_type, proto_v1.METER_VALUE_U32)
        self.assertTrue(total.is_counter)
        self.assertEqual(display.value_type, proto_v1.METER_VALUE_F32)
        self.assertFalse(display.is_counter)

    def test_lufs_ids(self):
        self.assertEqual(
            meters.lufs_ids(), ("out.lufs_m", "out.lufs_s", "out.lufs_station")
        )
        for meter_id in meters.lufs_ids():
            self.assertEqual(meters.published(meter_id).unit, "LUFS")
        valid = meters.published(meters.STATION_VALID_ID)
        self.assertEqual(valid.kind, proto_v1.METER_KIND_FLAG)
        self.assertEqual((valid.min, valid.max), (0.0, 1.0))

    def test_unpinned_ids_are_not_published(self):
        """§19.1: out.norm_* and out.night_gain_db are not fixed by the table."""
        self.assertIsNone(meters.published("out.norm_gain_db"))
        self.assertIsNone(meters.published("out.night_gain_db"))
        for meter_id in ("out.norm_on", "out.night_gain_db"):
            self.assertFalse(
                any(row.meter_id == meter_id for row in meters.PUBLISHED_METERS)
            )

    def test_quality_band_counts(self):
        self.assertEqual(meters.bands_for_quality("eco"), 3)
        self.assertEqual(meters.bands_for_quality("normal"), 4)
        self.assertEqual(meters.bands_for_quality("hq"), 6)
        # Unknown or absent quality: draw everything the module sent.
        self.assertEqual(meters.bands_for_quality(None), 6)
        self.assertEqual(meters.bands_for_quality("nonsense"), 6)


class TestMeterBook(unittest.TestCase):
    def test_resolves_by_id_not_by_position(self):
        """Numbers are per-session (§19), so a shuffled list must still resolve."""
        records = meter_records()
        shuffled = [
            proto_v1.MeterRecord(
                index=i, slot=r.slot, kind=r.kind, value_type=r.value_type,
                min=r.min, max=r.max, meter_id=r.meter_id, unit=r.unit,
                extra_tlvs=(),
            )
            for i, r in enumerate(reversed(records))
        ]
        book = book_with(shuffled)
        idx = index_of(book, "out.lufs_m")
        reading = book.decode(frame([proto_v1.MeterPair(index=idx, bits=f32(-18.25))]))
        self.assertEqual(reading["out.lufs_m"].value, -18.25)

    def test_unknown_meter_is_skipped(self):
        book = book_with()
        reading = book.decode(frame([proto_v1.MeterPair(index=999, bits=f32(1.0))]))
        self.assertEqual(reading, {})

    def test_missing_ids_are_reported_not_invented(self):
        partial = meter_records(["agc2.gain_low_db", "out.lufs_m"])
        book = book_with(partial)
        missing = book.missing_from([m.meter_id for m in meters.PUBLISHED_METERS])
        self.assertIn("limiter.clips_total", missing)
        self.assertNotIn("agc2.gain_low_db", missing)

    def test_nan_is_no_data(self):
        book = book_with()
        idx = index_of(book, "agc2.gain_low_db")
        reading = book.decode(frame([proto_v1.MeterPair(index=idx, bits=NAN_BITS)]))
        self.assertIsNone(reading["agc2.gain_low_db"].value)
        self.assertTrue(reading["agc2.gain_low_db"].is_no_data)
        self.assertIsNone(meters.AgcView.from_readings(reading).gain_low_db)

    def test_absent_stream_leaves_the_view_blank(self):
        book = book_with()
        readings = book.decode(frame([]))
        view = meters.AgcView.from_readings(readings)
        self.assertIsNone(view.gain_low_db)
        self.assertIsNone(view.gain_s_high_db)
        self.assertIsNone(meters.LufsView.from_readings(readings).momentary)

    def test_mask_selects_the_right_numbers(self):
        """§18: mask bit 0 of the first byte is meter 0."""
        book = book_with()
        lo = index_of(book, "agc2.gain_low_db")
        hi = index_of(book, "out.station_valid")
        mask = meters.mask_for(["agc2.gain_low_db", "out.station_valid"], book)
        self.assertEqual(len(mask), hi // 8 + 1)
        self.assertTrue(mask[lo // 8] & (1 << (lo % 8)))
        self.assertTrue(mask[hi // 8] & (1 << (hi % 8)))
        # A single selected meter must not set unrelated bits.
        only = meters.mask_for(["agc2.gain_low_db"], book)
        self.assertEqual(only, b"\x01")

    def test_mask_never_empty(self):
        """§18: mask_len is 1..32, so an empty selection still sends one byte."""
        book = book_with()
        self.assertEqual(meters.mask_for(["no.such_meter"], book), b"\x00")

    def test_clear_forgets_numbers_and_base(self):
        book = book_with()
        idx = index_of(book, "limiter.clips_total")
        book.decode(frame([proto_v1.MeterPair(index=idx, bits=500)]))
        book.clear()
        self.assertEqual(book.ids, ())
        self.assertIsNone(book.meters_fp)
        self.assertEqual(book.clips_total, 0)
        self.assertIsNone(book.clips_raw)


class TestClipCounter(unittest.TestCase):
    """§19.1/§20: the widget counts with clips_total, differences modulo 2^32."""

    def _feed(self, book, value):
        idx = index_of(book, meters.CLIP_COUNTER_ID)
        return book.decode(frame([proto_v1.MeterPair(index=idx, bits=value & 0xFFFFFFFF)]))

    def test_first_reading_is_the_base_not_new_clips(self):
        book = book_with()
        self._feed(book, 4321)
        self.assertEqual(book.clips_total, 0, "the absolute value is not a count")
        self.assertEqual(book.clips_raw, 4321)

    def test_differences_accumulate(self):
        book = book_with()
        self._feed(book, 100)
        self._feed(book, 103)
        self.assertEqual(book.clips_total, 3)
        self._feed(book, 103)
        self.assertEqual(book.clips_total, 3, "a repeat adds nothing")
        self._feed(book, 110)
        self.assertEqual(book.clips_total, 10)

    def test_wraparound_is_counted_modulo_2_32(self):
        book = book_with()
        self._feed(book, 0xFFFFFFFE)
        self._feed(book, 3)
        self.assertEqual(book.clips_total, 5)

    def test_new_subscription_makes_the_next_reading_the_base(self):
        book = book_with()
        self._feed(book, 100)
        self._feed(book, 104)
        self.assertEqual(book.clips_total, 4)
        book.reset_counter_base()
        self._feed(book, 900)
        self.assertEqual(book.clips_total, 4, "a new base does not count history")

    def test_new_boot_id_starts_over(self):
        book = book_with()
        book.note_boot(7)
        self._feed(book, 50)
        self._feed(book, 55)
        self.assertEqual(book.clips_total, 5)
        book.note_boot(8)
        self.assertEqual(book.clips_total, 0)
        self._feed(book, 9)
        self.assertEqual(book.clips_total, 0, "first reading after a boot is a base")
        self._feed(book, 12)
        self.assertEqual(book.clips_total, 3)

    def test_same_boot_id_keeps_the_base(self):
        book = book_with()
        book.note_boot(7)
        self._feed(book, 10)
        book.note_boot(7)
        self._feed(book, 13)
        self.assertEqual(book.clips_total, 3)

    def test_safety_clips_is_never_differenced(self):
        """§19.1: f32 stops telling +1 apart past 2^24, so it is display only."""
        book = book_with()
        idx = index_of(book, meters.CLIP_DISPLAY_ID)
        book.decode(frame([proto_v1.MeterPair(index=idx, bits=f32(16777216.0))]))
        book.decode(frame([proto_v1.MeterPair(index=idx, bits=f32(16777217.0))]))
        self.assertEqual(
            book.clips_total, 0,
            "only clips_total feeds the counter; safety_clips must not",
        )

    def test_limiter_view_takes_the_u32_counter(self):
        book = book_with()
        self._feed(book, 40)
        self._feed(book, 47)
        gr_idx = index_of(book, meters.LIMITER_GR_ID)
        display_idx = index_of(book, meters.CLIP_DISPLAY_ID)
        readings = book.decode(frame([
            proto_v1.MeterPair(index=gr_idx, bits=f32(-3.0)),
            proto_v1.MeterPair(index=display_idx, bits=f32(99.0)),
        ]))
        view = meters.LimiterView.from_readings(readings, book.clips_total)
        self.assertEqual(view.gr_db, -3.0)
        self.assertEqual(view.clips_total, 7)
        self.assertEqual(view.safety_clips_display, 99.0)


class TestWidgetViews(unittest.TestCase):
    def test_multiband_has_six_bands_and_a_neutral_tail(self):
        book = book_with()
        values = {}
        for band in (1, 2, 3):
            values[f"multiband.in_{band}_db"] = -6.0
            values[f"multiband.out_{band}_db"] = -9.0
            values[f"multiband.gr_{band}_db"] = -3.0
        for band in (4, 5, 6):
            # §19.1: past the active count the module sends neutral values.
            values[f"multiband.in_{band}_db"] = -120.0
            values[f"multiband.out_{band}_db"] = -120.0
            values[f"multiband.gr_{band}_db"] = 0.0
        pairs = [
            proto_v1.MeterPair(index=index_of(book, mid), bits=f32(val))
            for mid, val in values.items()
        ]
        view = meters.MultibandView.from_readings(book.decode(frame(pairs)), "eco")
        self.assertEqual(len(view.bands), 6)
        self.assertEqual(view.active_bands, 3)
        self.assertFalse(view.bands[0].is_neutral)
        self.assertTrue(view.bands[3].is_neutral)
        self.assertTrue(view.bands[5].is_neutral)
        self.assertEqual(view.bands[0].gr_db, -3.0)

    def test_agc2_keeps_the_sign(self):
        book = book_with()
        pairs = [
            proto_v1.MeterPair(index=index_of(book, "agc2.gain_low_db"), bits=f32(4.5)),
            proto_v1.MeterPair(index=index_of(book, "agc2.gain_s_high_db"), bits=f32(-2.5)),
        ]
        view = meters.AgcView.from_readings(book.decode(frame(pairs)))
        self.assertEqual(view.gain_low_db, 4.5)
        self.assertIsNone(view.gain_high_db)
        self.assertEqual(view.gain_s_high_db, -2.5)

    def test_lufs_reports_station_validity(self):
        book = book_with()
        pairs = [
            proto_v1.MeterPair(index=index_of(book, "out.lufs_m"), bits=f32(-16.0)),
            proto_v1.MeterPair(index=index_of(book, "out.lufs_s"), bits=f32(-15.5)),
            proto_v1.MeterPair(index=index_of(book, "out.lufs_station"), bits=f32(-14.0)),
            proto_v1.MeterPair(index=index_of(book, meters.STATION_VALID_ID), bits=f32(1.0)),
        ]
        view = meters.LufsView.from_readings(book.decode(frame(pairs)))
        self.assertEqual(view.momentary, -16.0)
        self.assertEqual(view.short_term, -15.5)
        self.assertEqual(view.station, -14.0)
        self.assertTrue(view.station_valid)

    def test_lufs_without_station_validity_is_false(self):
        book = book_with()
        pairs = [
            proto_v1.MeterPair(index=index_of(book, "out.lufs_m"), bits=f32(-20.0)),
        ]
        view = meters.LufsView.from_readings(book.decode(frame(pairs)))
        self.assertFalse(view.station_valid)

    def test_lufs_has_no_integrated_field(self):
        """§19.1: Integrated is not transmitted in v1.0, so there is no field for it."""
        names = [f for f in meters.LufsView.__dataclass_fields__]
        self.assertEqual(names, ["momentary", "short_term", "station", "station_valid"])


class TestMissingPublished(unittest.TestCase):
    def test_reports_what_did_not_arrive(self):
        book = book_with()
        pairs = [
            proto_v1.MeterPair(index=index_of(book, "agc2.gain_low_db"), bits=f32(1.0)),
        ]
        missing = meters.missing_published(book.decode(frame(pairs)))
        self.assertIn("limiter.clips_total", missing)
        self.assertNotIn("agc2.gain_low_db", missing)
        self.assertEqual(len(missing), 28)


class TestJsonSafety(unittest.TestCase):
    """Whatever leaves the transport must survive json.dumps for js_api."""

    def test_plain_readings_are_json_safe(self):
        import json

        book = book_with()
        pairs = [
            proto_v1.MeterPair(index=index_of(book, "agc2.gain_low_db"), bits=f32(2.5)),
            proto_v1.MeterPair(index=index_of(book, "limiter.clips_total"), bits=16777217),
        ]
        readings = book.decode(frame(pairs))
        plain = meters.plain_readings(readings)
        json.dumps(plain)  # must not raise
        self.assertEqual(plain["agc2.gain_low_db"], 2.5)
        # A u32 counter stays exact past 2^24 (the whole point of §19.1).
        self.assertEqual(plain["limiter.clips_total"], 16777217)
        self.assertIsInstance(plain["limiter.clips_total"], int)

    def test_views_accept_the_plain_shape(self):
        """The views are used on decoded readings and on the state dict alike."""
        book = book_with()
        pairs = [
            proto_v1.MeterPair(index=index_of(book, "agc2.gain_low_db"), bits=f32(-1.5)),
        ]
        plain = meters.plain_readings(book.decode(frame(pairs)))
        self.assertEqual(meters.AgcView.from_readings(plain).gain_low_db, -1.5)
        self.assertEqual(meters.LufsView.from_readings(plain).momentary, None)

    def test_nan_becomes_none_in_the_plain_shape(self):
        import json

        book = book_with()
        idx = index_of(book, "limiter.gr_db")
        plain = meters.plain_readings(
            book.decode(frame([proto_v1.MeterPair(index=idx, bits=NAN_BITS)]))
        )
        self.assertIsNone(plain["limiter.gr_db"])
        json.dumps(plain)  # NaN would break strict JSON; None does not


class TestPublishedAgainstProtocol(unittest.TestCase):
    """The table must be exactly §19.1, with nothing invented and nothing missing."""

    def test_every_multiband_band_is_present(self):
        for kind in ("in", "out", "gr"):
            for band in range(1, 7):
                self.assertIsNotNone(
                    meters.published(f"multiband.{kind}_{band}_db"),
                    f"multiband.{kind}_{band}_db",
                )

    def test_no_published_id_is_duplicated(self):
        ids = [m.meter_id for m in meters.PUBLISHED_METERS]
        self.assertEqual(len(ids), len(set(ids)))

    def test_only_one_counter_is_u32(self):
        counters = [m for m in meters.PUBLISHED_METERS if m.is_counter]
        self.assertEqual([m.meter_id for m in counters], [meters.CLIP_COUNTER_ID],
                         "§19.1: only clips_total is declared as u32")


class TestMeterListReader(unittest.TestCase):
    """§19 pages the meter list; the reader must walk it without guessing."""

    def _page(self, first, total, count, fp=0x1234):
        records = meter_records()
        window = records[first:first + count]
        return proto_v1.encode_frame(
            proto_v1.MSG_METER_DESC,
            proto_v1.encode_meter_desc(first, total, fp, window),
        )

    def _frame(self, first, total, count, fp=0x1234):
        import codec

        dec = codec.SlipDecoder()
        for byte in self._page(first, total, count, fp):
            frame = dec.feed(byte)
            if frame is not None:
                return frame
        raise AssertionError("no frame decoded")

    def test_pages_are_walked_to_the_end(self):
        got = {}
        reader = meters.MeterListReader(lambda recs, fp: got.update(recs=recs, fp=fp))
        payload = reader.start()
        self.assertEqual(payload, proto_v1.encode_get_meter_desc(0, 0))

        reader.on_frame(self._frame(0, 16, 13))
        self.assertEqual(reader.phase, meters.MeterListReader.READING)
        self.assertEqual(reader.wants_page(), proto_v1.encode_get_meter_desc(13, 0))

        reader.on_frame(self._frame(13, 0, 13))
        self.assertEqual(reader.phase, meters.MeterListReader.DONE)
        self.assertEqual(len(got["recs"]), 26)
        self.assertEqual(got["fp"], 0x1234)
        self.assertEqual(reader.page_count, 2)

    def test_a_late_page_is_ignored_not_misread(self):
        reader = meters.MeterListReader(None)
        reader.start()
        reader.on_frame(self._frame(0, 16, 13))
        before = len(reader.records)
        # Page 0 again: not the page we asked for, so it must change nothing.
        reader.on_frame(self._frame(0, 16, 13))
        self.assertEqual(len(reader.records), before)
        self.assertEqual(reader.phase, meters.MeterListReader.READING)

    def test_meters_fp_changing_mid_read_fails_the_read(self):
        reader = meters.MeterListReader(None)
        reader.start()
        reader.on_frame(self._frame(0, 16, 13, fp=1))
        reader.on_frame(self._frame(13, 0, 13, fp=2))
        self.assertEqual(reader.phase, meters.MeterListReader.FAILED)

    def test_an_empty_page_that_claims_more_left_fails(self):
        reader = meters.MeterListReader(None)
        reader.start()
        reader.on_frame(self._frame(0, 5, 0))
        self.assertEqual(reader.phase, meters.MeterListReader.FAILED)

    def test_a_malformed_page_fails_instead_of_raising(self):
        import codec

        reader = meters.MeterListReader(None)
        reader.start()
        frame = codec.Frame(type=proto_v1.MSG_METER_DESC, flags=0, seq=0, payload=b"\x00")
        self.assertTrue(reader.on_frame(frame))
        self.assertEqual(reader.phase, meters.MeterListReader.FAILED)

    def test_frames_of_other_types_are_not_ours(self):
        import codec

        reader = meters.MeterListReader(None)
        reader.start()
        frame = codec.Frame(type=codec.MSG_PONG, flags=0, seq=0, payload=b"")
        self.assertFalse(reader.on_frame(frame))


class TestTransportMeterPath(unittest.TestCase):
    """§19 through the real transport: a v1 module lists meters, a v0 one must not."""

    def _run(self, model_version: int, v1: bool, seconds: float = 2.5):
        import time

        import demo_module as dm
        import transport as tr

        seen = {"meters": [], "list": [], "errors": []}
        cbs = tr.TransportCallbacks(
            on_connection=lambda ok, port: None,
            on_pong=lambda v: None,
            on_volume=lambda v: None,
            on_meters=seen["meters"].append,
            on_event=lambda e: None,
            on_log=lambda lg: None,
            on_stats=lambda s: None,
            on_error=seen["errors"].append,
            on_meter_list=seen["list"].append,
        )
        mod, factory, find_port, _ = dm.make_demo_transport_hooks(
            dm.FakeModule(model_version=model_version, v1_handshake=v1)
        )
        t = tr.PultTransport(cbs, serial_factory=factory, find_port=find_port)
        try:
            t.start()
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                time.sleep(0.02)
            return seen, t._meter_read_wanted, t._meter_reader.phase
        finally:
            t.stop()

    def test_v1_module_declares_the_list_and_names_the_readings(self):
        seen, wanted, phase = self._run(model_version=1, v1=True)
        self.assertTrue(seen["list"], "the meter list must be read")
        # The pult's own list plus the three Mono readings the module declares.
        self.assertEqual(seen["list"][0]["count"],
                         len(meters.PUBLISHED_METERS) + len(demo_module.MONO_METERS))
        self.assertEqual(seen["list"][0]["missing"], [])
        self.assertEqual(phase, meters.MeterListReader.DONE)
        self.assertFalse(wanted)

        named = [m for m in seen["meters"] if m.get("block")]
        self.assertTrue(named, "block readings must be named")
        block = named[-1]["block"]
        self.assertIn("agc2.gain_low_db", block)
        self.assertIn("limiter.clips_total", block)
        # The subscription carries BLOCK_METERS only once the ids are known.
        self.assertTrue(named[-1]["mask"] & proto_v1.STREAM_BLOCK_METERS)

    def test_v0_module_keeps_levels_and_stays_quiet(self):
        """A v0 build does not know METER_DESC; that is not an error to report."""
        seen, wanted, phase = self._run(model_version=0, v1=False)
        self.assertEqual(seen["list"], [], "no meter list on a v0 build")
        self.assertEqual(seen["errors"], [], "an unknown message is not a warning")
        self.assertFalse(wanted)
        self.assertEqual(phase, meters.MeterListReader.IDLE)
        self.assertTrue(seen["meters"], "levels must keep flowing")
        self.assertFalse(any(m.get("block") for m in seen["meters"]))


if __name__ == "__main__":
    unittest.main()

if __name__ == "__main__":
    unittest.main()
