"""Published meter ids of DFE v1.0.0-rc2 §19.1, and the book that resolves them.

§19.1 fixes the **names** of the meters the pult draws, while their numbers stay
per-session (§19): the module numbers its meters, the host asks for the list with
``GET_METER_DESC``, and every reading in ``BLOCK_METERS`` arrives as
``(index, 4 bytes)``. So a widget is built from the id, never from the number.

What §19.1 says, and what this module therefore does:

* AGC2, multiband, limiter and LUFS have **no stream of their own**. They arrive in
  ``BLOCK_METERS`` (subscribe bit 6), each under its own id. Bits 1–4 stay reserved.
* ``kind``, ``unit``, ``min``, ``max`` and ``value_type`` are still declared by the
  module in ``METER_DESC``, and **those values win**; the table gives the expected
  ones, and the pult builds a widget by id without having to check ``kind``.
* Values are f32 (§20) with NaN meaning "no data", except the one u32 counter.
* ``limiter.clips_total`` is the counter the clip widget uses: u32, counted by the
  firmware from load, differences modulo 2^32 with the first reading of a boot (or
  of a new subscription) as the base. ``limiter.safety_clips`` is the block's
  internal f32 counter, for display only — on ESP32-S3 a float stops telling +1
  apart past 2^24, so it cannot be differenced.
* The multiband list is always 18 entries regardless of ``quality``; bands beyond
  the current band count arrive neutral (input and output −120, reduction 0) and
  the pult draws them empty rather than dropping them.
* LUFS has momentary, short-term and a station estimate; integrated (I) is not
  transmitted, and the widget must not pass the station estimate off as I.

This module is data and arithmetic only: no port, no thread, no clock of its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import proto_v1

#: §19.1: ``multiband`` always declares this many bands, whatever ``quality`` is.
MULTIBAND_BANDS = 6
#: §19.1: bands beyond the active count arrive neutral, and the pult draws them empty.
NEUTRAL_LEVEL_DB = -120.0
NEUTRAL_REDUCTION_DB = 0.0
#: §19.1: ``quality`` (enum) chooses the active band count.
QUALITY_BANDS = {"eco": 3, "normal": 4, "hq": 6}


@dataclass(frozen=True)
class PublishedMeter:
    """One row of the §19.1 table."""

    meter_id: str
    kind: int
    unit: str
    min: float
    max: float
    meaning: str
    #: §19.1: only ``limiter.clips_total`` is a u32 counter; everything else is f32.
    value_type: int = proto_v1.METER_VALUE_F32

    @property
    def is_counter(self) -> bool:
        return self.value_type == proto_v1.METER_VALUE_U32


def _ids() -> Tuple[PublishedMeter, ...]:
    """The table of §19.1, in the order the document lists it."""
    rows: List[PublishedMeter] = [
        PublishedMeter("agc2.gain_low_db", proto_v1.METER_KIND_GAIN, "dB", -18.0, 18.0,
                       "фактическое усиление НЧ"),
        PublishedMeter("agc2.gain_high_db", proto_v1.METER_KIND_GAIN, "dB", -18.0, 18.0,
                       "фактическое усиление ВЧ"),
        PublishedMeter("agc2.gain_s_low_db", proto_v1.METER_KIND_GAIN, "dB", -18.0, 18.0,
                       "усиление НЧ в режиме M/S"),
        PublishedMeter("agc2.gain_s_high_db", proto_v1.METER_KIND_GAIN, "dB", -18.0, 18.0,
                       "усиление ВЧ в режиме M/S"),
    ]
    for band in range(1, MULTIBAND_BANDS + 1):
        rows.append(
            PublishedMeter(f"multiband.in_{band}_db", proto_v1.METER_KIND_LEVEL, "dBFS",
                           NEUTRAL_LEVEL_DB, 0.0, f"вход полосы {band}")
        )
    for band in range(1, MULTIBAND_BANDS + 1):
        rows.append(
            PublishedMeter(f"multiband.out_{band}_db", proto_v1.METER_KIND_LEVEL, "dBFS",
                           NEUTRAL_LEVEL_DB, 0.0, f"выход полосы {band}")
        )
    for band in range(1, MULTIBAND_BANDS + 1):
        rows.append(
            PublishedMeter(f"multiband.gr_{band}_db", proto_v1.METER_KIND_REDUCTION, "dB",
                           -24.0, 0.0, f"подавление полосы {band}")
        )
    rows += [
        PublishedMeter("limiter.gr_db", proto_v1.METER_KIND_REDUCTION, "dB", -60.0, 0.0,
                       "подавление лимитера"),
        PublishedMeter("limiter.safety_clips", proto_v1.METER_KIND_COUNTER, "", 0.0, 0.0,
                       "внутренний счётчик лимитера, f32: только для показа"),
        PublishedMeter("limiter.clips_total", proto_v1.METER_KIND_COUNTER, "", 0.0, 0.0,
                       "клипы с момента загрузки, u32 по §20",
                       value_type=proto_v1.METER_VALUE_U32),
        PublishedMeter("out.lufs_m", proto_v1.METER_KIND_COMMON, "LUFS", -120.0, 0.0,
                       "моментная громкость, 400 мс"),
        PublishedMeter("out.lufs_s", proto_v1.METER_KIND_COMMON, "LUFS", -120.0, 0.0,
                       "короткая громкость, 3 с"),
        PublishedMeter("out.lufs_station", proto_v1.METER_KIND_COMMON, "LUFS", -120.0, 0.0,
                       "оценка станции"),
        PublishedMeter("out.station_valid", proto_v1.METER_KIND_FLAG, "", 0.0, 1.0,
                       "оценка станции достоверна"),
    ]
    return tuple(rows)


#: The published table, in document order.
PUBLISHED_METERS: Tuple[PublishedMeter, ...] = _ids()

#: Full id -> row, for the pult's own lookups.
BY_ID: Dict[str, PublishedMeter] = {m.meter_id: m for m in PUBLISHED_METERS}

#: §19.1: ``out.norm_*`` and ``out.night_gain_db`` are deliberately **not** pinned
#: by the table ("имена могут уточняться до v1.0.0"), so they are not here.
UNPINNED_PREFIXES: Tuple[str, ...] = ("out.norm_", "out.night_gain")


# Optional D-165 readings. Never report these missing on pre-Mono devices.
# Optional descriptors. Keep the default firmware fixture unchanged.
ADAPTIVE_METERS = tuple(
    PublishedMeter(f"adaptive_eq.{key}_{i}_db", kind, "dB", -6., upper, key)
    for key, kind, upper in (("gain", proto_v1.METER_KIND_GAIN, 6.),
                             ("held", proto_v1.METER_KIND_REDUCTION, 0.))
    for i in range(1, 6)
)
BY_ID.update((m.meter_id, m) for m in ADAPTIVE_METERS)

PEAK_METERS = (
    PublishedMeter("prelimiter.gr_low_db", 2, "dB", -12., 0., "Low reduction"),
    PublishedMeter("prelimiter.gr_high_db", 2, "dB", -12., 0., "High reduction"),
    PublishedMeter("clipper.cut_db", 2, "dB", -40., 0., "Peak cut"),
    PublishedMeter("clipper.boost_db", 3, "dB", -20., 20., "Current boost"),
)
CARD_METERS = PEAK_METERS + (
    PublishedMeter("stereo.in_db", 1, "dB", -40., 10., "Input width"),
    PublishedMeter("stereo.gain_db", 3, "dB", -20., 6.1, "Width change"),
    PublishedMeter("bass_punch.hit_db", 3, "dB", 0., 12., "Hit"),
    PublishedMeter("bass_punch.auto_pct", 3, "%", 0., 100., "Auto"),
)
BY_ID.update((m.meter_id, m) for m in CARD_METERS)

MONO_IDS = ("mono.corr", "mono.loss_db", "mono.flipped")


def published(meter_id: str) -> Optional[PublishedMeter]:
    """The §19.1 row for ``meter_id``, or None when the id is not pinned."""
    return BY_ID.get(meter_id)


def agc_ids() -> Tuple[str, str, str, str]:
    """``gain_low``, ``gain_high``, then the M/S pair (§19.1)."""
    return ("agc2.gain_low_db", "agc2.gain_high_db",
            "agc2.gain_s_low_db", "agc2.gain_s_high_db")


def multiband_ids(kind: str) -> Tuple[str, ...]:
    """``in``/``out``/``gr`` ids for the six bands, in band order."""
    if kind not in ("in", "out", "gr"):
        raise ValueError(f"kind must be in/out/gr, got {kind!r}")
    return tuple(f"multiband.{kind}_{band}_db" for band in range(1, MULTIBAND_BANDS + 1))


def lufs_ids() -> Tuple[str, str, str]:
    """Momentary, short-term and the station estimate; integrated is not sent."""
    return ("out.lufs_m", "out.lufs_s", "out.lufs_station")


CLIP_COUNTER_ID = "limiter.clips_total"
CLIP_DISPLAY_ID = "limiter.safety_clips"
LIMITER_GR_ID = "limiter.gr_db"
STATION_VALID_ID = "out.station_valid"


def bands_for_quality(quality: Optional[str]) -> int:
    """Active band count from the ``quality`` parameter (§19.1: 3 / 4 / 6).

    Unknown or absent ``quality`` means "draw everything the module sent": the
    list is always 18 entries, and the tail arrives neutral, so showing six is
    never wrong — it is only less pretty than collapsing the empty ones.
    """
    if quality is None:
        return MULTIBAND_BANDS
    return QUALITY_BANDS.get(str(quality), MULTIBAND_BANDS)


@dataclass(frozen=True)
class MeterReading:
    """One decoded BLOCK_METERS pair, already resolved to its published id."""

    meter_id: str
    index: int
    #: ``None`` is §20 "no data" (NaN): block off, bypass, nothing measured.
    #: A u32 counter is an ``int`` here, not a float, so it stays exact.
    value: Optional[float]
    value_type: int

    @property
    def is_no_data(self) -> bool:
        return self.value is None


class MeterBook:
    """Resolves meter numbers to §19.1 ids and keeps the counter baseline.

    The book is fed the meter list once per session (or when ``meters_fp`` moves)
    and then every ``BLOCK_METERS`` frame. It is deliberately tolerant of a module
    that sends a meter the pult does not know: that reading is kept under its
    number but carries no id, so nothing in the UI is silently mislabelled.
    """

    def __init__(self) -> None:
        self._by_index: Dict[int, proto_v1.MeterRecord] = {}
        self._meters_fp: Optional[int] = None
        # §20: base of the counter, and the boot it belongs to.
        self._clip_base: Optional[int] = None
        self._clip_boot_id: Optional[int] = None
        self._clip_total: int = 0
        self._clip_seen: Optional[int] = None

    # ---- the meter list (§19) -------------------------------------------

    @property
    def meters_fp(self) -> Optional[int]:
        return self._meters_fp

    @property
    def ids(self) -> Tuple[str, ...]:
        """Meter ids in number order, as the module declared them."""
        return tuple(
            self._by_index[i].meter_id for i in sorted(self._by_index)
        )

    def load(self, records: Iterable[proto_v1.MeterRecord], meters_fp: int) -> None:
        """Install a complete meter list for this session (§19)."""
        self._by_index = {rec.index: rec for rec in records}
        self._meters_fp = int(meters_fp) & 0xFFFFFFFF
        # A new list is a new numbering (§19), so the counter base is void.
        self.reset_counter_base()

    def clear(self) -> None:
        """Session ended: forget numbers and the counter base (§20)."""
        self._by_index = {}
        self._meters_fp = None
        self.reset_counter_base()
        self._clip_total = 0
        self._clip_seen = None

    def record_for(self, index: int) -> Optional[proto_v1.MeterRecord]:
        return self._by_index.get(index)

    def items(self) -> Tuple[Tuple[int, proto_v1.MeterRecord], ...]:
        """``(index, record)`` in number order, for mask building (§18, §19)."""
        return tuple((i, self._by_index[i]) for i in sorted(self._by_index))

    def missing_from(self, expected: Sequence[str] = ()) -> List[str]:
        """Published ids the module does not declare, for a one-line warning."""
        present = set(self.ids)
        return [meter_id for meter_id in expected if meter_id not in present]

    # ---- readings (§20) --------------------------------------------------

    def decode(self, frame: proto_v1.MetersFrame) -> Dict[str, MeterReading]:
        """Named readings of one BLOCK_METERS frame, by published id.

        A pair whose meter number the module never declared is skipped: there is
        no id to draw it under, and guessing by position would put a value on the
        wrong widget. A u32 counter is converted with :func:`proto_v1.meter_value`
        and the clip counter additionally goes through :meth:`note_clip_counter`.
        """
        out: Dict[str, MeterReading] = {}
        for pair in frame.block:
            rec = self._by_index.get(pair.index)
            if rec is None:
                continue
            if proto_v1.meter_is_no_data(pair.bits, rec.value_type):
                out[rec.meter_id] = MeterReading(
                    meter_id=rec.meter_id, index=pair.index, value=None,
                    value_type=rec.value_type,
                )
                continue
            value = proto_v1.meter_value(pair.bits, rec.value_type)
            # A u32 counter stays an int: casting it to float would lose the
            # exact value past 2^24, which is precisely why §19.1 forbids
            # differencing the f32 `safety_clips` and mandates `clips_total`.
            if rec.value_type == proto_v1.METER_VALUE_U32:
                value = int(value) & 0xFFFFFFFF
            else:
                value = float(value)
            out[rec.meter_id] = MeterReading(
                meter_id=rec.meter_id, index=pair.index, value=value,
                value_type=rec.value_type,
            )
            if rec.meter_id == CLIP_COUNTER_ID and rec.value_type == proto_v1.METER_VALUE_U32:
                self.note_clip_counter(int(value) & 0xFFFFFFFF)
        return out

    # ---- the clip counter (§19.1, §20) -----------------------------------

    def reset_counter_base(self) -> None:
        """§20: a new subscription or a new boot makes the next reading the base."""
        self._clip_base = None

    def note_boot(self, boot_id: Optional[int]) -> None:
        """§20: a new ``boot_id`` means the counter started over."""
        if boot_id is None:
            return
        if self._clip_boot_id is not None and int(boot_id) != self._clip_boot_id:
            self._clip_base = None
            self._clip_total = 0
        self._clip_boot_id = int(boot_id)

    def note_clip_counter(self, raw: int) -> None:
        """Fold one u32 reading into the running total (§20).

        The first reading after a subscription or a boot is the **base**, not a
        delta: the counter has been running since load, and counting its absolute
        value as new clips would report every clip since power-on as fresh.
        """
        raw &= 0xFFFFFFFF
        self._clip_seen = raw
        if self._clip_base is None:
            self._clip_base = raw
            return
        self._clip_total += proto_v1.counter_delta(
            raw, self._clip_base, 0, 0
        )
        self._clip_base = raw

    @property
    def clips_total(self) -> int:
        """Clips counted since the base reading of this subscription/boot."""
        return self._clip_total

    @property
    def clips_raw(self) -> Optional[int]:
        """The last raw counter value, for a support log; None before any reading."""
        return self._clip_seen



def plain_readings(readings: Dict[str, MeterReading]) -> Dict[str, Optional[float]]:
    """``id -> value`` with every reading flattened, so it can go into JS state.

    A u32 counter stays an ``int``: casting it to float would lose the exact value
    past 2^24, which is the very reason §19.1 mandates ``clips_total`` for counting.
    """
    return {meter_id: reading.value for meter_id, reading in readings.items()}

# ---- widget-shaped views ---------------------------------------------------
#
# The pult draws four things from BLOCK_METERS. These helpers turn the flat
# readings into exactly the shape each widget needs, so the bridge and the UI do
# not each re-invent the id lists.


@dataclass(frozen=True)
class AgcView:
    """§19.1 AGC2: the L/R pair and the M/S pair, each with its own sign."""

    gain_low_db: Optional[float]
    gain_high_db: Optional[float]
    gain_s_low_db: Optional[float]
    gain_s_high_db: Optional[float]

    @classmethod
    def from_readings(cls, readings: Dict[str, MeterReading]) -> "AgcView":
        low, high, s_low, s_high = agc_ids()
        return cls(
            gain_low_db=_value(readings, low),
            gain_high_db=_value(readings, high),
            gain_s_low_db=_value(readings, s_low),
            gain_s_high_db=_value(readings, s_high),
        )


@dataclass(frozen=True)
class MultibandBand:
    """One band of §19.1: level in, level out, reduction."""

    in_db: Optional[float]
    out_db: Optional[float]
    gr_db: Optional[float]

    @property
    def is_neutral(self) -> bool:
        """A band past the active count: −120 in and out, 0 reduction (§19.1)."""
        return (
            self.in_db is not None and self.out_db is not None and self.gr_db is not None
            and self.in_db <= NEUTRAL_LEVEL_DB and self.out_db <= NEUTRAL_LEVEL_DB
            and self.gr_db >= NEUTRAL_REDUCTION_DB
        )


@dataclass(frozen=True)
class MultibandView:
    """§19.1 multiband: always six bands, the tail neutral past ``quality``."""

    bands: Tuple[MultibandBand, ...]
    active_bands: int

    @classmethod
    def from_readings(
        cls, readings: Dict[str, MeterReading], quality: Optional[str] = None
    ) -> "MultibandView":
        ins = multiband_ids("in")
        outs = multiband_ids("out")
        grs = multiband_ids("gr")
        bands = tuple(
            MultibandBand(
                in_db=_value(readings, ins[i]),
                out_db=_value(readings, outs[i]),
                gr_db=_value(readings, grs[i]),
            )
            for i in range(MULTIBAND_BANDS)
        )
        return cls(bands=bands, active_bands=bands_for_quality(quality))


@dataclass(frozen=True)
class LimiterView:
    """§19.1 limiter: reduction for the meter, the firmware counter for the widget."""

    gr_db: Optional[float]
    #: §19.1: the widget counts with ``clips_total`` (u32), never ``safety_clips``.
    clips_total: int
    #: The block's own f32 counter, for display only — it cannot be differenced.
    safety_clips_display: Optional[float]

    @classmethod
    def from_readings(
        cls, readings: Dict[str, MeterReading], clips_total: int
    ) -> "LimiterView":
        return cls(
            gr_db=_value(readings, LIMITER_GR_ID),
            clips_total=int(clips_total),
            safety_clips_display=_value(readings, CLIP_DISPLAY_ID),
        )


@dataclass(frozen=True)
class LufsView:
    """§19.1 LUFS: momentary, short-term, station estimate and its validity.

    Integrated loudness is **not** transmitted in v1.0, so there is no field for
    it and the widget must not present the station estimate as I.
    """

    momentary: Optional[float]
    short_term: Optional[float]
    station: Optional[float]
    station_valid: bool

    @classmethod
    def from_readings(cls, readings: Dict[str, MeterReading]) -> "LufsView":
        m, s, st = lufs_ids()
        valid = _value(readings, STATION_VALID_ID)
        return cls(
            momentary=_value(readings, m),
            short_term=_value(readings, s),
            station=_value(readings, st),
            station_valid=bool(valid) if valid is not None else False,
        )


def _value(readings, meter_id: str) -> Optional[float]:
    """The value of one reading, from a MeterReading or a plain mapping.

    The transport keeps MeterReading objects while it works, but everything
    that reaches the bridge state must be JSON-safe, so the same views are
    used on both shapes: a bare value is taken as-is, a reading by its value.
    """
    reading = readings.get(meter_id)
    if reading is None:
        return None
    if isinstance(reading, MeterReading):
        return reading.value
    return reading


def mask_for(meter_ids: Sequence[str], book: "MeterBook") -> bytes:
    """§18/§19: the ``mask`` tail of ``SUBSCRIBE`` for these ids.

    ``mask`` is a bitmap over meter **numbers**, so it can only be built once the
    module has declared its list: bit 0 of the first byte is meter 0. An id the
    module does not declare cannot be selected and is skipped — the caller can
    see that with :meth:`MeterBook.missing_from`.
    """
    wanted = set(meter_ids)
    indexes = [
        index for index, rec in book.items() if rec.meter_id in wanted
    ]
    if not indexes:
        # §18: mask_len is 1..32, so an empty tail is not legal; one zero byte
        # selects nothing, which is what "no published meter is present" means.
        return b"\x00"
    length = max(indexes) // 8 + 1
    mask = bytearray(length)
    for index in indexes:
        mask[index // 8] |= 1 << (index % 8)
    return bytes(mask)

# ---- reading the meter list (§19) ------------------------------------------


class MeterListReader:
    """Collect the paged ``METER_DESC`` list of one session (§19).

    The list does not fit one frame (the published set alone is 29 records of
    ~30 bytes), so the module pages it by ``first_index`` and reports
    ``meters_left``. The reader walks those pages and hands the complete list to
    :class:`MeterBook`, which is the only place that knows about ids.

    Like the other sessions it owns no port, thread or clock: the serial owner
    feeds frames, ticks it and passes a ``send`` callable.
    """

    IDLE = "idle"
    READING = "reading"
    DONE = "done"
    FAILED = "failed"

    def __init__(self, on_done, *, max_pages: int = 64) -> None:
        self._on_done = on_done
        self._max_pages = int(max_pages)
        self.phase = self.IDLE
        self.records = []
        self.meters_fp = None
        self._next = 0
        self._pages = 0

    def start(self) -> bytes:
        """Begin a read; returns the first ``GET_METER_DESC`` payload."""
        self.phase = self.READING
        self.records = []
        self.meters_fp = None
        self._next = 0
        self._pages = 0
        return proto_v1.encode_get_meter_desc(0, 0)

    @property
    def page_count(self) -> int:
        """Pages taken so far, so a caller can tell a new page from a repeat."""
        return self._pages

    def stop(self) -> None:
        self.phase = self.IDLE
        self.records = []
        self.meters_fp = None
        # A stale page count would make the next read look like "a page just
        # arrived" to the transport and repeat the first request at once.
        self._next = 0
        self._pages = 0

    def wants_page(self):
        """The payload for the next page, or None when the read is finished."""
        if self.phase != self.READING:
            return None
        return proto_v1.encode_get_meter_desc(self._next, 0)

    def on_frame(self, frame) -> bool:
        """Consume one ``METER_DESC`` page. Returns True when it was ours."""
        if self.phase != self.READING:
            return False
        if frame.type != proto_v1.MSG_METER_DESC:
            return False
        try:
            page = proto_v1.decode_meter_desc(frame.payload)
        except proto_v1.ProtoDecodeError:
            self.phase = self.FAILED
            return True

        if page.first_index != self._next:
            # Not the page we asked for: a late reply, ignore it and wait.
            return True
        if self.meters_fp is None:
            self.meters_fp = page.meters_fp
        elif page.meters_fp != self.meters_fp:
            # §19: the list moved between pages, so the read is not consistent.
            self.phase = self.FAILED
            return True

        self.records.extend(page.records)
        self._next = page.first_index + page.count
        self._pages += 1

        if page.count == 0 and page.meters_left > 0:
            # A page that carries nothing but claims more left cannot progress.
            self.phase = self.FAILED
            return True
        if page.meters_left == 0:
            self._finish()
            return True
        if self._pages >= self._max_pages:
            self.phase = self.FAILED
            return True
        return True

    def _finish(self) -> None:
        self.phase = self.DONE
        if self._on_done is not None:
            self._on_done(tuple(self.records), self.meters_fp)


# ---- sanity check used by the pult at connect time --------------------------


def missing_published(readings: Dict[str, MeterReading]) -> List[str]:
    """Published ids that produced no reading in this frame.

    §20 lets a stream be absent ("если в потоке нечего передать, модуль не ставит
    его бит"), so this is information, not an error: the widget draws "—".
    """
    return [m.meter_id for m in PUBLISHED_METERS if m.meter_id not in readings]
