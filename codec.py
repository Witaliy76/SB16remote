"""SLIP + CRC-16/CCITT-FALSE + TLV codec for SB16 pult protocol (v0 + v0.1).

v0 wire messages: docs/PROTOCOL.md §3.0.
v0.1 model messages (CAPS / DESC / STATE): docs/PROTOCOL.md §3.2.1-3.2.4.

Every v0.1 parser reads byte by byte, checks each length against the bytes that
are actually left and raises :class:`ProtoDecodeError` (a ``ValueError``) on any
malformed input. Nothing here indexes past the end of the buffer, so a broken
frame can never raise ``IndexError``/``struct.error`` into the reader thread.
"""

from dataclasses import dataclass
import struct
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

END = 0xC0
ESC = 0xDB
ESC_END = 0xDC
ESC_ESC = 0xDD

MAX_PAYLOAD = 520
MAX_FRAME_SIZE = 5 + MAX_PAYLOAD + 2  # header(5) + payload(520) + crc(2)

FLAG_WANT_ACK = 0x01
FLAG_IS_ACK = 0x02

# Message types (docs/PROTOCOL.md §3.0)
MSG_PING = 0x0D
MSG_PONG = 0x8B
MSG_DSP_SET_VOLUME = 0x48
MSG_DSP_SUBSCRIBE = 0x49
MSG_EVENT = 0x89
MSG_LOG = 0x8A
MSG_DSP_VOLUME = 0xC4
MSG_DSP_METERS = 0xC6
MSG_ACK = 0xFE

# ACK results
ACK_OK = 0
ACK_BAD_ARG = 1
ACK_BUSY = 2
ACK_UNSUPPORTED = 3
ACK_FAILED = 4

ACK_NAMES = {
    ACK_OK: "OK",
    ACK_BAD_ARG: "BAD_ARG",
    ACK_BUSY: "BUSY",
    ACK_UNSUPPORTED: "UNSUPPORTED",
    ACK_FAILED: "FAILED",
}

# Events
EVT_BOOTED = 4
EVT_CLOCK_BACK = 0x40
EVT_FORMAT_CHANGED = 0x41
EVT_FORMAT_ERROR = 0x42
EVT_OVERLOAD = 0x43
EVT_PRESET_APPLIED = 0x44

EVT_NAMES = {
    EVT_BOOTED: "BOOTED",
    EVT_CLOCK_BACK: "CLOCK_BACK",
    EVT_FORMAT_CHANGED: "FORMAT_CHANGED",
    EVT_FORMAT_ERROR: "FORMAT_ERROR",
    EVT_OVERLOAD: "OVERLOAD",
    EVT_PRESET_APPLIED: "PRESET_APPLIED",
}

# Streams mask
STREAM_LEVELS = 0x0001

# TLV tags (DSP range 0x30..0x3F)
TLV_TEXT = 0x31
TLV_RATE_HZ = 0x32
TLV_SLOT_BITS = 0x33

# TLV tags added by v0.1 (§3.2.1)
TLV_PARAM_ID = 0x30
TLV_NAME = 0x34
TLV_CORE_VERSION = 0x35
TLV_FW_VERSION = 0x36
TLV_GROUP = 0x39
TLV_ENUM_ITEMS = 0x38
TLV_VALUE = 0x3B

SILENCE_CDB = -32768

# ---- v0.1 message types (§3.2, §3.3.1) --------------------------------------

MSG_DSP_GET_CAPS = 0x40
MSG_DSP_GET_DESC = 0x41
MSG_DSP_GET_STATE = 0x42
MSG_DSP_SET_PARAM = 0x43
MSG_DSP_CAPS = 0xC0
MSG_DSP_DESC = 0xC1
MSG_DSP_STATE = 0xC2
MSG_DSP_PARAM = 0xC3

# ---- v0.1 feature bits (§3.2.2) ---------------------------------------------

FEAT_EQ_CURVE = 1 << 0
FEAT_STATE = 1 << 1
FEAT_SET_BY_ID = 1 << 2
FEAT_PARAM_EVENT = 1 << 3
FEAT_ENUM_ITEMS = 1 << 4
FEAT_METERS = 1 << 5

# Bits a host of this step actually uses. Anything outside is ignored, as the
# spec requires ("неизвестные биты хост игнорирует", §3.2.2).
FEATURE_NAMES = {
    FEAT_EQ_CURVE: "EQ_CURVE",
    FEAT_STATE: "STATE",
    FEAT_SET_BY_ID: "SET_BY_ID",
    FEAT_PARAM_EVENT: "PARAM_EVENT",
    FEAT_ENUM_ITEMS: "ENUM_ITEMS",
    FEAT_METERS: "METERS",
}

# ---- v0.1 limits (§3.2.3, proto/dfe_proto_desc.h) ---------------------------

DESC_HEADER_SIZE = 10
DESC_RECORD_FIXED = 29
ID_MAX_LEN = 63
GROUP_MAX_LEN = 39
ENUM_ITEMS_MAX = 16
ENUM_ITEMS_MAX_BYTES = 128

