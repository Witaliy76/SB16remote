"""In-process fake SB16 module for --demo (no real serial / COM drivers).

Mirrors firmware v0 behaviour from the firmware ``pult.c`` and PROTOCOL.md §3.0.
With ``model_version=1`` it also answers the v0.1 model messages of §3.2.1-3.2.4
(CAPS / DESC / STATE), built from ``demo_chain`` — which is a copy of the real
block descriptor tables, not invented data. ``model_version=0`` is the switch
back to today's firmware: GET_CAPS and friends stay unknown and unanswered, so
the host's v0 path is exercised exactly as before.

The firmware-side module simulator is a read-only reference only.
"""

from __future__ import annotations

import math
import struct
import threading
import time
from typing import Callable, List, Optional

import codec
import demo_chain
import demo_signal
import meters as meters_registry
import proto_v1
from volume_ui import clamp_balance_core, clamp_volume_cdb_core

# Match pult.c PULT_PROTO_VERSION / PULT_FW_*
DEMO_PROTO = 0

# Protocol version the demo reports when it emulates v0.1 (§3.2).
DEMO_PROTO_V01 = 1

# Feature bits the v0.1 demo claims. EQ_CURVE is not emulated. A v1 handshake
# answers SET_PARAM with ACK then PARAM; that is not part of these v0.1 bits.
DEMO_FEATURES_V01 = codec.FEAT_STATE | codec.FEAT_ENUM_ITEMS | codec.FEAT_METERS

SILENCE_CDB = codec.SILENCE_CDB

#: Meters of the Mono block, as firmware 0.2.0 declares them: ranges from
#: blocks/mono/mono.cpp (kMeters), kinds from mr_kind_for_id(), which knows no
#: ``mono.*`` id and answers "general" even for the flag.
MONO_METERS = (
    meters_registry.PublishedMeter(
        "mono.corr", proto_v1.METER_KIND_COMMON, "", -1.0, 1.0, "корреляция L/R"),
    meters_registry.PublishedMeter(
        "mono.loss_db", proto_v1.METER_KIND_COMMON, "dB", -60.0, 0.0, "потери в моно"),
    meters_registry.PublishedMeter(
        "mono.flipped", proto_v1.METER_KIND_COMMON, "", 0.0, 1.0, "R инвертирован"),
)

# Deterministic demo device presets (§26), only when FEAT_PRESET_STORAGE is on.
DEMO_PRESET_A_ID = bytes(range(0x10, 0x20))
DEMO_PRESET_B_ID = bytes(range(0x20, 0x30))
DEMO_PRESET_MAX = 16
DEMO_PRESET_MAX_SIZE = 8192
DEMO_USER_IDS = tuple(bytes([i]) * 16 for i in range(1, 4))
DEMO_FACTORY_IDS = {DEMO_PRESET_A_ID, DEMO_PRESET_B_ID} | {
    (b"dfepreset" + name).ljust(16, b"\0") for name in (b"default", b"flat", b"gentle")
}


def _demo_preset_body_a() -> bytes:
    rec = proto_v1.PresetContentFrame(
        records=(
            proto_v1.PresetContentRecord(type=1, name="tone", on=1),
            proto_v1.PresetContentRecord(type=2, name="tone.ls_gain", value=2.0),
            proto_v1.PresetContentRecord(type=3, name="tone.hs_gain"),
        )
    )
    return proto_v1.encode_preset_content(rec)


def _demo_preset_body_b() -> bytes:
    rec = proto_v1.PresetContentFrame(
        records=(
            proto_v1.PresetContentRecord(type=1, name="agc2", on=1),
            proto_v1.PresetContentRecord(type=2, name="agc2.amount", value=55.0),
        )
    )
    return proto_v1.encode_preset_content(rec)


def _pack_preset_list_page(
    first_index: int,
    items: List[tuple],
    left: int,
) -> bytes:
    payload = struct.pack(
        "<HHHIH",
        first_index,
        len(items),
        left,
        DEMO_PRESET_MAX_SIZE,
        DEMO_PRESET_MAX,
    )
    for preset_id, name in items:
        name_b = name.encode("utf-8")
        payload += preset_id + bytes([len(name_b)]) + name_b
    return payload


def _pack_preset_data(
    preset_id: bytes, total: int, offset: int, chunk: bytes
) -> bytes:
    return preset_id + struct.pack("<II", total, offset) + chunk


def _f32_bits(value: float) -> int:
    """The 4 bytes of a meter reading as an int, NaN included (§20)."""
    return struct.unpack("<I", struct.pack("<f", float(value)))[0]


def _build_meter_records(slot_names):
    """The §19.1 table as ``METER_DESC`` records, numbered 0..N-1.

    The slot comes from the id's own prefix. Numbers are per-session (§19.1), so
    the order carries no meaning; Mono goes first, like its slot in the chain.
    """
    slots = {name: i for i, name in enumerate(slot_names)}
    published_meters = meters_registry.PUBLISHED_METERS
    if "adaptive_eq" in slots:
        published_meters = meters_registry.ADAPTIVE_METERS + published_meters
    if "mono" in slots:
        published_meters = MONO_METERS + published_meters
    if "stereo" in slots:
        published_meters = tuple(m for m in meters_registry.CARD_METERS
                                 if m.meter_id.split(".")[0] in slots) + published_meters
    records = []
    for index, published in enumerate(published_meters):
        slot = slots.get(published.meter_id.split(".", 1)[0], 0)
        records.append(
            proto_v1.MeterRecord(
                index=index,
                slot=slot,
                kind=published.kind,
                value_type=published.value_type,
                min=published.min,
                max=published.max,
                meter_id=published.meter_id,
                unit=published.unit,
                extra_tlvs=(),
            )
        )
    return tuple(records)


def _slot_block_flags(slot_name: str) -> int:
    present = proto_v1.SLOT_FLAG_PRESENT | proto_v1.SLOT_FLAG_ENABLED
    if slot_name in ("limiter", "out"):
        return present
    return (
        present
        | proto_v1.SLOT_FLAG_IS_BLOCK
        | proto_v1.SLOT_FLAG_CAN_DISABLE
        | proto_v1.SLOT_FLAG_PERSISTED
    )


def _expected_revision(tail: bytes) -> Optional[int]:
    """The only TLV SET_PARAM allows is one EXPECTED_REVISION (§10)."""
    if not tail:
        return None
    if (
        len(tail) != 6
        or tail[0] != proto_v1.TLV_EXPECTED_REVISION
        or tail[1] != 4
    ):
        raise ValueError("tlv")
    return struct.unpack_from("<I", tail, 2)[0]


def _parse_set_param(payload: bytes):
    """Return (kind, index, layout_fp, param_id, value, tail)."""
    if not payload:
        raise ValueError("empty")
    form = payload[0]
    if form == 0:
        if len(payload) < 11:
            raise ValueError("short")
        index, layout_fp = struct.unpack_from("<HI", payload, 1)
        value = struct.unpack_from("<f", payload, 7)[0]
        return "index", int(index), int(layout_fp), None, float(value), payload[11:]
    if form == 1:
        if len(payload) < 2:
            raise ValueError("short")
        id_len = payload[1]
        end = 2 + id_len
        if id_len < 1 or len(payload) < end + 4:
            raise ValueError("short")
        param_id = payload[2:end].decode("utf-8")
        value = struct.unpack_from("<f", payload, end)[0]
        return "id", None, None, param_id, float(value), payload[end + 4:]
    raise ValueError("form")