# Param record type / scale, as dfe_param_type / dfe_param_scale.
PARAM_TYPE_FLOAT = 0
PARAM_TYPE_INT = 1
PARAM_TYPE_BOOL = 2
PARAM_TYPE_ENUM = 3
PARAM_TYPE_NAMES = {
    PARAM_TYPE_FLOAT: "FLOAT",
    PARAM_TYPE_INT: "INT",
    PARAM_TYPE_BOOL: "BOOL",
    PARAM_TYPE_ENUM: "ENUM",
}

PARAM_SCALE_LIN = 0
PARAM_SCALE_LOG = 1

# Param record flags (§3.2.3): bit 0 ADVANCED, bits 1..7 reserved, always 0.
PARAM_FLAG_ADVANCED = 0x01


class ProtoDecodeError(ValueError):
    """Malformed model message (CAPS / DESC / STATE).

    A subclass of ``ValueError`` so callers may catch either. It is the only
    exception the v0.1 parsers raise for bad input: they never index out of
    bounds and never let ``struct.error`` escape.
    """


def _read_u8(buf: bytes, pos: int, end: int, what: str) -> Tuple[int, int]:
    if pos + 1 > end:
        raise ProtoDecodeError(f"{what}: need 1 byte at {pos}, have {end - pos}")
    return buf[pos], pos + 1


def _read_u16(buf: bytes, pos: int, end: int, what: str) -> Tuple[int, int]:
    if pos + 2 > end:
        raise ProtoDecodeError(f"{what}: need 2 bytes at {pos}, have {end - pos}")
    return buf[pos] | (buf[pos + 1] << 8), pos + 2


def _read_u32(buf: bytes, pos: int, end: int, what: str) -> Tuple[int, int]:
    if pos + 4 > end:
        raise ProtoDecodeError(f"{what}: need 4 bytes at {pos}, have {end - pos}")
    v = buf[pos] | (buf[pos + 1] << 8) | (buf[pos + 2] << 16) | (buf[pos + 3] << 24)
    return v, pos + 4


def _read_f32(buf: bytes, pos: int, end: int, what: str) -> Tuple[float, int]:
    raw, pos = _read_u32(buf, pos, end, what)
    return struct.unpack("<f", struct.pack("<I", raw))[0], pos


def _read_bytes(buf: bytes, pos: int, end: int, n: int, what: str) -> Tuple[bytes, int]:
    if n < 0:
        raise ProtoDecodeError(f"{what}: negative length {n}")
    if pos + n > end:
        raise ProtoDecodeError(f"{what}: need {n} bytes at {pos}, have {end - pos}")
    return bytes(buf[pos : pos + n]), pos + n


def _decode_utf8(raw: bytes, what: str) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProtoDecodeError(f"{what}: not valid UTF-8 ({exc})") from None


@dataclass(frozen=True)
class Tlv:
    tag: int
    value: bytes


def iter_tlv(buf: bytes, pos: int = 0, end: Optional[int] = None) -> Iterable[Tlv]:
    """Walk a TLV run; ``ProtoDecodeError`` when an item runs past ``end``.

    Unknown tags are handed to the caller, which simply ignores them (§1, §3.2).
    A truncated item is an error, never a silent stop: the frame says it carries
    a TLV and the bytes are not there.
    """
    n = len(buf) if end is None else end
    while pos < n:
        if pos + 2 > n:
            raise ProtoDecodeError(f"TLV header truncated at {pos} of {n}")
        tag = buf[pos]
        ln = buf[pos + 1]
        start = pos + 2
        if start + ln > n:
            raise ProtoDecodeError(
                f"TLV 0x{tag:02X} length {ln} at {pos} runs past the payload ({n})"
            )
        yield Tlv(tag, bytes(buf[start : start + ln]))
        pos = start + ln


# ---- v0.1 CAPS (§3.2.2) -----------------------------------------------------


@dataclass(frozen=True)
class Caps:
    dsp_proto_version: int
    layout_fp: int
    param_count: int
    slot_count: int
    feature_bits: int
    max_rate_hz: int
    slot_bits_mask: int
    name: str = ""
    core_version: str = ""
    fw_version: str = ""

    def has(self, bit: int) -> bool:
        return bool(self.feature_bits & bit)

    @property
    def is_v01(self) -> bool:
        """True when this module offers the v0.1 model messages we can use.

        The spec is explicit that the host must look at ``feature_bits`` and not
        at ``dsp_proto_version`` (§3.2.2, decision 4): a build without
        ``DSP_GET_STATE`` has the same version with bit 1 cleared. So the gate is
        "version 1 **and** the two bits this step needs" — STATE (1) for the
        state read, and at least one parameter to describe.
        """
        return (
            self.dsp_proto_version >= 1
            and self.has(FEAT_STATE)
            and self.param_count > 0
            and self.slot_count > 0
        )


CAPS_FIXED_SIZE = 18


def encode_get_caps() -> bytes:
    return b""