class FakeModule:
    """Protocol v0 responder: PING/PONG, ACK, SUBSCRIBE, METERS, SET_VOLUME→VOLUME, EVENT, LOG."""

    def __init__(
        self,
        *,
        clock: Optional[Callable[[], float]] = None,
        volume_on_subscribe: bool = False,
        model_version: int = 1,
        values: Optional[List[float]] = None,
        v1_handshake: bool = False,
        demo_admin: bool = False,
        mono: bool = True,
        adaptive_eq: bool = False,
        new_cards: bool = False,
        peaks: Optional[str] = None,
    ) -> None:
        # True = firmware 0.2.0 (with Mono), False = 0.1.1, the public release.
        self.mono = bool(mono)
        self._chain = demo_chain.CHAIN if self.mono else demo_chain.CHAIN_NO_MONO
        self._fw_version = (
            demo_chain.FW_VERSION if self.mono else demo_chain.FW_VERSION_NO_MONO
        )
        self._clock = clock or time.monotonic
        self.adaptive = None
        if adaptive_eq:
            self._chain = ((demo_chain.MONO,) if self.mono else ()) + (
                demo_chain.ADAPTIVE_EQ,) + demo_chain.CHAIN_NO_MONO
            self.adaptive = demo_signal.AdaptiveDemo(self._clock())
        if adaptive_eq and self.mono and not new_cards:
            self._fw_version = "0.4.0"
        self.new_cards = new_cards
        if new_cards:
            i = demo_chain.slot_names(self._chain).index("limiter")
            self._chain = self._chain[:i] + (demo_chain.BASS_PUNCH, demo_chain.STEREO) + self._chain[i:]
        if peaks in ("all", "both", "pre", "clip"):
            i = demo_chain.slot_names(self._chain).index("limiter")
            extra = (demo_chain.PRELIMITER,) if peaks == "pre" else (demo_chain.PRELIMITER, demo_chain.CLIPPER)
            if peaks == "clip":
                extra = (demo_chain.CLIPPER,)
            self._chain = self._chain[:i] + extra + self._chain[i:]
        self.volume_on_subscribe = volume_on_subscribe
        # 0 = today's firmware (no v0.1 at all), 1 = v0.1 CAPS/DESC/STATE (§3.2).
        self.model_version = 1 if int(model_version) >= 1 else 0
        # Off by default: this is a *new* capability of the demo, and the existing
        # demo/tests expect the v0.1 PONG (protocol 1) exactly as before.
        self.v1_handshake = bool(v1_handshake)
        self.demo_admin = bool(demo_admin)
        self._lock = threading.Lock()
        self._dec = codec.SlipDecoder()
        self._tx = bytearray()
        self._seq = 0
        self._host_up = False

        self._vol_cdb = -1400
        self._mute = 0
        self._balance = 0
        self._streams = 0
        self._meter_hz = 0
        self._next_meters_at = 0.0
        self._phase = 0.0
        self._silence = False
        self._meters_stopped = False
        self._unplugged = False
        self._fmt_rate = 48000
        self._fmt_slot = 16

        # ---- v0.1 model state (§3.2) -----------------------------------
        # The parameter table and its fingerprint come from demo_chain, which is
        # a copy of the real block descriptor tables; nothing here is invented.
        self._params = demo_chain.build_params(self._chain)
        self._layout_fp = demo_chain.layout_fingerprint(self._params, self._chain)
        self._slot_count = len(self._chain)
        self._slot_flags = [
            _slot_block_flags(name) & ~proto_v1.SLOT_FLAG_ENABLED
            if name in ("prelimiter", "clipper") and peaks != "both" else _slot_block_flags(name)
            for name in demo_chain.slot_names(self._chain)
        ]
        if values is None:
            # §3.2.4: STATE carries TARGET values, so a fresh read equals the
            # defaults the block tables declare.
            self._values = [rec.default for rec in self._params]
        else:
            if len(values) != len(self._params):
                raise ValueError(
                    f"{len(values)} values for {len(self._params)} parameters"
                )
            self._values = [float(v) for v in values]
        # Test / demo faults, set from the outside (see tests/test_demo_v01.py).
        self.busy_caps_left = 0
        self.fail_desc = False
        self.unsupported_caps = False
        self.drop_caps = 0
        self.layout_fp_override: Optional[int] = None

        # ---- v1.0 handshake state (§1.3, §1.4, §2.2, §27) ----------------
        # Only used when ``v1_handshake`` is on; a v0.1 demo never answers these.
        self._boot_id = 0x1234ABCD
        self._host_session_id = 7
        self._revision = 1
        self._volume_owner = proto_v1.OWNER_SHARED
        self._session_open = False
        self._granted_role = proto_v1.ROLE_CONTROLLER
        # Faults a test can set from the outside, same style as the v0.1 ones.
        self.refuse_session: Optional[int] = None
        self._bypass_on = 0
        self._bypass_transitioning = 0
        # Optional override for tests (§6.1 feature_bits).
        self.caps_feature_bits: Optional[int] = None

        # §21: demo LOAD telemetry (host poll tests).
        self._load_mean_cdeg = 2150
        self._load_peak_cdeg = 4000
        self._load_overload_count = 0
        self._load_window_ms = 500
        self._load_poll_count = 0
        # Test hook: ids the demo rejects as READ_ONLY even when the table flag is clear.
        self._readonly_ids = set()

        # ---- meter registry (§19, §19.1, §20) ---------------------------
        # The published ids of §19.1 are what a real module declares; the demo
        # uses the same table so the widget path is exercised with the real names.
        self._meter_records = _build_meter_records(
            demo_chain.slot_names(self._chain)
        )
        self._meters_fp = proto_v1.meters_fingerprint(
            [rec.meter_id for rec in self._meter_records]
        )
        # A monotonically growing clip counter, like the firmware's (§19.1).
        self._clips_total = 0
        self._meter_frames = 0
        self._meter_phase = 0.0
        #: Meter mask of the last accepted SUBSCRIBE (§18), for tests to look at.
        self._selected = b""
        self.signal = demo_signal.InputDemo()

        # §26 in-memory preset store (demo / tests only).
        self._preset_store = {
            DEMO_PRESET_A_ID: ("Демо-A", _demo_preset_body_a()),
            DEMO_PRESET_B_ID: ("Демо-B", _demo_preset_body_b()),
        }
        self._preset_transfer: Optional[dict] = None
        self._last_commit = None
        self._active_preset = bytes(16)
        self.preset_busy = self.preset_drop_ack = 0
        self.preset_disconnect_slot = self.preset_fail_slot = 0
        self.preset_commits = 0

    @property
    def layout_fp(self) -> int:
        return self._layout_fp if self.layout_fp_override is None else self.layout_fp_override

    def set_value(self, index: int, value: float) -> None:
        """Change one target value, as a console key / preset would."""
        with self._lock:
            self._values[index] = float(value)

    # ---- demo controls (clearly separate from host UI) --------------------

    def set_silence(self, on: bool) -> None:
        with self._lock:
            self._silence = bool(on)

    def stop_meters(self, on: bool) -> None:
        with self._lock:
            self._meters_stopped = bool(on)

    def unplug(self) -> None:
        with self._lock:
            self._preset_transfer = None
            self._unplugged = True
            self._streams = 0
            self._meter_hz = 0
            self._host_up = False
            self._dec.reset_partial()
            self._tx.clear()

    def replug(self) -> None:
        with self._lock:
            self._unplugged = False
            # Next host open / first traffic will look like a new connection.

    def reboot(self) -> None:
        """Drop subscription and emit EVENT BOOTED (host must resubscribe)."""
        with self._lock:
            # A reboot returns the DSP to processed. The flag is cleared even
            # when the cable is already out and no BOOTED frame can be sent.
            self._bypass_on = 0
            self._bypass_transitioning = 0
            if self._unplugged:
                return
            self._streams = 0
            self._meter_hz = 0
            # Drop queued replies from the previous session (e.g. DSP_VOLUME echo
            # for an in-flight SET_VOLUME) so they cannot unlock the new session.
            self._tx.clear()
            self._dec.reset_partial()
            self._queue_event(codec.EVT_BOOTED)

    def format_change(self, rate_hz: int = 48000, slot_bits: int = 16) -> None:
        with self._lock:
            if self._unplugged:
                return
            self._fmt_rate = int(rate_hz)
            self._fmt_slot = int(slot_bits)
            self._queue_format_changed()

    def console_volume_key(self, delta_db: float = 1.0) -> None:
        """Simulate console volume key → DSP_VOLUME notify (no host SET_VOLUME)."""
        with self._lock:
            if self._unplugged:
                return
            self._vol_cdb = clamp_volume_cdb_core(
                self._vol_cdb + int(round(delta_db * 100))
            )
            self._queue_volume()

    def inject_log(self, level: int = 2, text: str = "demo log") -> None:
        with self._lock:
            if self._unplugged:
                return
            # Same tag as the real module: 0x20 in v1.0, 0x31 in v0.
            tag = proto_v1.TLV_TEXT if self.v1_handshake else codec.TLV_TEXT
            tlv = bytes([tag, len(text.encode("utf-8"))]) + text.encode("utf-8")
            self._queue_frame(codec.MSG_LOG, bytes([level]) + tlv)

    # ---- serial-facing API ------------------------------------------------

    def on_host_connected(self) -> None:
        with self._lock:
            if self._unplugged:
                return
            if not self._host_up:
                self._host_up = True
                self._queue_event(codec.EVT_BOOTED)

    def feed_from_host(self, data: bytes) -> None:
        with self._lock:
            if self._unplugged:
                return
            for byte in data:
                frame = self._dec.feed(byte)
                if frame is not None:
                    self._handle_frame(frame)

    def tick(self, now: Optional[float] = None) -> None:
        now = self._clock() if now is None else now
        with self._lock:
            if self._unplugged or not self._host_up:
                return
            if self._meters_stopped:
                return
            if (self._streams & (codec.STREAM_LEVELS | proto_v1.STREAM_BLOCK_METERS)) == 0 \
                    or self._meter_hz == 0:
                return
            if now < self._next_meters_at:
                return
            period = 1.0 / float(self._meter_hz)
            self._next_meters_at = now + period
            self._phase += 0.15
            if self._silence:
                pl = pr = rl = rr = SILENCE_CDB
            else:
                lvl = -1800 + int(900 * math.sin(self._phase))
                pl = max(-4800, min(0, lvl))
                pr = max(-4800, min(0, lvl - 80))
                rl = max(-4800, min(0, lvl - 400))
                rr = max(-4800, min(0, lvl - 480))
            mask = self._streams & (proto_v1.STREAM_LEVELS | proto_v1.STREAM_BLOCK_METERS)
            if mask & proto_v1.STREAM_BLOCK_METERS:
                payload = proto_v1.encode_meters(
                    mask,
                    peak_l=pl, peak_r=pr, rms_l=rl, rms_r=rr,
                    meters_fp=self._meters_fp,
                    block=self._block_pairs(),
                )
            else:
                payload = struct.pack("<Hhhhh", proto_v1.STREAM_LEVELS, pl, pr, rl, rr)
            self._queue_frame(codec.MSG_DSP_METERS, payload)

    def _block_pairs(self):
        """§20 BLOCK_METERS pairs for the current demo state, in number order."""
        self._meter_phase += 0.12
        # A clip every fourth block-meters frame, so the widget has something to
        # count and the differencing path is exercised (§19.1/§20).
        self._meter_frames += 1
        if self._meter_frames % 4 == 0:
            self._clips_total += 1
        phase = self._meter_phase
        silence = self._silence

        def level(base: float, spread: float) -> float:
            if silence:
                return float("nan")
            return base + spread * math.sin(phase)

        values = {}
        if silence:
            for meter_id in meters_registry.agc_ids():
                values[meter_id] = float("nan")
        else:
            values["agc2.gain_low_db"] = level(1.5, 3.0)
            values["agc2.gain_high_db"] = level(1.0, 2.5)
            values["agc2.gain_s_low_db"] = level(0.5, 1.5)
            values["agc2.gain_s_high_db"] = level(0.4, 1.2)

        bands = int(self._values_tuned_bands())
        for band in range(1, meters_registry.MULTIBAND_BANDS + 1):
            if band > bands:
                # §19.1: past the active count the values are neutral.
                values[f"multiband.in_{band}_db"] = meters_registry.NEUTRAL_LEVEL_DB
                values[f"multiband.out_{band}_db"] = meters_registry.NEUTRAL_LEVEL_DB
                values[f"multiband.gr_{band}_db"] = meters_registry.NEUTRAL_REDUCTION_DB
            else:
                offset = 3.0 * (band - 1)
                values[f"multiband.in_{band}_db"] = level(-12.0 - offset, 2.0)
                values[f"multiband.out_{band}_db"] = level(-14.0 - offset, 2.0)
                values[f"multiband.gr_{band}_db"] = -abs(level(1.5, 1.0))

        values["limiter.gr_db"] = -abs(level(0.8, 0.6))
        values["limiter.safety_clips"] = float(self._clips_total)
        values["out.lufs_m"] = level(-18.0, 1.5)
        values["out.lufs_s"] = level(-17.0, 1.0)
        values["out.lufs_station"] = level(-16.0, 0.5)
        values["out.station_valid"] = 0.0 if silence else 1.0

        if self.new_cards and not silence and not self._bypass_on:
            # Synthetic display signal only, not a DSP algorithm.
            t = self._clock()
            params = {p.param_id: self._values[p.index] for p in self._params}
            if "prelimiter.pre_gain_db" in params:
                limit = params["prelimiter.max_reduction_db"]
                values["prelimiter.gr_low_db"] = -limit * abs(math.sin(t * 2))
                values["prelimiter.gr_high_db"] = -limit * abs(math.sin(t * 3))
            if "clipper.boost_max_db" in params:
                values["clipper.boost_db"] = max(-20, params["clipper.boost_max_db"] - 4 * abs(math.sin(t)))
                values["clipper.cut_db"] = -17 * abs(math.sin(t * 2))
            width = -9 + 4 * math.sin(t * .6)
            values["stereo.in_db"] = width
            gain = 20 * math.log10(max(.01, params["stereo.width_pct"] / 100))
            gain += (-6 - width) * params["stereo.auto_pct"] / 100
            values["stereo.gain_db"] = max(-20, min(6.1, gain))
            auto = 74 + 22 * math.sin(t / params["bass_punch.auto_s"]) if params["bass_punch.auto"] else 100
            values["bass_punch.auto_pct"] = auto
            values["bass_punch.hit_db"] = 12 * params["bass_punch.strength"] * auto / 10000 * abs(math.sin(t * (6 if params["bass_punch.hits"] else 3)))

        if self.adaptive is not None:
            enabled = self._slot_flags[int(self.mono)] & proto_v1.SLOT_FLAG_ENABLED
            params = {p.param_id.split(".", 1)[1]: self._values[p.index]
                      for p in self._params if p.param_id.startswith("adaptive_eq.")}
            values.update(self.adaptive.advance(
                self._clock(), params, silent=silence,
                unavailable=not enabled or bool(self._bypass_on),
            ))

        if self.mono:
            by_id = {rec.param_id: self._values[rec.index] for rec in self._params}
            values.update(self.signal.advance(
                self._clock(), silence,
                int(by_id["mono.mode"]), int(by_id["mono.polarity"]),
            ))

        pairs = []
        for rec in self._meter_records:
            # §18: only the meters the host asked for.
            byte = rec.index // 8
            if byte >= len(self._selected) \
                    or not self._selected[byte] & (1 << (rec.index % 8)):
                continue
            value = values.get(rec.meter_id)
            if rec.meter_id == meters_registry.CLIP_COUNTER_ID:
                pairs.append(
                    proto_v1.MeterPair(index=rec.index, bits=self._clips_total & 0xFFFFFFFF)
                )
                continue
            if value is None:
                continue
            pairs.append(proto_v1.MeterPair(index=rec.index, bits=_f32_bits(value)))
        return tuple(pairs)

    def _values_tuned_bands(self) -> int:
        """Active bands from the ``quality`` parameter (§19.1: eco 3, normal 4, hq 6)."""
        by_id = {rec.param_id: rec for rec in self._params}
        rec = by_id.get("multiband.quality")
        if rec is None or rec.index >= len(self._values):
            return meters_registry.MULTIBAND_BANDS
        names = ("eco", "normal", "hq")
        idx = int(round(self._values[rec.index]))
        if 0 <= idx < len(names):
            return meters_registry.bands_for_quality(names[idx])
        return meters_registry.MULTIBAND_BANDS

    def pop_to_host(self, size: int = 256) -> bytes:
        with self._lock:
            if not self._tx:
                return b""
            out = bytes(self._tx[:size])
            del self._tx[:size]
            return out

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "unplugged": self._unplugged,
                "streams": self._streams,
                "meter_hz": self._meter_hz,
                "vol_cdb": self._vol_cdb,
                "mute": self._mute,
                "balance": self._balance,
                "silence": self._silence,
                "meters_stopped": self._meters_stopped,
                "volume_on_subscribe": self.volume_on_subscribe,
            }

    # ---- internals --------------------------------------------------------

    def _queue_frame(self, msg_type: int, payload: bytes = b"", flags: int = 0) -> None:
        raw = codec.encode_frame(msg_type, payload, flags, self._seq)
        self._seq = (self._seq + 1) & 0xFF
        self._tx.extend(raw)

    def _queue_ack(self, for_seq: int, result: int = codec.ACK_OK) -> None:
        self._queue_frame(codec.MSG_ACK, bytes([for_seq & 0xFF, result & 0xFF]), codec.FLAG_IS_ACK)

    def _queue_event(self, code: int, tlv: bytes = b"") -> None:
        self._queue_frame(codec.MSG_EVENT, bytes([code]) + tlv)

    def _queue_format_changed(self) -> None:
        rate = struct.pack("<I", self._fmt_rate)
        tlv = bytes([codec.TLV_RATE_HZ, 4]) + rate + bytes([codec.TLV_SLOT_BITS, 1, self._fmt_slot])
        self._queue_event(codec.EVT_FORMAT_CHANGED, tlv)

    def _queue_volume(self) -> None:
        if self.v1_handshake:
            # §17: 13 bytes — a v1.0 host decodes volume, owner and revision together.
            self._queue_volume_owner()
            return
        payload = struct.pack("<hBbB", self._vol_cdb, self._mute, self._balance, 0)
        self._queue_frame(codec.MSG_DSP_VOLUME, payload)

    def _queue_pong(self) -> None:
        proto = (
            proto_v1.DSP_PROTO_VERSION_V1
            if self.v1_handshake
            else (DEMO_PROTO_V01 if self.model_version >= 1 else DEMO_PROTO)
        )
        payload = struct.pack(
            "<BBBH", proto, *(int(n) for n in self._fw_version.split("."))
        )
        self._queue_frame(codec.MSG_PONG, payload)

    # ---- v1.0 handshake (§1.1, §1.3, §1.4, §2.2, §27) --------------------

    def _queue_protocol_info(self) -> None:
        """§1.3: 21 bytes. Features: SESSION (§2.2) and STATE_REVISION (§3.1)."""
        features = proto_v1.PROTO_FEAT_SESSION | proto_v1.PROTO_FEAT_STATE_REVISION
        payload = struct.pack(
            "<BBBBHBHIII",
            1,                      # major
            0,                      # minor
            0,                      # patch
            0,                      # min_compatible_minor
            codec.MAX_PAYLOAD,      # max_payload 520
            4,                      # max_inflight
            1,                      # transport_bits: UART
            features,               # protocol_feature_bits
            self._host_session_id,  # session_id of this channel
            self._revision,         # state_revision
        )
        self._queue_frame(proto_v1.MSG_PROTOCOL_INFO, payload)

    def _queue_device_info(self) -> None:
        """§1.4: 24 fixed bytes, then the mandatory NAME / FW_VERSION TLVs."""
        payload = bytearray()
        payload += b"SB16DEMO-0000001"  # device_id: 16 bytes, stable across reboots
        payload += struct.pack("<I", self._boot_id)
        payload += bytes([1, 1, 1, 0])  # class DFE, max_sessions 1, active 1, flags 0
        payload += codec.encode_tlv(codec.TLV_NAME, demo_chain.DEVICE_NAME.encode("utf-8"))
        payload += codec.encode_tlv(
            codec.TLV_FW_VERSION, self._fw_version.encode("utf-8")
        )
        payload += codec.encode_tlv(codec.TLV_ENUM_ITEMS, b"SB16")  # 0x38 = MODEL here
        self._queue_frame(proto_v1.MSG_DEVICE_INFO, bytes(payload))

    def _queue_session_info(self) -> None:
        """§2.2: 12 bytes; the module ACKs SESSION_OPEN and then sends this."""
        payload = struct.pack(
            "<IBBBBI",
            self._host_session_id,
            self._granted_role,
            4,      # max_inflight
            0,      # heartbeat_s: this demo does not police liveness
            0,      # session_flags, reserved
            self._boot_id,
        )
        self._queue_frame(proto_v1.MSG_SESSION_INFO, payload)

    def _queue_volume_owner(self) -> None:
        """§27: VOLUME_OWNER is answered with DSP_VOLUME (§17), 13 bytes."""
        payload = struct.pack(
            "<hBbBII",
            self._vol_cdb,
            self._mute,
            self._balance,
            self._volume_owner,
            self._revision,
            self._host_session_id,
        )
        self._queue_frame(codec.MSG_DSP_VOLUME, payload)

    def _queue_bypass_state(self) -> None:
        payload = struct.pack(
            "<BBII",
            self._bypass_on,
            self._bypass_transitioning,
            self._revision,
            self._host_session_id,
        )
        self._queue_frame(proto_v1.MSG_BYPASS_STATE, payload)

    # ---- v0.1 model requests (§3.2.1-3.2.4) ------------------------------

    def _identity_tlvs(self) -> bytes:
        """NAME / CORE_VERSION / FW_VERSION — the three mandatory TLVs (§3.2.2)."""
        return (
            codec.encode_tlv(codec.TLV_NAME, demo_chain.DEVICE_NAME.encode("utf-8"))
            + codec.encode_tlv(
                codec.TLV_CORE_VERSION, demo_chain.CORE_VERSION.encode("utf-8")
            )
            + codec.encode_tlv(codec.TLV_FW_VERSION, self._fw_version.encode("utf-8"))
        )

    def _model_caps(self) -> codec.Caps:
        if self.caps_feature_bits is not None:
            feature_bits = int(self.caps_feature_bits)
        elif self.v1_handshake:
            feature_bits = (
                DEMO_FEATURES_V01
                | proto_v1.FEAT_EQ_CURVE
                | proto_v1.FEAT_LOAD
                | proto_v1.FEAT_METER_DESC
                | proto_v1.FEAT_BYPASS_RW
                | proto_v1.FEAT_PRESET_STORAGE
                | proto_v1.FEAT_BLOCK_DESC
                | proto_v1.FEAT_SET_BLOCK
                | proto_v1.FEAT_BLOCK_EVENT
            )
        else:
            feature_bits = DEMO_FEATURES_V01
        proto_version = (
            proto_v1.DSP_PROTO_VERSION_V1
            if self.v1_handshake
            else DEMO_PROTO_V01
        )
        return codec.Caps(
            dsp_proto_version=proto_version,
            layout_fp=self.layout_fp,
            param_count=len(self._params),
            slot_count=self._slot_count,
            feature_bits=feature_bits,
            max_rate_hz=demo_chain.MAX_RATE_HZ,
            slot_bits_mask=demo_chain.SLOT_BITS_MASK,
            name=demo_chain.DEVICE_NAME,
            core_version=demo_chain.CORE_VERSION,
            fw_version=self._fw_version,
        )

    def _handle_model_request(self, f: codec.Frame) -> None:
        if f.type == codec.MSG_DSP_GET_CAPS:
            self._handle_get_caps(f)
        elif f.type == codec.MSG_DSP_GET_DESC:
            self._handle_get_desc(f)
        else:
            self._handle_get_state(f)

    def _handle_get_caps(self, f: codec.Frame) -> None:
        if self.drop_caps > 0:
            # Test fault: behave like a v0 module and say nothing at all.
            self.drop_caps -= 1
            return
        if self.unsupported_caps:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_UNSUPPORTED)
            return
        if self.busy_caps_left > 0:
            self.busy_caps_left -= 1
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BUSY)
            return
        caps = self._model_caps()
        payload = codec.encode_caps(
            dsp_proto_version=caps.dsp_proto_version,
            layout_fp=caps.layout_fp,
            param_count=caps.param_count,
            slot_count=caps.slot_count,
            feature_bits=caps.feature_bits,
            max_rate_hz=caps.max_rate_hz,
            slot_bits_mask=caps.slot_bits_mask,
            name=caps.name,
            core_version=caps.core_version,
            fw_version=caps.fw_version,
        )
        if f.flags & codec.FLAG_WANT_ACK:
            self._queue_ack(f.seq, codec.ACK_OK)
        self._queue_frame(codec.MSG_DSP_CAPS, payload)

    def _handle_get_load(self, f: codec.Frame) -> None:
        """§21: empty GET_LOAD → LOAD (no ACK on either side in the golden vectors)."""
        if f.payload:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        caps = self._model_caps()
        if not (caps.feature_bits & proto_v1.FEAT_LOAD):
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_UNSUPPORTED)
            return
        self._load_poll_count += 1
        payload = proto_v1.encode_load(
            mean_cdeg=self._load_mean_cdeg,
            peak_cdeg=self._load_peak_cdeg,
            overload_count=self._load_overload_count,
            window_ms=self._load_window_ms,
        )
        self._queue_frame(proto_v1.MSG_LOAD, payload)

    def _handle_set_param(self, f: codec.Frame) -> None:
        """§10: ACK, then PARAM when the stored target actually changes or is clamped."""
        def fail(result: int) -> None:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, result)

        try:
            kind, index, layout_fp, param_id, value, tail = _parse_set_param(f.payload)
            expected = _expected_revision(tail)
        except ValueError:
            fail(codec.ACK_BAD_ARG)
            return
        if self._granted_role < proto_v1.ROLE_CONTROLLER:
            fail(int(proto_v1.AckResult.UNAUTHORIZED))
            return
        if not math.isfinite(value):
            fail(codec.ACK_BAD_ARG)
            return
        if kind == "index":
            if layout_fp != self.layout_fp:
                fail(int(proto_v1.AckResult.STALE_LAYOUT))
                return
            if index is None or not 0 <= int(index) < len(self._params):
                fail(codec.ACK_BAD_ARG)
                return
            slot = int(index)
        else:
            found = next((i for i, p in enumerate(self._params) if p.param_id == param_id), None)
            if found is None or proto_v1.is_service_param(param_id or ""):
                fail(codec.ACK_BAD_ARG)
                return
            slot = found
        param = self._params[slot]
        if param.param_id in self._readonly_ids or (int(param.flags) & proto_v1.PARAM_FLAG_READ_ONLY):
            fail(codec.ACK_BAD_ARG)
            return
        if expected is not None and int(expected) != int(self._revision):
            fail(int(proto_v1.AckResult.CONFLICT))
            return
        lo, hi = float(param.min), float(param.max)
        if lo > hi:
            lo, hi = hi, lo
        clamped = value < lo or value > hi
        stored = min(hi, max(lo, float(value)))
        changed = stored != float(self._values[slot])
        if changed:
            self._values[slot] = stored
            self._revision = (self._revision + 1) & 0xFFFFFFFF
        if f.flags & codec.FLAG_WANT_ACK:
            self._queue_ack(f.seq, codec.ACK_OK)
        if changed or clamped:
            self._queue_param_event(slot, stored, origin=self._host_session_id)

    def _queue_param_event(self, index: int, value: float, *, origin: int) -> None:
        payload = proto_v1.encode_param(
            int(index),
            float(value),
            self.layout_fp,
            self._revision,
            int(origin) & 0xFFFFFFFF,
        )
        self._queue_frame(proto_v1.MSG_PARAM, payload)

    def _block_desc_record_bytes(self, slot_index: int) -> bytes:
        slot_name, type_id, _params = self._chain[slot_index]
        name_b = slot_name.encode("utf-8")
        type_b = type_id.encode("utf-8")
        return (
            struct.pack("<HB", int(slot_index) & 0xFFFF, int(self._slot_flags[slot_index]) & 0xFF)
            + bytes([len(name_b)])
            + name_b
            + bytes([len(type_b)])
            + type_b
            + bytes([0])
        )

    def _handle_get_block_desc(self, f: codec.Frame) -> None:
        caps = self._model_caps()
        if not (caps.feature_bits & proto_v1.FEAT_BLOCK_DESC):
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_UNSUPPORTED)
            return
        if len(f.payload) < 4:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        first, max_count = struct.unpack_from("<HH", f.payload, 0)
        if first > self._slot_count:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        room = codec.MAX_PAYLOAD - proto_v1.BLOCK_DESC_HEADER
        page: List[bytes] = []
        used = 0
        for slot_index in range(first, self._slot_count):
            if max_count and len(page) >= max_count:
                break
            blob = self._block_desc_record_bytes(slot_index)
            if used + len(blob) > room:
                break
            page.append(blob)
            used += len(blob)
        left = self._slot_count - (first + len(page))
        header = struct.pack(
            "<HHHII",
            int(first) & 0xFFFF,
            int(len(page)) & 0xFFFF,
            int(left) & 0xFFFF,
            int(self.layout_fp) & 0xFFFFFFFF,
            int(self._revision) & 0xFFFFFFFF,
        )
        payload = header + b"".join(page)
        if f.flags & codec.FLAG_WANT_ACK:
            self._queue_ack(f.seq, codec.ACK_OK)
        self._queue_frame(proto_v1.MSG_BLOCK_DESC, payload)

    def _queue_block_event(self, slot: int) -> None:
        flags = int(self._slot_flags[int(slot)]) & 0xFF
        payload = struct.pack(
            "<HBIII",
            int(slot) & 0xFFFF,
            flags,
            int(self.layout_fp) & 0xFFFFFFFF,
            int(self._revision) & 0xFFFFFFFF,
            int(self._host_session_id) & 0xFFFFFFFF,
        )
        self._queue_frame(proto_v1.MSG_BLOCK_EVENT, payload)

    def _handle_set_block(self, f: codec.Frame) -> None:
        def fail(result: int) -> None:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, result)

        if len(f.payload) < 7:
            fail(codec.ACK_BAD_ARG)
            return
        slot, enabled = struct.unpack_from("<HB", f.payload, 0)
        layout_fp = struct.unpack_from("<I", f.payload, 3)[0]
        expected = _expected_revision(f.payload[7:])
        enabled = 1 if int(enabled) else 0
        if self._granted_role < proto_v1.ROLE_CONTROLLER:
            fail(int(proto_v1.AckResult.UNAUTHORIZED))
            return
        if int(layout_fp) != int(self.layout_fp):
            fail(int(proto_v1.AckResult.STALE_LAYOUT))
            return
        if not 0 <= int(slot) < self._slot_count:
            fail(codec.ACK_BAD_ARG)
            return
        slot_name = demo_chain.slot_names(self._chain)[int(slot)]
        if enabled == 0 and (
            slot_name in ("limiter", "out")
            or not (self._slot_flags[int(slot)] & proto_v1.SLOT_FLAG_CAN_DISABLE)
        ):
            fail(codec.ACK_BAD_ARG)
            return
        if expected is not None and int(expected) != int(self._revision):
            fail(int(proto_v1.AckResult.CONFLICT))
            return
        prev_flags = int(self._slot_flags[int(slot)])
        if enabled:
            new_flags = prev_flags | proto_v1.SLOT_FLAG_ENABLED
        else:
            new_flags = prev_flags & ~proto_v1.SLOT_FLAG_ENABLED
        changed = new_flags != prev_flags
        if changed:
            self._slot_flags[int(slot)] = new_flags
            self._revision = (self._revision + 1) & 0xFFFFFFFF
        if f.flags & codec.FLAG_WANT_ACK:
            self._queue_ack(f.seq, codec.ACK_OK)
        if changed:
            self._queue_block_event(int(slot))

    def emit_block_event(self, slot: int, *, enabled: bool, origin: int = 0) -> None:
        with self._lock:
            if not 0 <= int(slot) < self._slot_count:
                return
            flags = int(self._slot_flags[int(slot)])
            if enabled:
                flags |= proto_v1.SLOT_FLAG_ENABLED
            else:
                flags &= ~proto_v1.SLOT_FLAG_ENABLED
            self._slot_flags[int(slot)] = flags
            self._revision = (self._revision + 1) & 0xFFFFFFFF
            self._host_session_id = int(origin) & 0xFFFFFFFF
            self._queue_block_event(int(slot))

    def emit_external_param(self, index: int, value: float) -> None:
        """A change that did not come from this host (origin 0)."""
        with self._lock:
            if not 0 <= int(index) < len(self._values):
                return
            self._values[int(index)] = float(value)
            self._revision = (self._revision + 1) & 0xFFFFFFFF
            self._queue_param_event(int(index), float(value), origin=0)

    def emit_state_resync(self, reason: int = proto_v1.RESYNC_REASON_OVERFLOW) -> None:
        """§3.3 STATE_RESYNC. The host must re-read; this does not change DSP."""
        with self._lock:
            payload = bytes([proto_v1.EVT_STATE_RESYNC])
            payload += codec.encode_tlv(
                proto_v1.TLV_NAME, struct.pack("<I", self._revision & 0xFFFFFFFF)
            )
            payload += codec.encode_tlv(
                proto_v1.TLV_CORE_VERSION, bytes([int(reason) & 0xFF])
            )
            self._queue_frame(codec.MSG_EVENT, payload)

    def _handle_get_meter_desc(self, f: codec.Frame) -> None:
        """§19: paged METER_DESC, one page per request.

        The whole list is 29 records and does not fit one 520-byte frame, so this
        pages exactly like a real module: as many whole records as fit, never
        cutting one, and ``meters_left`` says what remains.
        """
        if len(f.payload) < 4:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        first, max_count = struct.unpack_from("<HH", f.payload, 0)
        if first > len(self._meter_records):
            # §19: first_index past the meter count is BAD_ARG with no answer.
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return

        room = codec.MAX_PAYLOAD - proto_v1.METER_DESC_HEADER
        page = []
        used = 0
        for rec in self._meter_records[first:]:
            if max_count and len(page) >= max_count:
                break
            size = len(proto_v1.encode_meter_record(rec))
            if used + size > room:
                break
            page.append(rec)
            used += size

        left = len(self._meter_records) - (first + len(page))
        payload = proto_v1.encode_meter_desc(
            first, left, self._meters_fp, page
        )
        if f.flags & codec.FLAG_WANT_ACK:
            self._queue_ack(f.seq, codec.ACK_OK)
        self._queue_frame(proto_v1.MSG_METER_DESC, payload)

    def _read_page_request(self, f: codec.Frame) -> Optional[tuple]:
        """Parse ``u16 first_index, u16 max_count``; ACK BAD_ARG when malformed."""
        if len(f.payload) < 4:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return None
        first, max_count = struct.unpack_from("<HH", f.payload, 0)
        if first > len(self._params):
            # §3.2.3: first_index past param_count is BAD_ARG with no answer.
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return None
        return first, max_count

    def _desc_page(self, first: int, max_count: int) -> tuple:
        """Choose one DESC page: as many whole records as §3.2.3 allows.

        The frame budget is 520 payload bytes including the header and — on the
        first page — the identity TLVs. A record is never cut, so the page ends
        at the last record that fits.
        """
        identity = self._identity_tlvs() if first == 0 else b""
        header = proto_v1.DESC_HEADER if self.v1_handshake else codec.DESC_HEADER_SIZE
        room = codec.MAX_PAYLOAD - header - len(identity)
        records: List[codec.ParamDesc] = []
        used = 0
        for rec in self._params[first:]:
            if max_count and len(records) >= max_count:
                break
            size = (
                proto_v1.desc_record_size_codec(rec)
                if self.v1_handshake
                else codec.desc_record_size(rec)
            )
            if used + size > room:
                # This record does not fit, and §3.2.3 forbids cutting it, so it
                # starts the next page. A single record larger than the whole
                # budget is a firmware defect: the caller reports FAILED.
                break
            records.append(rec)
            used += size
        return records, first + len(records)

    def _handle_get_desc(self, f: codec.Frame) -> None:
        req = self._read_page_request(f)
        if req is None:
            return
        first, max_count = req
        if self.fail_desc:
            # §3.2.3 "запись длиннее кадра": ACK FAILED, no DESC, list stops.
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_FAILED)
            return

        total = len(self._params)
        records, next_index = self._desc_page(first, max_count)
        params_left = total - next_index
        identity = dict(
            name=demo_chain.DEVICE_NAME if first == 0 else "",
            core_version=demo_chain.CORE_VERSION if first == 0 else "",
            fw_version=self._fw_version if first == 0 else "",
        )
        if self.v1_handshake:
            payload = proto_v1.encode_desc(
                first_index=first,
                params_left=params_left,
                layout_fp=self.layout_fp,
                records=records,
                **identity,
            )
        else:
            payload = codec.encode_desc(
                first_index=first,
                params_left=params_left,
                layout_fp=self.layout_fp,
                records=records,
                **identity,
            )
        if f.flags & codec.FLAG_WANT_ACK:
            self._queue_ack(f.seq, codec.ACK_OK)
        self._queue_frame(codec.MSG_DSP_DESC, payload)

    def _handle_get_state(self, f: codec.Frame) -> None:
        req = self._read_page_request(f)
        if req is None:
            return
        first, max_count = req
        total = len(self._params)
        if self.v1_handshake:
            # §9: 14-byte header, at most 126 values per frame.
            header = proto_v1.STATE_HEADER
            per_frame = proto_v1.STATE_MAX_VALUES
        else:
            # §3.2.4: 10-byte header, at most 127 values per frame.
            header = codec.DESC_HEADER_SIZE
            per_frame = 127
        limit = min(codec.MAX_PAYLOAD - header, 4 * per_frame) // 4
        if max_count:
            limit = min(limit, max_count)
        count = min(limit, total - first)
        values = self._values[first : first + count]
        params_left = total - (first + count)
        if self.v1_handshake:
            payload = proto_v1.encode_state(
                first_index=first,
                params_left=params_left,
                layout_fp=self.layout_fp,
                state_revision=self._revision,
                values=values,
            )
        else:
            payload = codec.encode_state(
                first_index=first,
                params_left=params_left,
                layout_fp=self.layout_fp,
                values=values,
            )
        if f.flags & codec.FLAG_WANT_ACK:
            self._queue_ack(f.seq, codec.ACK_OK)
        self._queue_frame(codec.MSG_DSP_STATE, payload)

    def _handle_session_open(self, f: codec.Frame) -> None:
        """§2.2: ``client_id[16] | role | name_len | name | ver_len | version | u32 caps``."""
        payload = f.payload
        name_len_at = 17
        if len(payload) < name_len_at + 1:
            self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        role = payload[16]
        name_len = payload[name_len_at]
        if role not in (proto_v1.ROLE_OBSERVER, proto_v1.ROLE_CONTROLLER, proto_v1.ROLE_ADMIN):
            self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        if not 1 <= name_len <= proto_v1.SESSION_NAME_MAX:
            self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        version_len_at = name_len_at + 1 + name_len
        if len(payload) < version_len_at + 1:
            self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        version_len = payload[version_len_at]
        if not 1 <= version_len <= proto_v1.SESSION_VERSION_MAX:
            self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        if len(payload) < version_len_at + 1 + version_len + 4:
            self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return

        if self.refuse_session is not None:
            # A test can make the module refuse an announced feature (§2.1 still
            # gives the channel an implicit session, which the host must accept).
            self._queue_ack(f.seq, self.refuse_session)
            return

        granted = role
        if role == proto_v1.ROLE_ADMIN and not self.demo_admin:
            granted = proto_v1.ROLE_CONTROLLER

        self._session_open = True
        self._granted_role = granted
        self._queue_ack(f.seq, codec.ACK_OK)
        self._queue_session_info()

    def _handle_session_close(self, f: codec.Frame) -> None:
        """§2.2: empty payload, answer is an ACK."""
        if f.payload:
            self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        self._session_open = False
        self._queue_ack(f.seq, codec.ACK_OK)

    def _handle_bypass(self, f: codec.Frame) -> None:
        """§16: read bypass; a write is ACK plus BYPASS_STATE, not ACK alone."""
        def fail(result: int) -> None:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, result)

        if not f.payload:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_OK)
            self._queue_bypass_state()
            return
        on = f.payload[0]
        if on not in (0, 1):
            fail(codec.ACK_BAD_ARG)
            return
        try:
            expected = _expected_revision(f.payload[1:])
        except ValueError:
            fail(codec.ACK_BAD_ARG)
            return
        if self._granted_role < proto_v1.ROLE_CONTROLLER:
            fail(int(proto_v1.AckResult.UNAUTHORIZED))
            return
        if expected is not None and int(expected) != int(self._revision):
            fail(int(proto_v1.AckResult.CONFLICT))
            return
        if int(on) == int(self._bypass_on) and int(self._bypass_transitioning) == 0:
            # Same value is not a crossfade and does not bump the revision.
            fail(codec.ACK_OK)
            self._queue_bypass_state()
            return
        fail(codec.ACK_OK)
        self._bypass_on = int(on)
        self._bypass_transitioning = 1
        self._queue_bypass_state()
        self._bypass_transitioning = 0
        self._revision = (self._revision + 1) & 0xFFFFFFFF
        self._queue_bypass_state()

    def _handle_get_eq_curve(self, f: codec.Frame) -> None:
        if not self.v1_handshake:
            return
        if len(f.payload) < 3:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        slot = int.from_bytes(f.payload[0:2], "little")
        n_req = f.payload[2]
        if n_req < 1 or n_req > proto_v1.EQ_POINTS_MAX:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        tone_slot = next(
            i for i, name in enumerate(demo_chain.slot_names(self._chain)) if name == "tone"
        )
        if slot != tone_slot:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        # Two fixtures from the EQ gains: a flat line, or a tilt around the
        # largest shelf/band. Fewer points than requested are allowed (§22).
        n = min(int(n_req), 3)
        peak = 0
        for param, value in zip(self._params, self._values):
            pid = str(param.param_id)
            if not (pid.startswith("tone.") and pid.endswith("_gain")):
                continue
            cdeg = int(round(float(value) * 100.0))
            if abs(cdeg) > abs(peak):
                peak = cdeg
        if peak == 0:
            pts = tuple(0 for _ in range(n))
        else:
            shape = (peak, 0, -peak)
            pts = tuple(shape[i] for i in range(n))
        payload = proto_v1.encode_eq_curve(tone_slot, 20, 20000, pts)
        self._queue_frame(proto_v1.MSG_EQ_CURVE, payload)

    def _handle_volume_cmd(self, f: codec.Frame) -> None:
        """§17: empty payload reads. A write has the same code, see MSG_DSP_SET_VOLUME below."""
        if f.flags & codec.FLAG_WANT_ACK:
            self._queue_ack(f.seq, codec.ACK_OK)
        self._queue_volume()

    def _queue_preset_applied(self, preset_id: bytes, skipped: int = 0) -> None:
        payload = bytes([proto_v1.EVT_PRESET_APPLIED])
        payload += codec.encode_tlv(proto_v1.TLV_PRESET_ID, preset_id)
        payload += codec.encode_tlv(
            proto_v1.TLV_PRESET_SKIPPED, struct.pack("<H", int(skipped) & 0xFFFF)
        )
        self._queue_frame(codec.MSG_EVENT, payload)

    def _queue_state_resync_preset(self) -> None:
        payload = bytes([proto_v1.EVT_STATE_RESYNC])
        payload += codec.encode_tlv(
            proto_v1.TLV_NAME, struct.pack("<I", self._revision & 0xFFFFFFFF)
        )
        payload += codec.encode_tlv(
            proto_v1.TLV_CORE_VERSION,
            bytes([proto_v1.RESYNC_REASON_PRESET]),
        )
        self._queue_frame(codec.MSG_EVENT, payload)

    def _preset_targets(self, body):
        frame = proto_v1.decode_preset_content(body)
        enabled = {r.name: r.on for r in frame.blocks()}
        for i, slot in enumerate(demo_chain.slot_names(self._chain)):
            if self._slot_flags[i] & proto_v1.SLOT_FLAG_CAN_DISABLE:
                flags = self._slot_flags[i] & ~proto_v1.SLOT_FLAG_ENABLED
                if enabled.get(slot):
                    flags |= proto_v1.SLOT_FLAG_ENABLED
                yield self._slot_flags, i, flags
        values = {r.name: float(r.value) for r in frame.params() if r.value is not None}
        for i, param in enumerate(self._params):
            if not param.param_id.startswith("out.night_") and param.param_id not in (
                    "out.volume", "out.balance", "out.mute"):
                yield self._values, i, values.get(param.param_id, param.default)

    def _preset_dirty(self):
        stored = self._preset_store.get(self._active_preset)
        return bool(stored) and any(struct.pack("<f", vector[i]) != struct.pack("<f", target)
                                    for vector, i, target in self._preset_targets(stored[1]))

    def _apply_preset_body(self, body: bytes) -> None:
        for vector, i, target in self._preset_targets(body):
            vector[i] = target
        self._revision = (self._revision + 1) & 0xFFFFFFFF

    def _handle_get_preset_list(self, f: codec.Frame) -> None:
        req = self._read_page_request(f)
        if req is None:
            return
        first, max_count = req
        entries = list(self._preset_store.items())
        if first > len(entries):
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        page_items = []
        for preset_id, (name, _body) in entries[first:]:
            if max_count and len(page_items) >= max_count:
                break
            page_items.append((preset_id, name))
        left = len(entries) - (first + len(page_items))
        payload = _pack_preset_list_page(first, page_items, left)
        if not first:
            slots = committed = bytes([3])
            for number, pid in enumerate(DEMO_USER_IDS, 1):
                slots += struct.pack("<B16sB", number, pid, pid in self._preset_store)
                committed += struct.pack("<B16sI", number, bytes(16), 0)
            active = bytes([int(any(self._active_preset))]) + self._active_preset
            active += bytes(34) + bytes([self._preset_dirty(), 0]) + struct.pack("<HI", 0, self._revision)
            for tag, field in enumerate((slots, active, bytes(35), committed), 64):
                payload += bytes([tag, len(field)]) + field
        if f.flags & codec.FLAG_WANT_ACK:
            self._queue_ack(f.seq, codec.ACK_OK)
        self._queue_frame(proto_v1.MSG_PRESET_LIST, payload)

    def _handle_get_preset(self, f: codec.Frame) -> None:
        if len(f.payload) < proto_v1.PRESET_ID_SIZE + 4:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        preset_id = f.payload[: proto_v1.PRESET_ID_SIZE]
        offset = struct.unpack_from("<I", f.payload, proto_v1.PRESET_ID_SIZE)[0]
        stored = self._preset_store.get(preset_id)
        if stored is None:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, proto_v1.AckResult.NOT_FOUND)
            return
        body = stored[1]
        if offset > len(body):
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        chunk = body[offset : offset + codec.MAX_PAYLOAD - proto_v1.PRESET_DATA_HEADER]
        payload = _pack_preset_data(preset_id, len(body), offset, chunk)
        if f.flags & codec.FLAG_WANT_ACK:
            self._queue_ack(f.seq, codec.ACK_OK)
        self._queue_frame(proto_v1.MSG_PRESET_DATA, payload)

    def _handle_preset_apply(self, f: codec.Frame) -> None:
        if len(f.payload) < proto_v1.PRESET_ID_SIZE:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        preset_id = f.payload[: proto_v1.PRESET_ID_SIZE]
        stored = self._preset_store.get(preset_id)
        if stored is None:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_FAILED)
            return
        if f.flags & codec.FLAG_WANT_ACK:
            self._queue_ack(f.seq, codec.ACK_OK)
        self._active_preset = preset_id
        self._apply_preset_body(stored[1])
        self._queue_preset_applied(preset_id, 0)
        self._queue_state_resync_preset()

    def _handle_preset_begin(self, f: codec.Frame) -> None:
        try:
            if len(f.payload) < 26:
                raise ValueError("short")
            preset_id = f.payload[:16]
            _fmt = struct.unpack_from("<HI", f.payload, 16)[0]
            total = struct.unpack_from("<I", f.payload, 18)[0]
            crc32 = struct.unpack_from("<I", f.payload, 22)[0]
            if len(f.payload) < 27 or preset_id in DEMO_FACTORY_IDS:
                raise ValueError("invalid destination")
            name_len = f.payload[26]
            name = f.payload[27:].decode("utf-8")
            if (_fmt != proto_v1.PRESET_FORMAT_VERSION or not 0 < total <= DEMO_PRESET_MAX_SIZE
                    or not 1 <= name_len <= 31 or name_len != len(f.payload)-27
                    or not name.strip() or not name.isprintable()):
                raise ValueError("invalid header")
            self._last_commit = None
        except (struct.error, ValueError):
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        self._preset_transfer = {
            "id": preset_id,
            "total": total,
            "crc32": crc32,
            "name": name,
            "body": bytearray(),
            "transfer_id": 1,
        }
        if f.flags & codec.FLAG_WANT_ACK:
            self._queue_ack(f.seq, codec.ACK_OK)
        reply = struct.pack("<IH", 1, proto_v1.PRESET_MAX_CHUNK)
        self._queue_frame(proto_v1.MSG_PRESET_TRANSFER, reply)

    def _handle_preset_chunk(self, f: codec.Frame) -> None:
        if self._preset_transfer is None or len(f.payload) < 10:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        transfer_id, offset, size = struct.unpack_from("<IIH", f.payload, 0)
        data = f.payload[10:]
        if size != len(data) or not data or len(data) > proto_v1.PRESET_MAX_CHUNK or offset + len(data) > self._preset_transfer["total"]:
            self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        if transfer_id != self._preset_transfer.get("transfer_id"):
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        body = self._preset_transfer["body"]
        if offset != len(body):
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        body.extend(data)
        if f.flags & codec.FLAG_WANT_ACK:
            self._queue_ack(f.seq, codec.ACK_OK)

    def _handle_preset_commit(self, f: codec.Frame) -> None:
        if self._last_commit == (f.seq, f.payload):
            if self.preset_drop_ack:
                self.preset_drop_ack -= 1
                return
            self._queue_ack(f.seq, codec.ACK_OK)
            return
        if self._preset_transfer is None or len(f.payload) != 8:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        transfer_id, crc32 = struct.unpack_from("<II", f.payload, 0)
        tr = self._preset_transfer
        if transfer_id != tr.get("transfer_id"):
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        body = bytes(tr["body"])
        if crc32 != tr["crc32"] or len(body) != tr["total"] or proto_v1.preset_crc32(body) != crc32:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        try:
            proto_v1.decode_preset_content(body)
        except proto_v1.ProtoDecodeError:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        pid = tr["id"]
        number = DEMO_USER_IDS.index(pid)+1 if pid in DEMO_USER_IDS else -1
        if number == self.preset_disconnect_slot:
            self._unplugged = True
            self._preset_transfer = None
            self._tx.clear()
            return
        if number == self.preset_fail_slot:
            self._queue_ack(f.seq, codec.ACK_FAILED)
            return
        if self.preset_busy:
            self.preset_busy -= 1
            self._queue_ack(f.seq, codec.ACK_BUSY)
            return
        self._preset_store[pid] = (tr["name"], body)
        self.preset_commits += 1
        self._last_commit = (f.seq, f.payload)
        self._preset_transfer = None
        if self.preset_drop_ack:
            self.preset_drop_ack -= 1
            return
        if f.flags & codec.FLAG_WANT_ACK:
            self._queue_ack(f.seq, codec.ACK_OK)

    def _handle_preset_delete(self, f: codec.Frame) -> None:
        if len(f.payload) != proto_v1.PRESET_ID_SIZE:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        preset_id = f.payload
        if preset_id not in self._preset_store:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_FAILED)
            return
        del self._preset_store[preset_id]
        if f.flags & codec.FLAG_WANT_ACK:
            self._queue_ack(f.seq, codec.ACK_OK)

    def _handle_volume_owner(self, f: codec.Frame) -> None:
        """§27: empty payload reads, ``u8 owner`` (0..2) writes; answer is DSP_VOLUME."""
        if not f.payload:
            self._queue_volume_owner()
            return
        if len(f.payload) != 1 or f.payload[0] > proto_v1.OWNER_MAX:
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_BAD_ARG)
            return
        self._volume_owner = f.payload[0]
        self._revision = (self._revision + 1) & 0xFFFFFFFF
        if f.flags & codec.FLAG_WANT_ACK:
            self._queue_ack(f.seq, codec.ACK_OK)
        self._queue_volume_owner()

    def _handle_frame(self, f: codec.Frame) -> None:
        if not self._host_up:
            self._host_up = True
            self._queue_event(codec.EVT_BOOTED)

        if f.flags & codec.FLAG_IS_ACK:
            return

        if f.type == codec.MSG_PING:
            self._queue_pong()
        elif self.v1_handshake and f.type == proto_v1.MSG_GET_PROTOCOL_INFO:
            self._queue_protocol_info()
        elif self.v1_handshake and f.type == proto_v1.MSG_GET_DEVICE_INFO:
            self._queue_device_info()
        elif self.v1_handshake and f.type == proto_v1.MSG_SESSION_OPEN:
            self._handle_session_open(f)
        elif self.v1_handshake and f.type == proto_v1.MSG_SESSION_CLOSE:
            self._handle_session_close(f)
        elif self.v1_handshake and f.type == proto_v1.MSG_VOLUME_OWNER:
            self._handle_volume_owner(f)
        elif self.v1_handshake and f.type == proto_v1.MSG_BYPASS:
            self._handle_bypass(f)
        elif self.v1_handshake and f.type == proto_v1.MSG_VOLUME and not f.payload:
            self._handle_volume_cmd(f)
        elif self.v1_handshake and f.type == proto_v1.MSG_GET_EQ_CURVE:
            self._handle_get_eq_curve(f)
        elif self.v1_handshake and f.type == proto_v1.MSG_GET_LOAD:
            self._handle_get_load(f)
        elif self.v1_handshake and f.type == proto_v1.MSG_SET_PARAM:
            self._handle_set_param(f)
        elif self.v1_handshake and f.type == proto_v1.MSG_GET_BLOCK_DESC:
            self._handle_get_block_desc(f)
        elif self.v1_handshake and f.type == proto_v1.MSG_SET_BLOCK:
            self._handle_set_block(f)
        elif self.model_version >= 1 and f.type in (
            codec.MSG_DSP_GET_CAPS,
            codec.MSG_DSP_GET_DESC,
            codec.MSG_DSP_GET_STATE,
        ):
            self._handle_model_request(f)
        elif self.model_version >= 1 and f.type == proto_v1.MSG_GET_METER_DESC:
            # §19 is a v1.0 message: a v0 build does not know it and answers
            # UNSUPPORTED through the default branch below, exactly like the
            # firmware this demo emulates with --demo-v0.
            self._handle_get_meter_desc(f)
        elif self.v1_handshake and f.type == proto_v1.MSG_GET_PRESET_LIST:
            self._handle_get_preset_list(f)
        elif self.v1_handshake and f.type == proto_v1.MSG_GET_PRESET:
            self._handle_get_preset(f)
        elif self.v1_handshake and f.type == proto_v1.MSG_PRESET_APPLY:
            self._handle_preset_apply(f)
        elif self.v1_handshake and f.type == proto_v1.MSG_PRESET_BEGIN:
            self._handle_preset_begin(f)
        elif self.v1_handshake and f.type == proto_v1.MSG_PRESET_CHUNK:
            self._handle_preset_chunk(f)
        elif self.v1_handshake and f.type == proto_v1.MSG_PRESET_COMMIT:
            self._handle_preset_commit(f)
        elif self.v1_handshake and f.type == proto_v1.MSG_PRESET_DELETE:
            self._handle_preset_delete(f)
        elif f.type == codec.MSG_DSP_SET_VOLUME:
            if len(f.payload) < 4:
                if f.flags & codec.FLAG_WANT_ACK:
                    self._queue_ack(f.seq, codec.ACK_BAD_ARG)
                return
            cdb, mute, bal = struct.unpack_from("<hBb", f.payload, 0)
            # Match core clamps (D-048): volume [-120, 0] dB, balance [-60, 60].
            new_cdb = clamp_volume_cdb_core(int(cdb))
            new_mute = 1 if mute else 0
            new_bal = clamp_balance_core(int(bal))
            # §3.1: the revision grows on a real change, not on a repeated value.
            if (new_cdb, new_mute, new_bal) != (self._vol_cdb, self._mute, self._balance):
                self._revision = (self._revision + 1) & 0xFFFFFFFF
            self._vol_cdb = new_cdb
            self._mute = new_mute
            self._balance = new_bal
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_OK)
            self._queue_volume()
        elif f.type == codec.MSG_DSP_SUBSCRIBE:
            if len(f.payload) < 3:
                if f.flags & codec.FLAG_WANT_ACK:
                    self._queue_ack(f.seq, codec.ACK_BAD_ARG)
                return
            mask, hz = struct.unpack_from("<HB", f.payload, 0)
            hz = min(30, int(hz))
            supported = mask & (proto_v1.STREAM_LEVELS | proto_v1.STREAM_BLOCK_METERS)
            if supported & proto_v1.STREAM_BLOCK_METERS:
                # §18: BLOCK_METERS requires the tail meters_fp | mask_len | mask.
                if len(f.payload) < 9:
                    if f.flags & codec.FLAG_WANT_ACK:
                        self._queue_ack(f.seq, codec.ACK_BAD_ARG)
                    return
                fp, mask_len = struct.unpack_from("<IB", f.payload, 3)
                if not 1 <= mask_len <= proto_v1.SUBSCRIBE_MASK_MAX_LEN \
                        or len(f.payload) < 8 + mask_len:
                    if f.flags & codec.FLAG_WANT_ACK:
                        self._queue_ack(f.seq, codec.ACK_BAD_ARG)
                    return
                if fp != self._meters_fp:
                    # §18: another meters_fp is STALE_LAYOUT: the list moved.
                    if f.flags & codec.FLAG_WANT_ACK:
                        self._queue_ack(f.seq, codec.ACK_FAILED)
                    return
                self._selected = bytes(f.payload[8:8 + mask_len])
            if supported == 0 or hz == 0:
                self._streams = 0
                self._meter_hz = 0
            else:
                self._streams = supported
                self._meter_hz = hz
                self._next_meters_at = self._clock()
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_OK)
            # Planned SB change: optional DSP_VOLUME after accepted subscribe.
            if self.volume_on_subscribe and self._streams and self._meter_hz:
                self._queue_volume()
        else:
            # pult.c handle_frame() default: an unknown type is counted and, when
            # the sender asked for an ACK, answered UNSUPPORTED
            # (firmware pult.c:399-403). Silent without WANT_ACK.
            if f.flags & codec.FLAG_WANT_ACK:
                self._queue_ack(f.seq, codec.ACK_UNSUPPORTED)


class DemoSerial:
    """SerialLike that never opens a real COM port; wires PultTransport ↔ FakeModule."""

    def __init__(self, module: FakeModule, port: str = "DEMO") -> None:
        self.port = port
        self.baudrate = 115200
        self.timeout = 0.02
        self.write_timeout = 0.10
        self.dtr = False
        self.rts = False
        self._module = module
        self.closed = False

    def open(self) -> None:
        self.closed = False
        self._module.on_host_connected()

    def close(self) -> None:
        self.closed = True

    def write(self, data: bytes) -> int:
        if self.closed or self._module.snapshot()["unplugged"]:
            raise OSError("demo serial closed")
        self._module.feed_from_host(bytes(data))
        return len(data)

    def flush(self) -> None:
        return None

    def read(self, size: int = 1) -> bytes:
        if self.closed:
            return b""
        if self._module.snapshot()["unplugged"]:
            raise OSError("demo unplugged")
        self._module.tick()
        data = self._module.pop_to_host(size)
        if not data and size > 0:
            # Unlike a real serial read, this in-memory queue never blocks.
            # Yield the GIL between empty polls so the WebView can respond.
            time.sleep(0.002)
        return data


def make_demo_transport_hooks(
    module: Optional[FakeModule] = None,
    *,
    volume_on_subscribe: bool = False,
    v1_handshake: bool = False,
):
    """Return (module, serial_factory, find_port) for PultTransport --demo."""
    mod = module or FakeModule(
        volume_on_subscribe=volume_on_subscribe, v1_handshake=v1_handshake
    )
    opened: List[DemoSerial] = []

    def find_port() -> Optional[str]:
        if mod.snapshot()["unplugged"]:
            return None
        return "DEMO"

    def serial_factory(port: str = "DEMO") -> DemoSerial:
        if mod.snapshot()["unplugged"]:
            raise OSError("demo unplugged")
        ser = DemoSerial(mod, port=port or "DEMO")
        ser.open()
        opened.append(ser)
        return ser

    return mod, serial_factory, find_port, opened