def parse_caps(payload: bytes) -> Caps:
    """Parse ``DSP_CAPS``; raises :class:`ProtoDecodeError`."""
    n = len(payload)
    if n < CAPS_FIXED_SIZE:
        raise ProtoDecodeError(f"CAPS: fixed part is {CAPS_FIXED_SIZE} bytes, got {n}")
    pos = 0
    version, pos = _read_u8(payload, pos, n, "CAPS.version")
    layout_fp, pos = _read_u32(payload, pos, n, "CAPS.layout_fp")
    param_count, pos = _read_u16(payload, pos, n, "CAPS.param_count")
    slot_count, pos = _read_u16(payload, pos, n, "CAPS.slot_count")
    feature_bits, pos = _read_u32(payload, pos, n, "CAPS.feature_bits")
    max_rate_hz, pos = _read_u32(payload, pos, n, "CAPS.max_rate_hz")
    slot_bits_mask, pos = _read_u8(payload, pos, n, "CAPS.slot_bits_mask")

    name = core_version = fw_version = ""
    for tlv in iter_tlv(payload, pos, n):
        if tlv.tag == TLV_NAME:
            name = _decode_utf8(tlv.value, "CAPS.NAME")
        elif tlv.tag == TLV_CORE_VERSION:
            core_version = _decode_utf8(tlv.value, "CAPS.CORE_VERSION")
        elif tlv.tag == TLV_FW_VERSION:
            fw_version = _decode_utf8(tlv.value, "CAPS.FW_VERSION")
        # Any other tag: skipped, as §3.2.2 requires.

    # §3.2.2: "Три TLV обязательны: хост показывает имя и версии даже без
    # DSP_DESC." A CAPS without them is malformed, not merely terse, so a
    # truncated frame cannot be mistaken for a complete one.
    missing = [
        label
        for label, value in (
            ("NAME", name),
            ("CORE_VERSION", core_version),
            ("FW_VERSION", fw_version),
        )
        if not value
    ]
    if missing:
        raise ProtoDecodeError(f"CAPS: mandatory TLV(s) missing: {', '.join(missing)}")

    return Caps(
        dsp_proto_version=version,
        layout_fp=layout_fp,
        param_count=param_count,
        slot_count=slot_count,
        feature_bits=feature_bits,
        max_rate_hz=max_rate_hz,
        slot_bits_mask=slot_bits_mask,
        name=name,
        core_version=core_version,
        fw_version=fw_version,
    )


# ---- v0.1 DESC (§3.2.3) -----------------------------------------------------


@dataclass(frozen=True)
class ParamDesc:
    index: int
    slot: int
    type: int
    scale: int
    flags: int
    value_size: int
    min: float
    max: float
    default: float
    step: float
    smooth_ms: float
    param_id: str
    group: str = ""
    enum_items: Tuple[str, ...] = ()
    # §8 optional DESC metadata. Empty / None means the module did not send it.
    label: str = ""
    unit: str = ""
    ui_widget: Optional[int] = None
    ui_flags: int = 0
    precision: Optional[int] = None

    @property
    def is_advanced(self) -> bool:
        return bool(self.flags & PARAM_FLAG_ADVANCED)

    @property
    def type_name(self) -> str:
        return PARAM_TYPE_NAMES.get(self.type, f"?{self.type}")


@dataclass(frozen=True)
class DescFrame:
    first_index: int
    count: int
    params_left: int
    layout_fp: int
    records: Tuple[ParamDesc, ...]
    name: str = ""
    core_version: str = ""
    fw_version: str = ""


def encode_get_desc(first_index: int, max_count: int) -> bytes:
    """``DSP_GET_DESC`` request: ``u16 first_index, u16 max_count``."""
    _check_u16(first_index, "first_index")
    _check_u16(max_count, "max_count")
    return struct.pack("<HH", int(first_index), int(max_count))


def encode_get_state(first_index: int, max_count: int) -> bytes:
    """``DSP_GET_STATE`` request: same shape as GET_DESC (§3.2.4)."""
    return encode_get_desc(first_index, max_count)


def _check_u16(v: int, what: str) -> None:
    if not isinstance(v, int) or isinstance(v, bool):
        raise ValueError(f"{what} must be an int, got {type(v).__name__}")
    if not 0 <= v <= 0xFFFF:
        raise ValueError(f"{what} out of u16 range: {v}")


def _parse_enum_items(value: bytes) -> Tuple[str, ...]:
    """``u8 n`` then ``n × (u8 len + UTF-8)``; every length bounds-checked."""
    n_bytes = len(value)
    if n_bytes < 1:
        raise ProtoDecodeError("ENUM_ITEMS: empty value, needs a count byte")
    count = value[0]
    if count > ENUM_ITEMS_MAX:
        raise ProtoDecodeError(f"ENUM_ITEMS: {count} items, limit is {ENUM_ITEMS_MAX}")
    if n_bytes - 1 > ENUM_ITEMS_MAX_BYTES:
        raise ProtoDecodeError(
            f"ENUM_ITEMS: {n_bytes - 1} bytes of value, limit is {ENUM_ITEMS_MAX_BYTES}"
        )
    items: List[str] = []
    pos = 1
    for i in range(count):
        ln, pos = _read_u8(value, pos, n_bytes, f"ENUM_ITEMS item {i} length")
        raw, pos = _read_bytes(value, pos, n_bytes, ln, f"ENUM_ITEMS item {i}")
        items.append(_decode_utf8(raw, f"ENUM_ITEMS item {i}"))
    if pos != n_bytes:
        raise ProtoDecodeError(
            f"ENUM_ITEMS: {n_bytes - pos} trailing bytes after {count} items"
        )
    return tuple(items)