DEMO_CONSOLE_LINES = [
    (
        "I (465542) dsp_module: fps=48001 rate=48000 slot=16 L=-9.8dBFS R=-9.8dBFS "
        "lost=0 rec=0 rxovf=0 txovf=0 zero=0 glitchL=0 glitchR=0 gpost=0 gap=55 "
        "g2u=21597 zrun=0 zlast=637 vol=0.0 mute=0 chunk_avg=2247us chunk_max=2697us ovl=202 lat=240",
        "LOG",
    ),
    (
        "I (460387) dsp_module: dsp vol=0.0dB mute=0 byp=0 ramp=0 state=2 chunk_avg=2287us",
        "LOG",
    ),
    ("I (460399) dsp_module: chain preset='gentle' processing=on", "LOG"),
    ("I (460404) dsp_module: hist zero-runs <100ms=1 100-300=0", "LOG"),
    ("I (448997) dsp_module: event rate 48000 -> 44100", "LOG"),
    ("E (441561) task_wdt: Task watchdog got triggered.", "ERROR"),
    ("I (450000) dsp_module: save ok: preset gentle", "LOG"),
    ("E (450100) dsp_module: save FAILED: nvram", "ERROR"),
    ("I (450200) dsp_module: restored vol=0.0", "LOG"),
    ("W (1240) dsp: EQ bypass, протокол v0.1 не загружен", "WARN"),
]
# The real module prints its status line every second; repeat it between the
# other demo lines so the "Сейчас" strip stays fresh.
DEMO_CONSOLE_LINES = [
    line for other in DEMO_CONSOLE_LINES[1:] for line in (DEMO_CONSOLE_LINES[0], other)
]


class DemoConsoleReader:
    """Fake read-only console for --demo: never opens a real port.

    Same constructor surface as ``console_reader.ConsoleReader`` so the bridge
    can swap it in without special cases.
    """

    def __init__(
        self,
        on_lines,
        *,
        port: str = "DEMO-CONSOLE",
        baud: int = 115200,
        on_status: Optional[Callable[[dict], None]] = None,
        **_: object,
    ) -> None:
        self.port = str(port)
        self.baud = int(baud)
        self._on_lines = on_lines
        self._on_status = on_status
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.lines_emitted = 0
        self.writes = 0

    def _status(self, state: str, message: str = "") -> None:
        cb = self._on_status
        if cb is not None:
            try:
                cb(
                    {
                        "state": state,
                        "port": self.port,
                        "message": message,
                        "baud": self.baud,
                        "attempt": 1,
                        "retry_in": 0.0,
                        "lines": self.lines_emitted,
                    }
                )
            except Exception:
                pass

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="pult-demo-console", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        self._thread = None
        if t is not None:
            t.join(timeout=2.0)
        self._status("stopped")

    def is_alive(self) -> bool:
        t = self._thread
        return bool(t is not None and t.is_alive())

    def snapshot(self) -> dict:
        return {
            "state": "open" if self.is_alive() else "stopped",
            "port": self.port,
            "message": "",
            "baud": self.baud,
            "attempt": 1,
            "retry_in": 0.0,
            "lines": self.lines_emitted,
        }

    def emit(self, text: str, level: str = "LOG") -> None:
        """Push one fake console line (used by tests and demo buttons)."""
        self.lines_emitted += 1
        cb = self._on_lines
        if cb is not None:
            cb([(text, level)])

    def _run(self) -> None:
        self._status("open")
        i = 0
        while not self._stop.is_set():
            text, level = DEMO_CONSOLE_LINES[i % len(DEMO_CONSOLE_LINES)]
            self.lines_emitted += 1
            cb = self._on_lines
            if cb is not None:
                try:
                    cb([(text, level)])
                except Exception:
                    pass
            i += 1
            self._stop.wait(1.0)
        self._status("stopped")

    def write(self, data: bytes) -> int:  # pragma: no cover - must never be called
        self.writes += 1
        raise AssertionError("demo console is read-only")