# Tags that may appear INSIDE one DESC record (§3.2.3). v0.1 defines exactly
# these two; LABEL (0x37) is reserved and is not sent.
RECORD_TLVS = frozenset((TLV_GROUP, TLV_ENUM_ITEMS))

# How many alternative record boundaries the splitter may try before calling the
# frame malformed. A record has no length field, and a following record's
# `index` low byte can legitimately be 0x38/0x39 (the two record tags), so a
# boundary can be ambiguous. The bound keeps a hostile frame from turning the
# search into something quadratic-with-a-huge-constant.
MAX_SPLIT_TRIES = 64


def _parse_record_body(payload: bytes, pos: int, end: int) -> Tuple[ParamDesc, int]:
    """Parse the fixed part and the id; return (record without TLVs, body end)."""
    start = pos
    index, pos = _read_u16(payload, pos, end, "record.index")
    slot, pos = _read_u16(payload, pos, end, "record.slot")
    ptype, pos = _read_u8(payload, pos, end, "record.type")
    scale, pos = _read_u8(payload, pos, end, "record.scale")
    flags, pos = _read_u8(payload, pos, end, "record.flags")
    value_size, pos = _read_u8(payload, pos, end, "record.value_size")
    pmin, pos = _read_f32(payload, pos, end, "record.min")
    pmax, pos = _read_f32(payload, pos, end, "record.max")
    pdef, pos = _read_f32(payload, pos, end, "record.def")
    step, pos = _read_f32(payload, pos, end, "record.step")
    smooth_ms, pos = _read_f32(payload, pos, end, "record.smooth_ms")
    id_len, pos = _read_u8(payload, pos, end, "record.id_len")

    if pos - start != DESC_RECORD_FIXED:
        # Unreachable by construction; kept as a guard against a wrong constant.
        raise ProtoDecodeError(
            f"record fixed part is {pos - start} bytes, expected {DESC_RECORD_FIXED}"
        )
    if ptype > PARAM_TYPE_ENUM:
        raise ProtoDecodeError(f"record.type {ptype} is not a known param type")
    if scale not in (PARAM_SCALE_LIN, PARAM_SCALE_LOG):
        raise ProtoDecodeError(f"record.scale {scale} is not a known scale")
    if id_len == 0 or id_len > ID_MAX_LEN:
        raise ProtoDecodeError(f"record.id_len {id_len} outside 1..{ID_MAX_LEN}")
    if value_size != 4:
        raise ProtoDecodeError(f"record.value_size {value_size}, only 4 (f32) is defined")
    raw_id, pos = _read_bytes(payload, pos, end, id_len, "record.id")
    param_id = _decode_utf8(raw_id, "record.id")

    return (
        ParamDesc(
            index=index,
            slot=slot,
            type=ptype,
            scale=scale,
            flags=flags,
            value_size=value_size,
            min=pmin,
            max=pmax,
            default=pdef,
            step=step,
            smooth_ms=smooth_ms,
            param_id=param_id,
        ),
        pos,
    )


def _read_record_tlv(
    payload: bytes, pos: int, end: int
) -> Optional[Tuple[int, bytes, int]]:
    """Read one record TLV at ``pos``; None when there is not a valid one there."""
    if pos + 2 > end:
        return None
    tag = payload[pos]
    if tag not in RECORD_TLVS:
        return None
    ln = payload[pos + 1]
    if pos + 2 + ln > end:
        return None
    return tag, bytes(payload[pos + 2 : pos + 2 + ln]), pos + 2 + ln


def _record_tlv_runs(payload: bytes, body_end: int, end: int) -> List[Tuple[int, dict]]:
    """All (record_end, tlvs) pairs reachable by walking record TLVs from body_end.

    Returned **longest run first**. A record's TLVs are not length-prefixed, so a
    following GROUP byte could in principle be the low byte of the next record's
    `index` (0x39 is a legal index byte). Greedy-first plus the caller's
    contiguous-index check resolves that: the longest run is the one the module
    meant, and if the next record's index does not follow, the shorter run is
    tried instead.

    §3.2.3 defines at most two record TLVs (GROUP, ENUM_ITEMS), so the walk stops
    at depth 2: a third one cannot be part of the same record.
    """
    runs: List[Tuple[int, dict]] = []
    stack: List[Tuple[int, dict, int]] = [(body_end, {}, 0)]
    while stack and len(runs) < MAX_SPLIT_TRIES:
        pos, tlvs, depth = stack.pop(0)
        runs.append((pos, tlvs))
        if depth >= 2:
            continue
        item = _read_record_tlv(payload, pos, end)
        if item is None:
            continue
        tag, value, next_pos = item
        if tag in tlvs:
            continue  # a second GROUP / ENUM_ITEMS: not a valid run
        more = dict(tlvs)
        more[tag] = value
        stack.append((next_pos, more, depth + 1))
    # Longest first: the module puts its record TLVs right after the id, so the
    # greedy reading is the intended one unless the index check rejects it.
    runs.sort(key=lambda r: r[0], reverse=True)
    return runs


def _finish_record(rec: ParamDesc, tlvs: dict, where: str) -> ParamDesc:
    group = ""
    enum_items: Tuple[str, ...] = ()
    enum_seen = False
    for tag, value in tlvs.items():
        if tag == TLV_GROUP:
            if len(value) > GROUP_MAX_LEN:
                raise ProtoDecodeError(
                    f"{where}: record.group is {len(value)} bytes, limit is {GROUP_MAX_LEN}"
                )
            group = _decode_utf8(value, f"{where}: record.group")
        else:
            enum_seen = True
            enum_items = _parse_enum_items(value)

    # §3.2.3: ENUM_ITEMS is mandatory for an ENUM record, and a non-ENUM record
    # must not carry it. The host must never build an enum out of nothing.
    if rec.type == PARAM_TYPE_ENUM and not enum_seen:
        raise ProtoDecodeError(f"{where}: record {rec.param_id} is ENUM without ENUM_ITEMS")
    if rec.type != PARAM_TYPE_ENUM and enum_seen:
        raise ProtoDecodeError(
            f"{where}: record {rec.param_id} is {rec.type_name} but carries ENUM_ITEMS"
        )
    return ParamDesc(
        index=rec.index,
        slot=rec.slot,
        type=rec.type,
        scale=rec.scale,
        flags=rec.flags,
        value_size=rec.value_size,
        min=rec.min,
        max=rec.max,
        default=rec.default,
        step=rec.step,
        smooth_ms=rec.smooth_ms,
        param_id=rec.param_id,
        group=group,
        enum_items=enum_items,
    )


# Tags of the frame-level TLV block that follows the records (§3.2.3).
IDENTITY_TLVS = frozenset((TLV_NAME, TLV_CORE_VERSION, TLV_FW_VERSION))
def _valid_tail(payload: bytes, pos: int, end: int) -> bool:
    """True when ``payload[pos:end]`` is a well-formed frame-level TLV run.

    Unknown tags are allowed here, because §3.2.1 says the host skips unknown
    TLVs. The one exception is a *record* tag (GROUP / ENUM_ITEMS): those bytes
    then belong to the last record, not to the frame block, so the split stopped
    too early and this candidate end is wrong.
    """
    walk = pos
    while walk < end:
        if walk + 2 > end:
            return False
        tag = payload[walk]
        if tag in RECORD_TLVS:
            return False
        ln = payload[walk + 1]
        if walk + 2 + ln > end:
            return False
        walk += 2 + ln
    return walk == end


def _split_records(
    payload: bytes, pos: int, end: int, first_index: int, count: int
) -> Tuple[List[ParamDesc], int]:
    """Split ``count`` records out of ``payload[pos:end]``; return (records, tail).

    A record carries no length field, so the split is found by search: parse the
    next record's body, try every reachable record-TLV run, and accept the first
    end from which the remaining records parse *and* the bytes after them are a
    well-formed TLV block ending exactly at ``end``. Two further spec rules cut
    the ambiguity down:

    * records are contiguous — record ``i`` has ``index == first_index + i``,
      because the host's next request is ``first_index + count`` (§3.2.3);
    * the only thing after the records is the identity TLV block (§3.2.3).

    The search is depth-limited by ``count`` and by ``MAX_SPLIT_TRIES`` and
    raises only ``ProtoDecodeError``.
    """
    if count == 0:
        if not _valid_tail(payload, pos, end):
            raise ProtoDecodeError(f"DESC: {end - pos} trailing bytes are not a TLV block")
        return [], pos

    def try_from(at: int, offset: int, left: int) -> Optional[Tuple[List[ParamDesc], int]]:
        try:
            rec, body_end = _parse_record_body(payload, at, end)
        except ProtoDecodeError:
            return None
        if rec.index != ((first_index + offset) & 0xFFFF):
            return None
        for rec_end, tlvs in _record_tlv_runs(payload, body_end, end):
            try:
                finished = _finish_record(rec, tlvs, f"record at {at}")
            except ProtoDecodeError:
                continue
            if left == 1:
                if not _valid_tail(payload, rec_end, end):
                    continue
                return [finished], rec_end
            rest = try_from(rec_end, offset + 1, left - 1)
            if rest is not None:
                return [finished] + rest[0], rest[1]
        return None

    result = try_from(pos, 0, count)
    if result is None:
        raise ProtoDecodeError(
            f"DESC: cannot split {count} records out of {end - pos} bytes at {pos}"
        )
    return result

def parse_desc(payload: bytes) -> DescFrame:
    """Parse ``DSP_DESC``; raises :class:`ProtoDecodeError` on malformed input."""
    n = len(payload)
    if n < DESC_HEADER_SIZE:
        raise ProtoDecodeError(f"DESC: header is {DESC_HEADER_SIZE} bytes, got {n}")
    pos = 0
    first_index, pos = _read_u16(payload, pos, n, "DESC.first_index")
    count, pos = _read_u16(payload, pos, n, "DESC.count")
    params_left, pos = _read_u16(payload, pos, n, "DESC.params_left")
    layout_fp, pos = _read_u32(payload, pos, n, "DESC.layout_fp")

    records, tail_pos = _split_records(payload, pos, n, first_index, count)

    # Everything the records did not consume is the identity TLV block.
    # §3.2.3: it goes in the first answer only ("тег ... только в первом ответе,
    # first_index = 0"), so on later pages the tail must be empty. Unknown tags
    # of the block are skipped (§3.2.1).
    name = core_version = fw_version = ""
    tail = list(iter_tlv(payload, tail_pos, n))
    if first_index != 0 and tail:
        raise ProtoDecodeError(
            f"DESC: identity TLVs on a page with first_index {first_index}"
        )
    for tlv in tail:
        if tlv.tag in IDENTITY_TLVS:
            if tlv.tag == TLV_NAME:
                name = _decode_utf8(tlv.value, "DESC.NAME")
            elif tlv.tag == TLV_CORE_VERSION:
                core_version = _decode_utf8(tlv.value, "DESC.CORE_VERSION")
            else:
                fw_version = _decode_utf8(tlv.value, "DESC.FW_VERSION")
        # Any other frame-level tag is skipped, as §3.2.1 requires.

    # §3.2.3: "TLV NAME/CORE_VERSION/FW_VERSION только в первом ответе
    # (first_index = 0)". A first page without them is malformed, not terse, so
    # a cut frame cannot pass for a complete one.
    if first_index == 0:
        missing = [
            label
            for label, value in (
                ("NAME", name),
                ("CORE_VERSION", core_version),
                ("FW_VERSION", fw_version),
            )
            if not value
        ]
        if missing:
            raise ProtoDecodeError(
                f"DESC: first page without mandatory TLV(s): {', '.join(missing)}"
            )

    return DescFrame(
        first_index=first_index,
        count=count,
        params_left=params_left,
        layout_fp=layout_fp,
        records=tuple(records),
        name=name,
        core_version=core_version,
        fw_version=fw_version,
    )


@dataclass(frozen=True)
class StateFrame:
    first_index: int
    count: int
    params_left: int
    layout_fp: int
    values: Tuple[float, ...]


def parse_state(payload: bytes) -> StateFrame:
    """Parse ``DSP_STATE``; raises :class:`ProtoDecodeError` on malformed input."""
    n = len(payload)
    if n < DESC_HEADER_SIZE:
        raise ProtoDecodeError(f"STATE: header is {DESC_HEADER_SIZE} bytes, got {n}")
    pos = 0
    first_index, pos = _read_u16(payload, pos, n, "STATE.first_index")
    count, pos = _read_u16(payload, pos, n, "STATE.count")
    params_left, pos = _read_u16(payload, pos, n, "STATE.params_left")
    layout_fp, pos = _read_u32(payload, pos, n, "STATE.layout_fp")

    # §3.2.4: the header says how many values follow, so the length is exact.
    if n - pos != count * 4:
        raise ProtoDecodeError(
            f"STATE: count {count} needs {count * 4} value bytes, payload has {n - pos}"
        )
    values: List[float] = []
    for _ in range(count):
        v, pos = _read_f32(payload, pos, n, "STATE.value")
        values.append(v)
    return StateFrame(
        first_index=first_index,
        count=count,
        params_left=params_left,
        layout_fp=layout_fp,
        values=tuple(values),
    )


def crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF). Check: b'123456789' -> 0x29B1."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


@dataclass(frozen=True)
class Frame:
    type: int
    flags: int
    seq: int
    payload: bytes


def encode_frame(msg_type: int, payload: bytes = b"", flags: int = 0, seq: int = 0) -> bytes:
    if len(payload) > MAX_PAYLOAD:
        raise ValueError(f"payload too large: {len(payload)} > {MAX_PAYLOAD}")
    body = struct.pack("<BBBH", msg_type & 0xFF, flags & 0xFF, seq & 0xFF, len(payload)) + payload
    body += struct.pack("<H", crc16(body))
    out = bytearray([END])
    for byte in body:
        if byte == END:
            out.extend((ESC, ESC_END))
        elif byte == ESC:
            out.extend((ESC, ESC_ESC))
        else:
            out.append(byte)
    out.append(END)
    return bytes(out)


# ---- v0.1 encoders (used by the demo module and by the tests) ----------------


def put_u16(v: int) -> bytes:
    return struct.pack("<H", int(v) & 0xFFFF)


def put_u32(v: int) -> bytes:
    return struct.pack("<I", int(v) & 0xFFFFFFFF)


def put_f32(v: float) -> bytes:
    return struct.pack("<f", float(v))


def encode_tlv(tag: int, value: bytes) -> bytes:
    if len(value) > 0xFF:
        raise ValueError(f"TLV 0x{tag:02X} value is {len(value)} bytes, u8 length is 255")
    return bytes([tag & 0xFF, len(value)]) + bytes(value)


def encode_enum_items(items: Sequence[str]) -> bytes:
    """``u8 n`` then ``n × (u8 len + UTF-8)``, checked against §3.2.3 limits."""
    if len(items) > ENUM_ITEMS_MAX:
        raise ValueError(f"{len(items)} enum items, limit is {ENUM_ITEMS_MAX}")
    body = bytearray([len(items)])
    for item in items:
        raw = item.encode("utf-8")
        if len(raw) > 0xFF:
            raise ValueError(f"enum item is {len(raw)} bytes, u8 length is 255")
        body.append(len(raw))
        body.extend(raw)
    if len(body) > ENUM_ITEMS_MAX_BYTES:
        raise ValueError(
            f"ENUM_ITEMS value is {len(body)} bytes, limit is {ENUM_ITEMS_MAX_BYTES}"
        )
    return bytes(body)


def encode_caps(
    *,
    dsp_proto_version: int,
    layout_fp: int,
    param_count: int,
    slot_count: int,
    feature_bits: int,
    max_rate_hz: int,
    slot_bits_mask: int,
    name: str = "",
    core_version: str = "",
    fw_version: str = "",
) -> bytes:
    """Build a ``DSP_CAPS`` payload: 18 fixed bytes, then the identity TLVs."""
    out = bytearray()
    out.append(int(dsp_proto_version) & 0xFF)
    out += put_u32(layout_fp)
    out += put_u16(param_count)
    out += put_u16(slot_count)
    out += put_u32(feature_bits)
    out += put_u32(max_rate_hz)
    out.append(int(slot_bits_mask) & 0xFF)
    if name:
        out += encode_tlv(TLV_NAME, name.encode("utf-8"))
    if core_version:
        out += encode_tlv(TLV_CORE_VERSION, core_version.encode("utf-8"))
    if fw_version:
        out += encode_tlv(TLV_FW_VERSION, fw_version.encode("utf-8"))
    return bytes(out)


def encode_desc_record(rec: "ParamDesc") -> bytes:
    """One ``DSP_DESC`` record: 29 fixed bytes + id + optional GROUP/ENUM_ITEMS."""
    raw_id = rec.param_id.encode("utf-8")
    if not 1 <= len(raw_id) <= ID_MAX_LEN:
        raise ValueError(f"id {rec.param_id!r} is {len(raw_id)} bytes, 1..{ID_MAX_LEN} allowed")
    out = bytearray()
    out += put_u16(rec.index)
    out += put_u16(rec.slot)
    out.append(int(rec.type) & 0xFF)
    out.append(int(rec.scale) & 0xFF)
    out.append(int(rec.flags) & 0xFF)
    out.append(4)  # value_size: every value is f32
    out += put_f32(rec.min)
    out += put_f32(rec.max)
    out += put_f32(rec.default)
    out += put_f32(rec.step)
    out += put_f32(rec.smooth_ms)
    out.append(len(raw_id))
    out += raw_id
    if rec.group:
        raw_group = rec.group.encode("utf-8")
        if len(raw_group) > GROUP_MAX_LEN:
            raise ValueError(f"group is {len(raw_group)} bytes, limit is {GROUP_MAX_LEN}")
        out += encode_tlv(TLV_GROUP, raw_group)
    if rec.type == PARAM_TYPE_ENUM:
        out += encode_tlv(TLV_ENUM_ITEMS, encode_enum_items(rec.enum_items))
    return bytes(out)


def encode_desc(
    *,
    first_index: int,
    params_left: int,
    layout_fp: int,
    records: Sequence["ParamDesc"],
    name: str = "",
    core_version: str = "",
    fw_version: str = "",
) -> bytes:
    """Build a ``DSP_DESC`` payload.

    Raises ``ValueError`` when the payload would exceed ``MAX_PAYLOAD``: §3.2.3
    forbids cutting a record or splitting it between frames, so an over-long
    answer is a firmware defect, not something to truncate here.
    """
    out = bytearray()
    out += put_u16(first_index)
    out += put_u16(len(records))
    out += put_u16(params_left)
    out += put_u32(layout_fp)
    for rec in records:
        out += encode_desc_record(rec)
    if name:
        out += encode_tlv(TLV_NAME, name.encode("utf-8"))
    if core_version:
        out += encode_tlv(TLV_CORE_VERSION, core_version.encode("utf-8"))
    if fw_version:
        out += encode_tlv(TLV_FW_VERSION, fw_version.encode("utf-8"))
    if len(out) > MAX_PAYLOAD:
        raise ValueError(f"DESC payload is {len(out)} bytes, limit is {MAX_PAYLOAD}")
    return bytes(out)


def encode_state(
    *, first_index: int, params_left: int, layout_fp: int, values: Sequence[float]
) -> bytes:
    """Build a ``DSP_STATE`` payload; 127 values is the largest legal frame."""
    out = bytearray()
    out += put_u16(first_index)
    out += put_u16(len(values))
    out += put_u16(params_left)
    out += put_u32(layout_fp)
    for v in values:
        out += put_f32(v)
    if len(out) > MAX_PAYLOAD:
        raise ValueError(f"STATE payload is {len(out)} bytes, limit is {MAX_PAYLOAD}")
    return bytes(out)


def desc_record_size(rec: "ParamDesc") -> int:
    """Encoded size of one record, for the per-frame budget check."""
    return len(encode_desc_record(rec))


class SlipDecoder:
    """Byte-at-a-time SLIP + CRC decoder matching proto/dfe_proto.c."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self._esc = False
        self._dropping = False
        self.frames_ok = 0
        self.err_crc = 0
        self.err_len = 0
        self.err_overlong = 0
        self.err_escape = 0

    def reset_partial(self) -> None:
        """Reset incomplete frame on reconnect; keep error counters."""
        self._buf.clear()
        self._esc = False
        self._dropping = False

    def feed(self, byte: int) -> Optional[Frame]:
        if byte == END:
            return self._finish()
        if self._dropping:
            return None
        if self._esc:
            self._esc = False
            if byte == ESC_END:
                byte = END
            elif byte == ESC_ESC:
                byte = ESC
            else:
                self._dropping = True
                self._buf.clear()
                self.err_escape += 1
                return None
        elif byte == ESC:
            self._esc = True
            return None

        if len(self._buf) >= MAX_FRAME_SIZE:
            self._dropping = True
            self._buf.clear()
            self.err_overlong += 1
            return None

        self._buf.append(byte)
        return None

    def _finish(self) -> Optional[Frame]:
        # Match proto/dfe_proto.c finish(): END closes the current attempt.
        # A dangling ESC right before END is an escape error for this frame only;
        # esc/dropping must be cleared so the next frame is not discarded.
        if self._dropping:
            self._dropping = False
            self._esc = False
            self._buf.clear()
            return None
        if self._esc:
            self._esc = False
            self._buf.clear()
            self.err_escape += 1
            return None
        if not self._buf:
            return None
        if len(self._buf) < 7:
            self._buf.clear()
            self.err_len += 1
            return None

        msg_type, flags, seq, length = struct.unpack_from("<BBBH", self._buf, 0)
        body_len = 5 + length
        if length > MAX_PAYLOAD or len(self._buf) != body_len + 2:
            self._buf.clear()
            self.err_len += 1
            return None

        want_crc = struct.unpack_from("<H", self._buf, body_len)[0]
        got_crc = crc16(self._buf[:body_len])
        payload = bytes(self._buf[5:body_len])
        self._buf.clear()

        if want_crc != got_crc:
            self.err_crc += 1
            return None

        self.frames_ok += 1
        return Frame(type=msg_type, flags=flags, seq=seq, payload=payload)


def parse_tlv(data: bytes) -> Dict[int, bytes]:
    out: Dict[int, bytes] = {}
    pos = 0
    n = len(data)
    while pos + 2 <= n:
        tag = data[pos]
        ln = data[pos + 1]
        if pos + 2 + ln > n:
            break
        out[tag] = data[pos + 2 : pos + 2 + ln]
        pos += 2 + ln
    return out


# ---- Payload builders (host -> module) --------------------------------------

def pack_set_volume(volume_cdb: int, mute: int, balance_db: int) -> bytes:
    v = max(-32768, min(32767, int(volume_cdb)))
    m = 1 if mute else 0
    b = max(-128, min(127, int(balance_db)))
    return struct.pack("<hBb", v, m, b)


def pack_subscribe(streams_mask: int, rate_hz: int) -> bytes:
    hz = max(0, min(30, int(rate_hz)))
    return struct.pack("<HB", streams_mask & 0xFFFF, hz)


# ---- Payload parsers (module -> host) ---------------------------------------

def unpack_pong(payload: bytes) -> Optional[Tuple[int, int, int, int]]:
    if len(payload) < 5:
        return None
    return struct.unpack_from("<BBBH", payload, 0)


def unpack_ack(payload: bytes) -> Optional[Tuple[int, int]]:
    if len(payload) < 2:
        return None
    return payload[0], payload[1]


def unpack_volume(payload: bytes) -> Optional[dict]:
    if len(payload) < 5:
        return None
    cdb, mute, bal, owner = struct.unpack_from("<hBbB", payload, 0)
    return {"volume_cdb": cdb, "mute": 1 if mute else 0, "balance_db": bal, "owner": owner}


def unpack_meters(payload: bytes) -> Optional[dict]:
    if len(payload) < 2:
        return None
    mask = struct.unpack_from("<H", payload, 0)[0]
    res: dict = {"mask": mask}
    if (mask & STREAM_LEVELS) and len(payload) >= 10:
        pl, pr, rl, rr = struct.unpack_from("<hhhh", payload, 2)
        res["out_peak_db"] = [
            None if pl <= SILENCE_CDB else pl / 100.0,
            None if pr <= SILENCE_CDB else pr / 100.0,
        ]
        res["out_rms_db"] = [
            None if rl <= SILENCE_CDB else rl / 100.0,
            None if rr <= SILENCE_CDB else rr / 100.0,
        ]
    return res


def unpack_event(payload: bytes) -> Optional[dict]:
    if len(payload) < 1:
        return None
    code = payload[0]
    tlv = parse_tlv(payload[1:])
    ev: dict = {"code": code, "name": EVT_NAMES.get(code, f"0x{code:02X}")}
    if TLV_RATE_HZ in tlv and len(tlv[TLV_RATE_HZ]) == 4:
        ev["rate_hz"] = struct.unpack("<I", tlv[TLV_RATE_HZ])[0]
    if TLV_SLOT_BITS in tlv and len(tlv[TLV_SLOT_BITS]) == 1:
        ev["slot_bits"] = tlv[TLV_SLOT_BITS][0]
    return ev


def unpack_log(payload: bytes) -> Optional[dict]:
    if len(payload) < 1:
        return None
    level_num = payload[0]
    level = {1: "ERROR", 2: "WARN"}.get(level_num, str(level_num))
    tlv = parse_tlv(payload[1:])
    text = tlv.get(TLV_TEXT, b"").decode("utf-8", errors="replace")
    return {"level": level, "text": text}
