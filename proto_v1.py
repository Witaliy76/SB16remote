"""DFE protocol v1.0 — READ side (module -> host) plus the GET requests.

Source of truth: ``Witaliy76/DFE_proto``, ``docs/PROTOCOL.md``, branch ``main``,
commit ``997f688``. Section numbers in this file refer to that document. The
``docs/PROTOCOL.md`` that used to live in this repository was a v0.x draft and
is **not** implemented here: only v1.0 exists for this module — no v0 mode, no
v0.1 layouts, and the LOG text tag is ``0x20`` only (``0x31`` is not read).

Scope (step M-2): decoders for the responses of §1.2-§1.4, §5-§9, §15 and §23,
the eight GET requests that ask for them, and the two fingerprints of §13/§19.
Deliberately **not** here: UI, session, demo module, SET_* commands, METERS
(§20), SCOPE, presets and the rest of the registry. This module is not wired
into the application yet.

The frame layer is not reimplemented: SLIP, CRC-16/CCITT-FALSE, the 5-byte
header and the 520-byte payload limit come from :mod:`codec` (§14), which is
shared with the v0 transport. Only payload layouts live here.

Strictness (§31). A module response may be longer than this document says —
extra bytes at the end are skipped *where a count or a record length defines the
boundary*. A TLV, a ``tlv_len``, a ``name_len`` or a ``unit_len`` that runs
outside the frame rejects the **whole** frame, because the bytes the frame
claims to carry are not there; the same applies to a record that does not fit.
Unknown TLVs are skipped. Unknown ACK codes are read as FAILED (§15).
"""

from __future__ import annotations

import math
import struct
import zlib
from dataclasses import dataclass
from enum import IntEnum
from typing import Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

# The frame layer (§14) and the shared error type come from the v0 codec, so a
# caller can catch one exception class for both protocol generations.
from codec import (  # noqa: F401  (re-exported for callers of this module)
    FLAG_IS_ACK,
    FLAG_WANT_ACK,
    MAX_PAYLOAD,
    Frame,
    ProtoDecodeError,
    SlipDecoder,
    crc16,
    encode_frame,
    encode_tlv,
)

__all__ = [
    "ProtoDecodeError",
    "AckResult",
    "Pong",
    "ProtocolInfo",
    "DeviceInfo",
    "SessionInfo",
    "Caps",
    "SlotRecord",
    "BlockDescFrame",
    "MeterRecord",
    "MeterDescFrame",
    "ParamDesc",
    "DescFrame",
    "StateFrame",
    "AckFrame",
    "LogFrame",
    "EventFrame",
    "ParamEvent",
    "BlockEvent",
    "BypassState",
    "VolumeState",
    "SlotLoad",
    "LoadFrame",
    "EqCurve",
    "MeterPair",
    "MetersFrame",
    "PresetTransfer",
    "PresetEntry",
    "PresetListFrame",
    "PresetDataFrame",
    "PresetContentRecord",
    "PresetContentFrame",
    "decode_pong",
    "decode_protocol_info",
    "decode_device_info",
    "decode_caps",
    "decode_block_desc",
    "decode_meter_desc",
    "decode_desc",
    "decode_state",
    "decode_param",
    "decode_block_event",
    "decode_bypass_state",
    "decode_volume_state",
    "decode_load",
    "decode_eq_curve",
    "decode_meters",
    "meter_value",
    "meter_is_no_data",
    "meters_pair_limit",
    "counter_delta",
    "decode_ack",
    "decode_log",
    "decode_event",
    "encode_ping",
    "encode_get_protocol_info",
    "encode_get_device_info",
    "encode_get_caps",
    "encode_get_block_desc",
    "encode_get_meter_desc",
    "encode_get_desc",
    "encode_get_state",
    "encode_set_param_index",
    "encode_set_param_id",
    "encode_param",
    "encode_set_block",
    "encode_bypass_read",
    "encode_bypass",
    "encode_volume_read",
    "encode_volume",
    "encode_subscribe",
    "encode_get_load",
    "encode_load",
    "encode_get_eq_curve",
    "decode_session_info",
    "encode_session_open",
    "encode_session_close",
    "encode_volume_owner_read",
    "encode_volume_owner",
    "decode_preset_transfer",
    "decode_preset_list",
    "decode_preset_data",
    "decode_preset_content",
    "encode_preset_begin",
    "encode_preset_chunk",
    "encode_preset_commit",
    "encode_get_preset_list",
    "encode_get_preset",
    "encode_preset_apply",
    "encode_preset_delete",
    "encode_preset_content",
    "preset_crc32",
    "fnv1a32",
    "layout_fingerprint",
    "meters_fingerprint",
    "is_service_param",
]

# ---- Message types (§32 registry) -------------------------------------------

MSG_PING = 0x0D
MSG_GET_CAPS = 0x40                      # DSP_GET_CAPS
MSG_GET_DESC = 0x41                      # DSP_GET_DESC
MSG_GET_STATE = 0x42                     # DSP_GET_STATE
MSG_SET_PARAM = 0x43                     # DSP_SET_PARAM (§10)
MSG_SET_BLOCK = 0x44                     # SET_BLOCK (§11)
MSG_PRESET_BEGIN = 0x45                  # start a preset transfer (§26)
MSG_PRESET_CHUNK = 0x46                  # one piece of a preset (§26)
MSG_PRESET_COMMIT = 0x47                 # commit a preset transfer (§26)
MSG_VOLUME = 0x48                        # DSP_SET_VOLUME / read (§17)
MSG_SUBSCRIBE = 0x49                     # DSP_SUBSCRIBE (§18)
MSG_BYPASS = 0x4C                        # BYPASS (§16)
MSG_VOLUME_OWNER = 0x4D                  # volume owner, read/write (§27)
MSG_GET_EQ_CURVE = 0x4E                  # (§22)
MSG_GET_BLOCK_DESC = 0x4F
MSG_GET_LOAD = 0x50                      # (§21)
MSG_GET_DEVICE_INFO = 0x51
MSG_GET_PROTOCOL_INFO = 0x52
MSG_SESSION_OPEN = 0x53                  # SESSION_OPEN (§2.2)
MSG_SESSION_CLOSE = 0x54                 # SESSION_CLOSE (§2.2)
MSG_GET_PRESET_LIST = 0x55               # preset list request (§26)
MSG_PRESET_APPLY = 0x56                  # apply a stored preset (§26)
MSG_PRESET_DELETE = 0x57                 # delete a stored preset (§26)
MSG_GET_METER_DESC = 0x5C
MSG_GET_PRESET = 0x5D                    # read stored preset content (§26)

MSG_EVENT = 0x89
MSG_LOG = 0x8A
MSG_PONG = 0x8B
MSG_CAPS = 0xC0                          # DSP_CAPS
MSG_DESC = 0xC1                          # DSP_DESC
MSG_STATE = 0xC2                         # DSP_STATE
MSG_PARAM = 0xC3                         # DSP_PARAM (§10.1)
MSG_VOLUME_STATE = 0xC4                  # DSP_VOLUME (§17)
MSG_METERS = 0xC6                        # (§20)
MSG_LOAD = 0xC8                          # (§21)
MSG_EQ_CURVE = 0xCA                      # (§22)
MSG_BLOCK_DESC = 0xCB
MSG_BYPASS_STATE = 0xCC                  # (§16)
MSG_BLOCK_EVENT = 0xCD                   # (§11)
MSG_DEVICE_INFO = 0xD0
MSG_PROTOCOL_INFO = 0xD1
MSG_SESSION_INFO = 0xD2                  # SESSION_INFO (§2.2)
MSG_PRESET_LIST = 0xD3                   # preset list reply (§26)
MSG_PRESET_TRANSFER = 0xD8               # BEGIN reply: transfer_id, max_chunk
MSG_PRESET_DATA = 0xD9                   # stored preset content piece (§26)
MSG_METER_DESC = 0xD7
MSG_ACK = 0xFE

#: ``dsp_proto_version`` / ``PONG.protocol`` of this document (§1.2, §6).
DSP_PROTO_VERSION_V1 = 3

# ---- TLV tags --------------------------------------------------------------
#
# §31: "TLV-теги действуют внутри своего типа сообщения" — the same byte means
# different things in different messages. The names below are the canonical
# names of §8 (DSP_DESC) and §23; the overloads are listed next to them and are
# read per message, never globally.

TLV_TEXT = 0x20            # LOG text (§23) — the only text tag of v1.0
TLV_RATE_HZ = 0x32         # EVENT FORMAT_CHANGED: u32 (§23)
TLV_SLOT_BITS = 0x33       # EVENT FORMAT_CHANGED: u8 (§23)
TLV_NAME = 0x34            # DEVICE_INFO / CAPS / DESC identity; STATE_RESYNC revision
TLV_CORE_VERSION = 0x35    # CAPS / DESC identity; STATE_RESYNC reason
TLV_FW_VERSION = 0x36      # DEVICE_INFO / CAPS / DESC identity; PRESET_APPLIED id
TLV_LABEL = 0x37           # DSP_DESC record
TLV_ENUM_ITEMS = 0x38      # DSP_DESC record; DEVICE_INFO MODEL
TLV_GROUP = 0x39           # DSP_DESC record; DEVICE_INFO HW_VERSION
TLV_UNIT = 0x3A            # DSP_DESC record; DEVICE_INFO MANUFACTURER
TLV_SERIAL_NUMBER = 0x3B   # DEVICE_INFO
TLV_UI_HINT = 0x3C         # DSP_DESC record
TLV_PRECISION = 0x3D       # DSP_DESC record
TLV_EXPECTED_REVISION = 0x3E  # optional guard on host write commands (§10)
TLV_ACTUAL_RATE_HZ = 0x3F  # ACK (§15)

# ---- "Known tag" sets, one per message -------------------------------
#
# These are the tags the document lists for a message (§1.4, §6, §8, §23). Only a
# tag from that table can make a frame "repeated": an unknown tag is skipped by
# §31 and repeating it changes nothing.

#: §1.4 DEVICE_INFO table.
DEVICE_INFO_TLV_TAGS: FrozenSet[int] = frozenset(
    (TLV_NAME, TLV_FW_VERSION, TLV_ENUM_ITEMS, TLV_GROUP, TLV_UNIT, TLV_SERIAL_NUMBER)
)

#: §6: the three identity TLVs, also used in the first DESC frame.
IDENTITY_TLV_TAGS: FrozenSet[int] = frozenset((TLV_NAME, TLV_CORE_VERSION, TLV_FW_VERSION))

#: §8 record table.
DESC_RECORD_TLV_TAGS: FrozenSet[int] = frozenset(
    (TLV_LABEL, TLV_ENUM_ITEMS, TLV_GROUP, TLV_UNIT, TLV_UI_HINT, TLV_PRECISION)
)

#: §15: the one TLV ACK may carry.
ACK_TLV_TAGS: FrozenSet[int] = frozenset((TLV_ACTUAL_RATE_HZ,))

#: §23 LOG: the only tag is the text one, 0x20.
LOG_TLV_TAGS: FrozenSet[int] = frozenset((TLV_TEXT,))

# ---- Limits from the document ----------------------------------------------

PONG_SIZE = 5                       # §1.2
PROTOCOL_INFO_SIZE = 21             # §1.3
DEVICE_INFO_FIXED = 24              # §1.4
CAPS_FIXED = 18                     # §6
BLOCK_DESC_HEADER = 14              # §7
METER_DESC_HEADER = 10              # §19
DESC_HEADER = 10                    # §8
STATE_HEADER = 14                   # §9

NAME_MAX = 31                       # §1.4, §6
VERSION_MAX = 23                    # §1.4, §6
SLOT_NAME_MAX = 31                  # §7
TYPE_ID_MAX = 31                    # §7
PARAM_ID_MAX = 63                   # §5, §8
METER_ID_MAX = 63                   # §19
METER_UNIT_MAX = 15                 # §19
GROUP_MAX = 39                      # §8
UNIT_MAX = 15                       # §8
LABEL_MAX = 31                      # §8
ENUM_ITEMS_MAX = 16                 # §8: n <= 16
ENUM_ITEMS_MAX_BYTES = 128          # §8: value up to 128 bytes
UI_HINT_SIZE = 2                    # §8
PRECISION_MAX = 6                   # §8
DESC_RECORD_FIXED = 29              # §8: fixed part before id_len
DESC_RECORD_MAX = 321               # §8: the worst legal record
STATE_MAX_VALUES = 126              # §9: "в кадре не больше 126 значений"

PARAM_EVENT_SIZE = 18               # §10.1 DSP_PARAM
BLOCK_EVENT_SIZE = 15               # §11
BYPASS_STATE_SIZE = 10              # §16
VOLUME_STATE_SIZE = 13              # §17
SESSION_INFO_SIZE = 12              # §2.2
SESSION_CLIENT_ID = 16              # §2.2 SESSION_OPEN client_id
SESSION_NAME_MAX = 31               # §2.2: name 1..31
SESSION_VERSION_MAX = 23            # §2.2: version 1..23
PRESET_ID_SIZE = 16                 # §26: preset_id is 16 bytes
PRESET_NAME_MAX = 31                # §26: name 1..31
PRESET_FORMAT_VERSION = 1           # §26: the only format this version accepts
PRESET_MAX_CHUNK = 510              # §26: CHUNK len and max_chunk are 1..510
PRESET_CONTENT_SLOT_NAME_MAX = 31   # §26 record type 1: slot name 1..31
PRESET_CONTENT_ID_MAX = 63          # §26 record type 2/3: full id 1..63
LOAD_SIZE = 11                      # §21: fixed part before the optional tail
LOAD_HAS_SLOTS = 0x01               # §21: flags bit 0
EQ_POINTS_MAX = 128                 # §22: 1..128 requested points
EQ_POINTS_DEFAULT_MAX = EQ_POINTS_MAX  # a module may send fewer than requested

# ---- Stream bits of SUBSCRIBE / METERS (§18, §20) --------------------------

STREAM_LEVELS = 1 << 0              # LEVELS: output peak/rms
STREAM_EFFECTIVE = 1 << 5           # EFFECTIVE: Coordinator values
STREAM_BLOCK_METERS = 1 << 6        # BLOCK_METERS: block meter list

#: §20: "Биты 1–4 в версиях 1.x не используются"; a frame carrying one is damaged.
STREAM_RESERVED_BITS = 0x001E

#: §20: bits this version knows. Higher bits are future streams whose data
#: follows the known ones, and the host skips them (§20, §31).
STREAMS_KNOWN = STREAM_LEVELS | STREAM_EFFECTIVE | STREAM_BLOCK_METERS

#: §20: "тишина -32768" — a level reading of this value means no signal.
SILENCE_CDB = -32768

SUBSCRIBE_MASK_MAX_LEN = 32         # §18: mask_len 1..32
SUBSCRIBE_RATE_MAX_HZ = 30          # §18: rate 1..30, larger is clipped by the module

#: §20 (spec main): pair limits per frame are **upper** bounds, never minimums.
#: One list holds up to 85 pairs, levels plus one list 84, two lists 84 together,
#: levels plus two lists 83. A frame may carry any smaller number, including 0.
METERS_MAX_PAIRS_ONE_LIST = 85
METERS_MAX_PAIRS_LEVELS_ONE_LIST = 84
METERS_MAX_PAIRS_TWO_LISTS = 84
METERS_MAX_PAIRS_LEVELS_TWO_LISTS = 83

# ---- Feature bits, DSP_CAPS.feature_bits (§6.1) ----------------------------

FEAT_EQ_CURVE = 1 << 0
FEAT_STATE = 1 << 1
FEAT_SET_BY_ID = 1 << 2
FEAT_PARAM_EVENT = 1 << 3
FEAT_ENUM_ITEMS = 1 << 4
FEAT_METERS = 1 << 5
FEAT_BLOCK_DESC = 1 << 6
FEAT_SET_BLOCK = 1 << 7
FEAT_BYPASS_RW = 1 << 8
FEAT_LOAD = 1 << 10
FEAT_BLOCK_EVENT = 1 << 14
FEAT_PRESET_STORAGE = 1 << 15        # §6.1 bit 15, §26 device-side presets
FEAT_METER_DESC = 1 << 23

# ---- Protocol feature bits, PROTOCOL_INFO.protocol_feature_bits (§1.3) -----

PROTO_FEAT_SESSION = 1 << 0
PROTO_FEAT_MULTI_SESSION = 1 << 1
PROTO_FEAT_MULTI_CONTROLLER = 1 << 2
PROTO_FEAT_STATE_REVISION = 1 << 3
PROTO_FEAT_SECURITY_ROLES = 1 << 4
PROTO_FEAT_DYNAMIC_UI_METADATA = 1 << 5
PROTO_FEAT_EXPECTED_REVISION = 1 << 6

# ---- Session roles (§2.2) --------------------------------------------------

ROLE_OBSERVER = 1
ROLE_CONTROLLER = 2
ROLE_ADMIN = 3
ROLE_MIN = ROLE_OBSERVER
ROLE_MAX = ROLE_ADMIN
ROLE_NAMES = {
    ROLE_OBSERVER: "Observer",
    ROLE_CONTROLLER: "Controller",
    ROLE_ADMIN: "Admin",
}

# ---- Volume owner (§27) ----------------------------------------------------

OWNER_SHARED = 0
OWNER_MODULE = 1
OWNER_HOST = 2
OWNER_MAX = OWNER_HOST

# ---- Block slot flags (§7) -------------------------------------------------

SLOT_FLAG_IS_BLOCK = 1 << 0
SLOT_FLAG_PRESENT = 1 << 1
SLOT_FLAG_ENABLED = 1 << 2
SLOT_FLAG_CAN_DISABLE = 1 << 3
SLOT_FLAG_AUTO_OFF = 1 << 4
SLOT_FLAG_PERSISTED = 1 << 5
SLOT_FLAGS_RESERVED = 0xC0          # §7: bits 6-7 are reserved, 0

# ---- Parameter record flags (§8) -------------------------------------------

PARAM_FLAG_ADVANCED = 1 << 0
PARAM_FLAG_READ_ONLY = 1 << 1
PARAM_FLAG_REQUIRES_RESTART = 1 << 2
PARAM_FLAG_HIDDEN = 1 << 3
PARAM_FLAG_VOLATILE = 1 << 4
PARAM_FLAG_AUTO_CAPABLE = 1 << 5
PARAM_FLAGS_RESERVED = 0xC0         # §8: bits 6-7 are reserved, 0

# ---- Parameter type / scale (§8) -------------------------------------------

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

# ---- Meter kind / value type (§19) -----------------------------------------

METER_KIND_COMMON = 0
METER_KIND_LEVEL = 1
METER_KIND_REDUCTION = 2
METER_KIND_GAIN = 3
METER_KIND_COUNTER = 4
METER_KIND_FLAG = 5

METER_VALUE_F32 = 0
METER_VALUE_U32 = 1

# ---- UI hint widgets (§8) --------------------------------------------------

UI_WIDGET_AUTO = 0
UI_WIDGET_SLIDER = 1
UI_WIDGET_NUMBER = 2
UI_WIDGET_SWITCH = 3
UI_WIDGET_SELECT = 4
UI_WIDGET_READ_ONLY = 5
UI_WIDGET_MAX = UI_WIDGET_READ_ONLY

# ---- Events (§23) ----------------------------------------------------------

EVT_I2S_CLOCK_LOST = 0x03
EVT_BOOTED = 0x04
EVT_CLOCK_BACK = 0x40
EVT_FORMAT_CHANGED = 0x41
EVT_FORMAT_ERROR = 0x42
EVT_OVERLOAD = 0x43
EVT_PRESET_APPLIED = 0x44
EVT_DEVICE_READY = 0x45
EVT_DSP_LAYOUT_CHANGED = 0x48
EVT_DEVICE_RESTARTING = 0x49
EVT_STATE_RESYNC = 0x4A

EVENT_NAMES = {
    EVT_I2S_CLOCK_LOST: "I2S_CLOCK_LOST",
    EVT_BOOTED: "BOOTED",
    EVT_CLOCK_BACK: "CLOCK_BACK",
    EVT_FORMAT_CHANGED: "FORMAT_CHANGED",
    EVT_FORMAT_ERROR: "FORMAT_ERROR",
    EVT_OVERLOAD: "OVERLOAD",
    EVT_PRESET_APPLIED: "PRESET_APPLIED",
    EVT_DEVICE_READY: "DEVICE_READY",
    EVT_DSP_LAYOUT_CHANGED: "DSP_LAYOUT_CHANGED",
    EVT_DEVICE_RESTARTING: "DEVICE_RESTARTING",
    EVT_STATE_RESYNC: "STATE_RESYNC",
}

# STATE_RESYNC causes (§3.3)
RESYNC_REASON_OVERFLOW = 1
RESYNC_REASON_MASS_CHANGE = 2
RESYNC_REASON_PRESET = 3
RESYNC_REASON_NAMES = {
    RESYNC_REASON_OVERFLOW: "OVERFLOW",
    RESYNC_REASON_MASS_CHANGE: "MASS_CHANGE",
    RESYNC_REASON_PRESET: "PRESET",
}

#: §26: inside EVENT 0x44 these two tags mean preset_id and "how many skipped".
#: 0x36 is FW_VERSION in CAPS/DEVICE_INFO and 0x37 is LABEL in a DESC record:
#: §31 says tags live inside their message, so both are read per message.
TLV_PRESET_ID = 0x36
TLV_PRESET_SKIPPED = 0x37

#: §23: the TAG of a known event depends on its code (§3.3, §23, §26).
EVENT_TLV_TAGS: Dict[int, FrozenSet[int]] = {
    EVT_FORMAT_CHANGED: frozenset((TLV_RATE_HZ, TLV_SLOT_BITS)),
    EVT_STATE_RESYNC: frozenset((TLV_NAME, TLV_CORE_VERSION)),      # §3.3
    EVT_PRESET_APPLIED: frozenset((TLV_PRESET_ID, TLV_PRESET_SKIPPED)),  # §26
}

# ---- ACK results (§15) -----------------------------------------------------


class AckResult(IntEnum):
    """``u8 result`` of ACK (§15). ``STALE_LAYOUT`` is 9, not 5."""

    OK = 0
    BAD_ARG = 1
    BUSY = 2
    UNSUPPORTED = 3
    FAILED = 4
    UNAUTHORIZED = 5
    CONFLICT = 6
    NOT_FOUND = 7
    RATE_LIMITED = 8
    STALE_LAYOUT = 9
    TOO_LARGE = 10
    INTERNAL = 11


# ---- Bounded reading -------------------------------------------------------


class _Cur:
    """Cursor over one payload where every read either fits or raises.

    Nothing here can index past ``end``: a truncated frame becomes a
    :class:`ProtoDecodeError` in the decoder, never an ``IndexError`` in the
    reader thread.
    """

    __slots__ = ("_buf", "pos", "end", "where")

    def __init__(
        self, buf: bytes, pos: int = 0, end: Optional[int] = None, where: str = "payload"
    ) -> None:
        self._buf = buf
        self.pos = pos
        self.end = len(buf) if end is None else end
        self.where = where

    @property
    def left(self) -> int:
        return self.end - self.pos

    def _need(self, n: int, what: str) -> None:
        if n < 0:
            raise ProtoDecodeError(f"{self.where}.{what}: negative length {n}")
        if self.pos + n > self.end:
            raise ProtoDecodeError(
                f"{self.where}.{what}: need {n} bytes at {self.pos}, have {self.left}"
            )

    def u8(self, what: str) -> int:
        self._need(1, what)
        v = self._buf[self.pos]
        self.pos += 1
        return v

    def u16(self, what: str) -> int:
        self._need(2, what)
        v = self._buf[self.pos] | (self._buf[self.pos + 1] << 8)
        self.pos += 2
        return v

    def i8(self, what: str) -> int:
        v = self.u8(what)
        return v - 0x100 if v >= 0x80 else v

    def i16(self, what: str) -> int:
        v = self.u16(what)
        return v - 0x10000 if v >= 0x8000 else v

    def u32(self, what: str) -> int:
        self._need(4, what)
        b = self._buf
        p = self.pos
        v = b[p] | (b[p + 1] << 8) | (b[p + 2] << 16) | (b[p + 3] << 24)
        self.pos += 4
        return v

    def f32(self, what: str) -> float:
        raw = self.u32(what)
        return struct.unpack("<f", struct.pack("<I", raw))[0]

    def take(self, n: int, what: str) -> bytes:
        self._need(n, what)
        out = bytes(self._buf[self.pos : self.pos + n])
        self.pos += n
        return out

    def text(self, n: int, what: str) -> str:
        return _utf8(self.take(n, what), what)


def _utf8(raw: bytes, what: str) -> str:
    """UTF-8 without a terminator (§ "Общие правила"); invalid → error, not a repair."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProtoDecodeError(f"{what}: not valid UTF-8 ({exc})") from None


def _tlv_run(
    cur: _Cur, what: str, known: Optional[FrozenSet[int]] = None
) -> List[Tuple[int, bytes]]:
    """Read TLVs from ``cur.pos`` to ``cur.end``; a short item rejects the frame.

    Unknown tags are returned to the caller, which ignores them (§31). A **known**
    tag repeated inside one message rejects the whole frame, and that is the only
    place the rule lives: §1.4 ("поле из этой таблицы ... пришло дважды"), §6
    ("TLV пришёл дважды"), §8 ("известный TLV ... повторяется") and §23 ("повторный
    ... делают сообщение повреждённым") all state it for the fields they list.
    An unknown tag is not in that table, so repeating it stays harmless — it is
    skipped either way, and §31 promises that unknown tags do not break a frame.
    """
    out: List[Tuple[int, bytes]] = []
    seen: Set[int] = set()
    while cur.pos < cur.end:
        if cur.left < 2:
            raise ProtoDecodeError(f"{what}: TLV header truncated at {cur.pos}, {cur.left} left")
        tag = cur.u8(f"{what}.tag")
        ln = cur.u8(f"{what}.len")
        if cur.left < ln:
            raise ProtoDecodeError(
                f"{what}: TLV 0x{tag:02X} length {ln} runs past the frame "
                f"({cur.left} bytes left)"
            )
        if known is not None and tag in known:
            if tag in seen:
                raise ProtoDecodeError(f"{what}: TLV 0x{tag:02X} appears twice")
            seen.add(tag)
        out.append((tag, cur.take(ln, f"{what}.value")))
    return out


def _need_len(value: bytes, lo: int, hi: int, what: str) -> bytes:
    """Check a TLV value against its documented length range (§1.4, §6)."""
    n = len(value)
    if n < lo or n > hi:
        raise ProtoDecodeError(f"{what}: length {n} outside {lo}..{hi}")
    return value


def _fixed(payload: bytes, size: int, what: str) -> _Cur:
    """Cursor over a fixed-size message whose tail may be longer than documented.

    §31: "Ответы и события модуля можно удлинять с конца в новой minor-версии:
    хост **пропускает лишние байты**." A shorter payload is still an error — the
    fields this version knows are simply not there.
    """
    n = len(payload)
    if n < size:
        raise ProtoDecodeError(f"{what}: payload is {n} bytes, need at least {size}")
    return _Cur(payload, 0, size, what)


# ---- §1.2 PONG -------------------------------------------------------------


@dataclass(frozen=True)
class Pong:
    protocol: int
    fw_major: int
    fw_minor: int
    fw_build: int

    @property
    def is_v1(self) -> bool:
        """§1.2: ``protocol`` is 3 for v1.0. One PONG alone does not prove DFE."""
        return self.protocol == DSP_PROTO_VERSION_V1


def decode_pong(payload: bytes) -> Pong:
    # §31: a longer PONG is a later-minor extension; the known 5 bytes are read
    # and the rest skipped. Shorter is a damaged frame.
    cur = _fixed(payload, PONG_SIZE, "PONG")
    return Pong(
        protocol=cur.u8("protocol"),
        fw_major=cur.u8("fw_major"),
        fw_minor=cur.u8("fw_minor"),
        fw_build=cur.u16("fw_build"),
    )


# ---- §1.3 PROTOCOL_INFO ----------------------------------------------------


@dataclass(frozen=True)
class ProtocolInfo:
    major: int
    minor: int
    patch: int
    min_compatible_minor: int
    max_payload: int
    max_inflight: int
    transport_bits: int
    protocol_feature_bits: int
    session_id: int
    state_revision: int

    @property
    def feature_bits(self) -> int:
        """Alias used by the golden vectors (§1.3 names it ``protocol_feature_bits``)."""
        return self.protocol_feature_bits

    def has(self, bit: int) -> bool:
        return bool(self.protocol_feature_bits & bit)

    @property
    def is_v1(self) -> bool:
        return self.major == 1


def decode_protocol_info(payload: bytes) -> ProtocolInfo:
    # §31: longer is an extension of a later minor version; extra bytes skipped.
    cur = _fixed(payload, PROTOCOL_INFO_SIZE, "PROTOCOL_INFO")
    return ProtocolInfo(
        major=cur.u8("major"),
        minor=cur.u8("minor"),
        patch=cur.u8("patch"),
        min_compatible_minor=cur.u8("min_compatible_minor"),
        max_payload=cur.u16("max_payload"),
        max_inflight=cur.u8("max_inflight"),
        transport_bits=cur.u16("transport_bits"),
        protocol_feature_bits=cur.u32("protocol_feature_bits"),
        session_id=cur.u32("session_id"),
        state_revision=cur.u32("state_revision"),
    )


# ---- §1.4 DEVICE_INFO ------------------------------------------------------


@dataclass(frozen=True)
class DeviceInfo:
    device_id: bytes
    boot_id: int
    device_class: int
    max_sessions: int
    active_sessions: int
    flags: int
    name: str = ""
    fw_version: str = ""
    model: str = ""
    hw_version: str = ""
    manufacturer: str = ""
    serial_number: str = ""


def decode_device_info(payload: bytes) -> DeviceInfo:
    n = len(payload)
    if n < DEVICE_INFO_FIXED:
        raise ProtoDecodeError(f"DEVICE_INFO: need {DEVICE_INFO_FIXED} fixed bytes, got {n}")
    cur = _Cur(payload, 0, n, "DEVICE_INFO")
    device_id = cur.take(16, "device_id")
    boot_id = cur.u32("boot_id")
    device_class = cur.u8("device_class")
    max_sessions = cur.u8("max_sessions")
    active_sessions = cur.u8("active_sessions")
    flags = cur.u8("flags")

    name = fw_version = model = hw_version = manufacturer = serial_number = ""
    for tag, value in _tlv_run(cur, "DEVICE_INFO", DEVICE_INFO_TLV_TAGS):
        if tag == TLV_NAME:
            name = _utf8(_need_len(value, 1, NAME_MAX, "DEVICE_INFO.NAME"), "DEVICE_INFO.NAME")
        elif tag == TLV_FW_VERSION:
            fw_version = _utf8(
                _need_len(value, 1, VERSION_MAX, "DEVICE_INFO.FW_VERSION"),
                "DEVICE_INFO.FW_VERSION",
            )
        elif tag == TLV_ENUM_ITEMS:  # 0x38 = MODEL in this message
            model = _utf8(_need_len(value, 1, NAME_MAX, "DEVICE_INFO.MODEL"), "DEVICE_INFO.MODEL")
        elif tag == TLV_GROUP:  # 0x39 = HW_VERSION
            hw_version = _utf8(
                _need_len(value, 1, VERSION_MAX, "DEVICE_INFO.HW_VERSION"),
                "DEVICE_INFO.HW_VERSION",
            )
        elif tag == TLV_UNIT:  # 0x3A = MANUFACTURER
            manufacturer = _utf8(
                _need_len(value, 1, NAME_MAX, "DEVICE_INFO.MANUFACTURER"),
                "DEVICE_INFO.MANUFACTURER",
            )
        elif tag == TLV_SERIAL_NUMBER:
            serial_number = _utf8(
                _need_len(value, 1, NAME_MAX, "DEVICE_INFO.SERIAL_NUMBER"),
                "DEVICE_INFO.SERIAL_NUMBER",
            )
        # Any other tag: skipped (§31).

    missing = [
        label for label, got in (("NAME", name), ("FW_VERSION", fw_version)) if not got
    ]
    if missing:
        raise ProtoDecodeError(f"DEVICE_INFO: mandatory TLV(s) missing: {', '.join(missing)}")

    return DeviceInfo(
        device_id=device_id,
        boot_id=boot_id,
        device_class=device_class,
        max_sessions=max_sessions,
        active_sessions=active_sessions,
        flags=flags,
        name=name,
        fw_version=fw_version,
        model=model,
        hw_version=hw_version,
        manufacturer=manufacturer,
        serial_number=serial_number,
    )


# ---- §2.2 SESSION_INFO -----------------------------------------------------


@dataclass(frozen=True)
class SessionInfo:
    """``SESSION_INFO`` 0xD2, 12 bytes (§2.2)."""

    session_id: int
    granted_role: int
    max_inflight: int
    heartbeat_s: int
    session_flags: int
    boot_id: int

    @property
    def role_name(self) -> str:
        return ROLE_NAMES.get(self.granted_role, f"role {self.granted_role}")

    @property
    def has_heartbeat(self) -> bool:
        """§2.2: ``heartbeat_s = 0`` means the module does not check liveness."""
        return self.heartbeat_s > 0

    @property
    def flags_reserved(self) -> bool:
        """§2.2: ``session_flags`` is reserved and 0 in this version."""
        return self.session_flags != 0


def decode_session_info(payload: bytes) -> SessionInfo:
    # §31: a longer SESSION_INFO is a later-minor extension; extra bytes skipped.
    cur = _fixed(payload, SESSION_INFO_SIZE, "SESSION_INFO")
    return SessionInfo(
        session_id=cur.u32("session_id"),
        granted_role=cur.u8("granted_role"),
        max_inflight=cur.u8("max_inflight"),
        heartbeat_s=cur.u8("heartbeat_s"),
        session_flags=cur.u8("session_flags"),
        boot_id=cur.u32("boot_id"),
    )


# ---- §6 DSP_CAPS -----------------------------------------------------------


@dataclass(frozen=True)
class Caps:
    dsp_proto_version: int
    layout_fp: int
    param_count: int
    slot_count: int
    feature_bits: int
    max_rate_hz: int
    slot_bits_mask: int
    name: str
    core_version: str
    fw_version: str

    def has(self, bit: int) -> bool:
        """§6.1: the host looks at bits, never at the version number."""
        return bool(self.feature_bits & bit)

    @property
    def is_v1(self) -> bool:
        return self.dsp_proto_version == DSP_PROTO_VERSION_V1


def decode_caps(payload: bytes) -> Caps:
    n = len(payload)
    if n < CAPS_FIXED:
        raise ProtoDecodeError(f"CAPS: fixed part is {CAPS_FIXED} bytes, got {n}")
    cur = _Cur(payload, 0, n, "CAPS")
    version = cur.u8("dsp_proto_version")
    layout_fp = cur.u32("layout_fp")
    param_count = cur.u16("param_count")
    slot_count = cur.u16("slot_count")
    feature_bits = cur.u32("feature_bits")
    max_rate_hz = cur.u32("max_rate_hz")
    slot_bits_mask = cur.u8("slot_bits_mask")

    name = core_version = fw_version = ""
    for tag, value in _tlv_run(cur, "CAPS", IDENTITY_TLV_TAGS):
        if tag == TLV_NAME:
            name = _utf8(_need_len(value, 1, NAME_MAX, "CAPS.NAME"), "CAPS.NAME")
        elif tag == TLV_CORE_VERSION:
            core_version = _utf8(
                _need_len(value, 1, VERSION_MAX, "CAPS.CORE_VERSION"), "CAPS.CORE_VERSION"
            )
        elif tag == TLV_FW_VERSION:
            fw_version = _utf8(
                _need_len(value, 1, VERSION_MAX, "CAPS.FW_VERSION"), "CAPS.FW_VERSION"
            )

    # §6: all three are mandatory in every CAPS. Empty or over-long is a
    # firmware defect that the host must treat as a damaged frame.
    missing = [
        label
        for label, got in (
            ("NAME", name),
            ("CORE_VERSION", core_version),
            ("FW_VERSION", fw_version),
        )
        if not got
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


# ---- §7 BLOCK_DESC ---------------------------------------------------------


@dataclass(frozen=True)
class SlotRecord:
    slot: int
    flags: int
    name: str
    type_id: str
    extra_tlvs: Tuple[Tuple[int, bytes], ...] = ()

    @property
    def is_block(self) -> bool:
        return bool(self.flags & SLOT_FLAG_IS_BLOCK)

    @property
    def is_present(self) -> bool:
        return bool(self.flags & SLOT_FLAG_PRESENT)

    @property
    def is_enabled(self) -> bool:
        return bool(self.flags & SLOT_FLAG_ENABLED)

    @property
    def can_disable(self) -> bool:
        return bool(self.flags & SLOT_FLAG_CAN_DISABLE)

    @property
    def auto_off(self) -> bool:
        return bool(self.flags & SLOT_FLAG_AUTO_OFF)

    @property
    def persisted(self) -> bool:
        return bool(self.flags & SLOT_FLAG_PERSISTED)

    @property
    def is_running(self) -> bool:
        """§7: a block runs when ENABLED = 1 and AUTO_OFF = 0."""
        return self.is_enabled and not self.auto_off


@dataclass(frozen=True)
class BlockDescFrame:
    first_index: int
    count: int
    slots_left: int
    layout_fp: int
    state_revision: int
    records: Tuple[SlotRecord, ...]


def decode_block_desc(payload: bytes) -> BlockDescFrame:
    n = len(payload)
    if n < BLOCK_DESC_HEADER:
        raise ProtoDecodeError(f"BLOCK_DESC: header is {BLOCK_DESC_HEADER} bytes, got {n}")
    cur = _Cur(payload, 0, n, "BLOCK_DESC")
    first_index = cur.u16("first_index")
    count = cur.u16("count")
    slots_left = cur.u16("slots_left")
    layout_fp = cur.u32("layout_fp")
    state_revision = cur.u32("state_revision")

    records: List[SlotRecord] = []
    for i in range(count):
        where = f"BLOCK_DESC.record[{i}]"
        slot = cur.u16(f"{where}.slot")
        flags = cur.u8(f"{where}.flags")
        if flags & SLOT_FLAGS_RESERVED:
            raise ProtoDecodeError(f"{where}: reserved flag bits set (0x{flags:02X})")
        name_len = cur.u8(f"{where}.name_len")
        if not 1 <= name_len <= SLOT_NAME_MAX:
            raise ProtoDecodeError(f"{where}: name_len {name_len} outside 1..{SLOT_NAME_MAX}")
        name = cur.text(name_len, f"{where}.name")
        type_len = cur.u8(f"{where}.type_len")
        if not 1 <= type_len <= TYPE_ID_MAX:
            raise ProtoDecodeError(f"{where}: type_len {type_len} outside 1..{TYPE_ID_MAX}")
        type_id = cur.text(type_len, f"{where}.type_id")
        tlv_len = cur.u8(f"{where}.tlv_len")
        raw = cur.take(tlv_len, f"{where}.tlv")
        extra = _tlv_run(_Cur(raw, 0, len(raw), f"{where}.tlv"), f"{where}.tlv")
        records.append(
            SlotRecord(slot=slot, flags=flags, name=name, type_id=type_id,
                       extra_tlvs=tuple(extra))
        )
    # §31: anything after the last record is a later-minor extension; `count`
    # already told us where the records end, so it is skipped, not parsed.

    return BlockDescFrame(
        first_index=first_index,
        count=count,
        slots_left=slots_left,
        layout_fp=layout_fp,
        state_revision=state_revision,
        records=tuple(records),
    )


# ---- §19 METER_DESC --------------------------------------------------------


@dataclass(frozen=True)
class MeterRecord:
    index: int
    slot: int
    kind: int
    value_type: int
    min: float
    max: float
    meter_id: str
    unit: str = ""
    extra_tlvs: Tuple[Tuple[int, bytes], ...] = ()

    @property
    def kind_known(self) -> int:
        """§19: an unknown kind is read as "common" (0)."""
        if METER_KIND_COMMON <= self.kind <= METER_KIND_FLAG:
            return self.kind
        return METER_KIND_COMMON

    @property
    def value_size(self) -> int:
        return 4  # §19: f32 and u32 are both 4 bytes


@dataclass(frozen=True)
class MeterDescFrame:
    first_index: int
    count: int
    meters_left: int
    meters_fp: int
    records: Tuple[MeterRecord, ...]


def decode_meter_desc(payload: bytes) -> MeterDescFrame:
    n = len(payload)
    if n < METER_DESC_HEADER:
        raise ProtoDecodeError(f"METER_DESC: header is {METER_DESC_HEADER} bytes, got {n}")
    cur = _Cur(payload, 0, n, "METER_DESC")
    first_index = cur.u16("first_index")
    count = cur.u16("count")
    meters_left = cur.u16("meters_left")
    meters_fp = cur.u32("meters_fp")

    records: List[MeterRecord] = []
    for i in range(count):
        where = f"METER_DESC.record[{i}]"
        index = cur.u16(f"{where}.index")
        slot = cur.u16(f"{where}.slot")
        kind = cur.u8(f"{where}.kind")
        value_type = cur.u8(f"{where}.value_type")
        if value_type not in (METER_VALUE_F32, METER_VALUE_U32):
            raise ProtoDecodeError(f"{where}: value_type {value_type} is not 0 or 1")
        rmin = cur.f32(f"{where}.min")
        rmax = cur.f32(f"{where}.max")
        id_len = cur.u8(f"{where}.id_len")
        if not 1 <= id_len <= METER_ID_MAX:
            raise ProtoDecodeError(f"{where}: id_len {id_len} outside 1..{METER_ID_MAX}")
        meter_id = cur.text(id_len, f"{where}.id")
        unit_len = cur.u8(f"{where}.unit_len")
        if unit_len > METER_UNIT_MAX:
            raise ProtoDecodeError(f"{where}: unit_len {unit_len} above {METER_UNIT_MAX}")
        unit = cur.text(unit_len, f"{where}.unit")
        tlv_len = cur.u8(f"{where}.tlv_len")
        raw = cur.take(tlv_len, f"{where}.tlv")
        extra = _tlv_run(_Cur(raw, 0, len(raw), f"{where}.tlv"), f"{where}.tlv")
        records.append(
            MeterRecord(
                index=index,
                slot=slot,
                kind=kind,
                value_type=value_type,
                min=rmin,
                max=rmax,
                meter_id=meter_id,
                unit=unit,
                extra_tlvs=tuple(extra),
            )
        )

    return MeterDescFrame(
        first_index=first_index,
        count=count,
        meters_left=meters_left,
        meters_fp=meters_fp,
        records=tuple(records),
    )


# ---- §8 DSP_DESC -----------------------------------------------------------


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
    label: str = ""
    enum_items: Tuple[str, ...] = ()
    group: str = ""
    unit: str = ""
    ui_widget: Optional[int] = None
    ui_flags: int = 0
    precision: Optional[int] = None

    @property
    def type_name(self) -> str:
        return PARAM_TYPE_NAMES.get(self.type, f"?{self.type}")

    @property
    def is_advanced(self) -> bool:
        return bool(self.flags & PARAM_FLAG_ADVANCED)

    @property
    def is_read_only(self) -> bool:
        return bool(self.flags & PARAM_FLAG_READ_ONLY)

    @property
    def requires_restart(self) -> bool:
        return bool(self.flags & PARAM_FLAG_REQUIRES_RESTART)

    @property
    def is_hidden(self) -> bool:
        return bool(self.flags & PARAM_FLAG_HIDDEN)

    @property
    def is_volatile(self) -> bool:
        return bool(self.flags & PARAM_FLAG_VOLATILE)

    @property
    def is_auto_capable(self) -> bool:
        return bool(self.flags & PARAM_FLAG_AUTO_CAPABLE)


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


def _parse_enum_items(value: bytes, where: str) -> Tuple[str, ...]:
    """``u8 n`` then ``n × (u8 len + UTF-8)``; n <= 16, value <= 128 bytes (§8)."""
    n = len(value)
    if n < 1:
        raise ProtoDecodeError(f"{where}: empty value, needs a count byte")
    if n > ENUM_ITEMS_MAX_BYTES:
        raise ProtoDecodeError(f"{where}: {n} value bytes, limit is {ENUM_ITEMS_MAX_BYTES}")
    cur = _Cur(value, 0, n, where)
    count = cur.u8("n")
    if count > ENUM_ITEMS_MAX:
        raise ProtoDecodeError(f"{where}: {count} items, limit is {ENUM_ITEMS_MAX}")
    items: List[str] = []
    for i in range(count):
        ln = cur.u8(f"item[{i}].len")
        items.append(cur.text(ln, f"item[{i}]"))
    if cur.left:
        raise ProtoDecodeError(f"{where}: {cur.left} bytes after {count} items")
    return tuple(items)


def _decode_desc_record(cur: _Cur, where: str) -> ParamDesc:
    index = cur.u16(f"{where}.index")
    slot = cur.u16(f"{where}.slot")
    ptype = cur.u8(f"{where}.type")
    scale = cur.u8(f"{where}.scale")
    flags = cur.u8(f"{where}.flags")
    value_size = cur.u8(f"{where}.value_size")
    if ptype not in PARAM_TYPE_NAMES:
        raise ProtoDecodeError(f"{where}: type {ptype} is not 0..3")
    if scale not in (PARAM_SCALE_LIN, PARAM_SCALE_LOG):
        raise ProtoDecodeError(f"{where}: scale {scale} is not 0 or 1")
    if value_size != 4:
        raise ProtoDecodeError(f"{where}: value_size {value_size}, only 4 (f32) is defined")
    if flags & PARAM_FLAGS_RESERVED:
        raise ProtoDecodeError(f"{where}: reserved flag bits set (0x{flags:02X})")

    pmin = cur.f32(f"{where}.min")
    pmax = cur.f32(f"{where}.max")
    pdef = cur.f32(f"{where}.def")
    step = cur.f32(f"{where}.step")
    smooth_ms = cur.f32(f"{where}.smooth_ms")

    id_len = cur.u8(f"{where}.id_len")
    if not 1 <= id_len <= PARAM_ID_MAX:
        raise ProtoDecodeError(f"{where}: id_len {id_len} outside 1..{PARAM_ID_MAX}")
    param_id = cur.text(id_len, f"{where}.id")

    tlv_len = cur.u8(f"{where}.tlv_len")
    raw = cur.take(tlv_len, f"{where}.tlv")

    label = group = unit = ""
    enum_items: Tuple[str, ...] = ()
    ui_widget: Optional[int] = None
    ui_flags = 0
    precision: Optional[int] = None

    for tag, value in _tlv_run(
        _Cur(raw, 0, len(raw), f"{where}.tlv"), f"{where}.tlv", DESC_RECORD_TLV_TAGS
    ):
        if tag == TLV_LABEL:
            _need_len(value, 1, LABEL_MAX, f"{where}.LABEL")
            label = _utf8(value, f"{where}.LABEL")
        elif tag == TLV_ENUM_ITEMS:
            enum_items = _parse_enum_items(value, f"{where}.ENUM_ITEMS")
        elif tag == TLV_GROUP:
            _need_len(value, 1, GROUP_MAX, f"{where}.GROUP")
            group = _utf8(value, f"{where}.GROUP")
        elif tag == TLV_UNIT:
            _need_len(value, 1, UNIT_MAX, f"{where}.UNIT")
            unit = _utf8(value, f"{where}.UNIT")
        elif tag == TLV_UI_HINT:
            if len(value) != UI_HINT_SIZE:
                raise ProtoDecodeError(
                    f"{where}.UI_HINT: {len(value)} bytes, expected {UI_HINT_SIZE}"
                )
            widget = value[0]
            if widget > UI_WIDGET_MAX:
                raise ProtoDecodeError(f"{where}.UI_HINT: widget {widget} above {UI_WIDGET_MAX}")
            ui_widget = widget
            ui_flags = value[1]
        elif tag == TLV_PRECISION:
            if len(value) != 1:
                raise ProtoDecodeError(f"{where}.PRECISION: {len(value)} bytes, expected 1")
            if value[0] > PRECISION_MAX:
                raise ProtoDecodeError(
                    f"{where}.PRECISION: {value[0]} decimals above {PRECISION_MAX}"
                )
            precision = value[0]
        # Any other tag: skipped (§31).

    # §8: ENUM_ITEMS is mandatory for ENUM ("обязателен для ENUM"). A non-ENUM
    # record carrying it is contradictory; the strict reading rejects it, as the
    # v0.1 codec did — see the report.
    if ptype == PARAM_TYPE_ENUM and not enum_items:
        raise ProtoDecodeError(f"{where}: record {param_id!r} is ENUM without ENUM_ITEMS")
    if ptype != PARAM_TYPE_ENUM and enum_items:
        raise ProtoDecodeError(
            f"{where}: record {param_id!r} is {PARAM_TYPE_NAMES[ptype]} but carries ENUM_ITEMS"
        )

    return ParamDesc(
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
        label=label,
        enum_items=enum_items,
        group=group,
        unit=unit,
        ui_widget=ui_widget,
        ui_flags=ui_flags,
        precision=precision,
    )


def decode_desc(payload: bytes) -> DescFrame:
    n = len(payload)
    if n < DESC_HEADER:
        raise ProtoDecodeError(f"DESC: header is {DESC_HEADER} bytes, got {n}")
    cur = _Cur(payload, 0, n, "DESC")
    first_index = cur.u16("first_index")
    count = cur.u16("count")
    params_left = cur.u16("params_left")
    layout_fp = cur.u32("layout_fp")

    # Every record carries `tlv_len`, so a record is self-delimiting: `count`
    # and the record lengths decide the boundaries, with no search needed.
    records = [_decode_desc_record(cur, f"DESC.record[{i}]") for i in range(count)]

    name = core_version = fw_version = ""
    if first_index == 0:
        # §8: on the first page the three identity TLVs of §6 follow the
        # records. They are mandatory, so a cut frame cannot pass as complete.
        for tag, value in _tlv_run(cur, "DESC.identity", IDENTITY_TLV_TAGS):
            if tag == TLV_NAME:
                name = _utf8(_need_len(value, 1, NAME_MAX, "DESC.NAME"), "DESC.NAME")
            elif tag == TLV_CORE_VERSION:
                core_version = _utf8(
                    _need_len(value, 1, VERSION_MAX, "DESC.CORE_VERSION"), "DESC.CORE_VERSION"
                )
            elif tag == TLV_FW_VERSION:
                fw_version = _utf8(
                    _need_len(value, 1, VERSION_MAX, "DESC.FW_VERSION"), "DESC.FW_VERSION"
                )
        missing = [
            label
            for label, got in (
                ("NAME", name),
                ("CORE_VERSION", core_version),
                ("FW_VERSION", fw_version),
            )
            if not got
        ]
        if missing:
            raise ProtoDecodeError(
                f"DESC: first page without mandatory TLV(s): {', '.join(missing)}"
            )
    # §31: a response may be longer than this document says, and `count` plus the
    # record lengths already bound this page, so anything after the last record
    # on a later page is skipped rather than parsed. Requiring a well-formed TLV
    # run there would reject a frame §31 tells the host to accept. The identity
    # block is documented for first_index = 0 only, so it means nothing here.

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


def _encode_enum_items_value(items: Sequence[str]) -> bytes:
    """Pack ENUM_ITEMS TLV value (``u8 n`` then items); same limits as §8."""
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


def encode_desc_record_codec(rec: "object") -> bytes:
    """One §8 record from a :class:`codec.ParamDesc` (host demo / tests).

    The v1 wire adds ``tlv_len`` after ``id``; legacy v0.1 encoders omit it.
    """
    raw_id = rec.param_id.encode("utf-8")
    if not 1 <= len(raw_id) <= PARAM_ID_MAX:
        raise ValueError(f"id {rec.param_id!r} is {len(raw_id)} bytes, 1..{PARAM_ID_MAX} allowed")
    tlv_body = bytearray()
    label = getattr(rec, "label", "") or ""
    if label:
        raw_label = label.encode("utf-8")
        if len(raw_label) > LABEL_MAX:
            raise ValueError(f"label is {len(raw_label)} bytes, limit is {LABEL_MAX}")
        tlv_body += encode_tlv(TLV_LABEL, raw_label)
    if rec.group:
        raw_group = rec.group.encode("utf-8")
        if len(raw_group) > GROUP_MAX:
            raise ValueError(f"group is {len(raw_group)} bytes, limit is {GROUP_MAX}")
        tlv_body += encode_tlv(TLV_GROUP, raw_group)
    unit = getattr(rec, "unit", "") or ""
    if unit:
        raw_unit = unit.encode("utf-8")
        if len(raw_unit) > UNIT_MAX:
            raise ValueError(f"unit is {len(raw_unit)} bytes, limit is {UNIT_MAX}")
        tlv_body += encode_tlv(TLV_UNIT, raw_unit)
    if rec.type == PARAM_TYPE_ENUM:
        tlv_body += encode_tlv(TLV_ENUM_ITEMS, _encode_enum_items_value(rec.enum_items))
    widget = getattr(rec, "ui_widget", None)
    if widget is not None:
        tlv_body += encode_tlv(
            TLV_UI_HINT, bytes((int(widget) & 0xFF, int(getattr(rec, "ui_flags", 0)) & 0xFF))
        )
    precision = getattr(rec, "precision", None)
    if precision is not None:
        tlv_body += encode_tlv(TLV_PRECISION, bytes((int(precision) & 0xFF,)))
    tlv_bytes = bytes(tlv_body)
    if len(tlv_bytes) > 0xFF:
        raise ValueError(f"record TLVs are {len(tlv_bytes)} bytes, tlv_len is u8")

    out = bytearray()
    out += struct.pack("<HH", int(rec.index), int(rec.slot))
    out.append(int(rec.type) & 0xFF)
    out.append(int(rec.scale) & 0xFF)
    out.append(int(rec.flags) & 0xFF)
    out.append(4)
    out += struct.pack("<ffff", float(rec.min), float(rec.max), float(rec.default), float(rec.step))
    out += struct.pack("<f", float(rec.smooth_ms))
    out.append(len(raw_id))
    out += raw_id
    out.append(len(tlv_bytes))
    out += tlv_bytes
    return bytes(out)


def desc_record_size_codec(rec: "object") -> int:
    return len(encode_desc_record_codec(rec))


def encode_desc(
    *,
    first_index: int,
    params_left: int,
    layout_fp: int,
    records: Sequence[object],
    name: str = "",
    core_version: str = "",
    fw_version: str = "",
) -> bytes:
    """Build a §8 ``DSP_DESC`` payload from :class:`codec.ParamDesc` records."""
    out = bytearray()
    out += struct.pack("<HHH", int(first_index) & 0xFFFF, len(records) & 0xFFFF, int(params_left) & 0xFFFF)
    out += struct.pack("<I", int(layout_fp) & 0xFFFFFFFF)
    for rec in records:
        out += encode_desc_record_codec(rec)
    if name:
        out += encode_tlv(TLV_NAME, name.encode("utf-8"))
    if core_version:
        out += encode_tlv(TLV_CORE_VERSION, core_version.encode("utf-8"))
    if fw_version:
        out += encode_tlv(TLV_FW_VERSION, fw_version.encode("utf-8"))
    if len(out) > MAX_PAYLOAD:
        raise ValueError(f"DESC payload is {len(out)} bytes, limit is {MAX_PAYLOAD}")
    return bytes(out)


# ---- §9 DSP_STATE ----------------------------------------------------------


@dataclass(frozen=True)
class StateFrame:
    first_index: int
    count: int
    params_left: int
    layout_fp: int
    state_revision: int
    values: Tuple[float, ...]


def decode_state(payload: bytes) -> StateFrame:
    n = len(payload)
    if n < STATE_HEADER:
        raise ProtoDecodeError(f"STATE: header is {STATE_HEADER} bytes, got {n}")
    cur = _Cur(payload, 0, n, "STATE")
    first_index = cur.u16("first_index")
    count = cur.u16("count")
    params_left = cur.u16("params_left")
    layout_fp = cur.u32("layout_fp")
    state_revision = cur.u32("state_revision")

    # §9: at most 126 values per frame; 127 would not fit 520 bytes.
    if count > STATE_MAX_VALUES:
        raise ProtoDecodeError(f"STATE: count {count} above {STATE_MAX_VALUES} per frame")
    values = tuple(cur.f32(f"value[{i}]") for i in range(count))
    # §31: extra bytes after the values are a later-minor extension; `count`
    # bounds the values, so they are skipped.

    return StateFrame(
        first_index=first_index,
        count=count,
        params_left=params_left,
        layout_fp=layout_fp,
        state_revision=state_revision,
        values=values,
    )


# ---- §10.1 DSP_PARAM -------------------------------------------------------


@dataclass(frozen=True)
class ParamEvent:
    """``DSP_PARAM`` 0xC3, 18 bytes (§10.1): one setting changed, from any source."""

    index: int
    value: float
    layout_fp: int
    state_revision: int
    origin_session_id: int


def decode_param(payload: bytes) -> ParamEvent:
    # §31: longer is a later-minor extension; the known 18 bytes are read.
    cur = _fixed(payload, PARAM_EVENT_SIZE, "PARAM")
    return ParamEvent(
        index=cur.u16("index"),
        value=cur.f32("value"),
        layout_fp=cur.u32("layout_fp"),
        state_revision=cur.u32("state_revision"),
        origin_session_id=cur.u32("origin_session_id"),
    )


def encode_param(
    index: int,
    value: float,
    layout_fp: int,
    state_revision: int,
    origin_session_id: int,
) -> bytes:
    """§10.1 ``DSP_PARAM`` 0xC3, 18 bytes. Demo and tests; the module owns the real one."""
    return struct.pack(
        "<HfIII",
        _u16(index, "index"),
        struct.unpack("<f", _f32(value, "value"))[0],
        _u32(layout_fp, "layout_fp"),
        _u32(state_revision, "state_revision"),
        _u32(origin_session_id, "origin_session_id"),
    )


# ---- §11 BLOCK_EVENT -------------------------------------------------------


@dataclass(frozen=True)
class BlockEvent:
    """``BLOCK_EVENT`` 0xCD, 15 bytes (§11): block on/off, carries slot flags."""

    slot: int
    flags: int
    layout_fp: int
    state_revision: int
    origin_session_id: int

    @property
    def is_block(self) -> bool:
        return bool(self.flags & SLOT_FLAG_IS_BLOCK)

    @property
    def is_present(self) -> bool:
        return bool(self.flags & SLOT_FLAG_PRESENT)

    @property
    def is_enabled(self) -> bool:
        return bool(self.flags & SLOT_FLAG_ENABLED)

    @property
    def can_disable(self) -> bool:
        return bool(self.flags & SLOT_FLAG_CAN_DISABLE)

    @property
    def auto_off(self) -> bool:
        return bool(self.flags & SLOT_FLAG_AUTO_OFF)

    @property
    def persisted(self) -> bool:
        return bool(self.flags & SLOT_FLAG_PERSISTED)

    @property
    def is_running(self) -> bool:
        """§7: a block runs when ENABLED = 1 and AUTO_OFF = 0."""
        return self.is_enabled and not self.auto_off


def decode_block_event(payload: bytes) -> BlockEvent:
    # §31: longer accepted, extra bytes skipped.
    cur = _fixed(payload, BLOCK_EVENT_SIZE, "BLOCK_EVENT")
    return BlockEvent(
        slot=cur.u16("slot"),
        flags=cur.u8("flags"),
        layout_fp=cur.u32("layout_fp"),
        state_revision=cur.u32("state_revision"),
        origin_session_id=cur.u32("origin_session_id"),
    )


# ---- §16 BYPASS_STATE ------------------------------------------------------


@dataclass(frozen=True)
class BypassState:
    """``BYPASS_STATE`` 0xCC, 10 bytes (§16)."""

    on: int
    transitioning: int
    state_revision: int
    origin_session_id: int

    @property
    def is_on(self) -> bool:
        return self.on == 1

    @property
    def is_settled(self) -> bool:
        """§16: the second 0xCC carries ``transitioning = 0`` after the crossfade."""
        return self.transitioning == 0


def decode_bypass_state(payload: bytes) -> BypassState:
    cur = _fixed(payload, BYPASS_STATE_SIZE, "BYPASS_STATE")
    return BypassState(
        on=cur.u8("on"),
        transitioning=cur.u8("transitioning"),
        state_revision=cur.u32("state_revision"),
        origin_session_id=cur.u32("origin_session_id"),
    )


# ---- §17 VOLUME_STATE ------------------------------------------------------


@dataclass(frozen=True)
class VolumeState:
    """``DSP_VOLUME`` 0xC4, 13 bytes (§17)."""

    volume_cdb: int
    mute: int
    balance_db: int
    owner: int
    state_revision: int
    origin_session_id: int

    @property
    def is_muted(self) -> bool:
        return self.mute == 1

    @property
    def volume_db(self) -> float:
        """Hundredths of a dB are the wire unit (§17)."""
        return self.volume_cdb / 100.0


def decode_volume_state(payload: bytes) -> VolumeState:
    cur = _fixed(payload, VOLUME_STATE_SIZE, "VOLUME_STATE")
    return VolumeState(
        volume_cdb=cur.i16("volume_cdb"),
        mute=cur.u8("mute"),
        balance_db=cur.i8("balance_db"),
        owner=cur.u8("owner"),
        state_revision=cur.u32("state_revision"),
        origin_session_id=cur.u32("origin_session_id"),
    )


# ---- §21 LOAD --------------------------------------------------------------


@dataclass(frozen=True)
class SlotLoad:
    slot: int
    mean_cdeg: int
    peak_cdeg: int


@dataclass(frozen=True)
class LoadFrame:
    """``LOAD`` 0xC8, 11 fixed bytes plus an optional per-slot tail (§21)."""

    flags: int
    mean_cdeg: int
    peak_cdeg: int
    overload_count: int
    window_ms: int
    layout_fp: Optional[int] = None
    slots: Tuple[SlotLoad, ...] = ()

    @property
    def has_slots(self) -> bool:
        return bool(self.flags & LOAD_HAS_SLOTS)


def decode_load(payload: bytes) -> LoadFrame:
    n = len(payload)
    if n < LOAD_SIZE:
        raise ProtoDecodeError(f"LOAD: need {LOAD_SIZE} fixed bytes, got {n}")
    cur = _Cur(payload, 0, n, "LOAD")
    flags = cur.u8("flags")
    mean_cdeg = cur.u16("mean_cdeg")
    peak_cdeg = cur.u16("peak_cdeg")
    overload_count = cur.u32("overload_count")
    window_ms = cur.u16("window_ms")

    layout_fp: Optional[int] = None
    slots: Tuple[SlotLoad, ...] = ()
    if flags & LOAD_HAS_SLOTS:
        # §21: with bit 0 set the tail is mandatory. A cut tail is a damaged
        # frame — the flag promised data that is not there.
        layout_fp = cur.u32("layout_fp")
        count = cur.u8("count")
        records: List[SlotLoad] = []
        for i in range(count):
            where = f"LOAD.slots[{i}]"
            records.append(
                SlotLoad(
                    slot=cur.u16(f"{where}.slot"),
                    mean_cdeg=cur.u16(f"{where}.mean_cdeg"),
                    peak_cdeg=cur.u16(f"{where}.peak_cdeg"),
                )
            )
        slots = tuple(records)

    return LoadFrame(
        flags=flags,
        mean_cdeg=mean_cdeg,
        peak_cdeg=peak_cdeg,
        overload_count=overload_count,
        window_ms=window_ms,
        layout_fp=layout_fp,
        slots=slots,
    )


def encode_load(
    *,
    flags: int = 0,
    mean_cdeg: int = 0,
    peak_cdeg: int = 0,
    overload_count: int = 0,
    window_ms: int = 0,
    layout_fp: Optional[int] = None,
    slots: Tuple[SlotLoad, ...] = (),
) -> bytes:
    """§21: ``LOAD`` 0xC8 — 11 fixed bytes plus optional per-slot tail."""
    out = bytearray()
    out.append(_u8(flags, "flags"))
    out += struct.pack(
        "<HH",
        _u16(mean_cdeg, "mean_cdeg"),
        _u16(peak_cdeg, "peak_cdeg"),
    )
    out += struct.pack("<I", _u32(overload_count, "overload_count"))
    out += struct.pack("<H", _u16(window_ms, "window_ms"))
    if flags & LOAD_HAS_SLOTS:
        if layout_fp is None:
            raise ValueError("layout_fp is required when LOAD_HAS_SLOTS is set")
        out += struct.pack("<I", _u32(layout_fp, "layout_fp"))
        out.append(_u8(len(slots), "count"))
        for i, slot in enumerate(slots):
            out += struct.pack(
                "<HHH",
                _u16(slot.slot, f"slots[{i}].slot"),
                _u16(slot.mean_cdeg, f"slots[{i}].mean_cdeg"),
                _u16(slot.peak_cdeg, f"slots[{i}].peak_cdeg"),
            )
    return bytes(out)


# ---- §22 EQ_CURVE ----------------------------------------------------------


@dataclass(frozen=True)
class EqCurve:
    """``EQ_CURVE`` 0xCA (§22): ``n × i16`` in hundredths of a dB."""

    slot: int
    f_min_hz: int
    f_max_hz: int
    points: Tuple[int, ...]


def decode_eq_curve(payload: bytes) -> EqCurve:
    n = len(payload)
    if n < 7:
        raise ProtoDecodeError(f"EQ_CURVE: header is 7 bytes, got {n}")
    cur = _Cur(payload, 0, n, "EQ_CURVE")
    slot = cur.u16("slot")
    f_min_hz = cur.u16("f_min_hz")
    f_max_hz = cur.u16("f_max_hz")
    count = cur.u8("n")
    if count > EQ_POINTS_MAX:
        raise ProtoDecodeError(f"EQ_CURVE: {count} points above {EQ_POINTS_MAX}")
    points = tuple(cur.i16(f"points[{i}]") for i in range(count))
    # §22: "Точек может прийти меньше запрошенных" — `n` bounds the points, so a
    # longer frame is an extension and its tail is skipped (§31).

    return EqCurve(slot=slot, f_min_hz=f_min_hz, f_max_hz=f_max_hz, points=points)


# ---- §20 METERS ------------------------------------------------------------


@dataclass(frozen=True)
class MeterPair:
    """One meter reading: the index plus the **raw** 4 bytes (§20).

    The bytes are kept as a u32 because the meaning depends on the meter's
    ``value_type`` from METER_DESC (§19): f32 (NaN = "no data") or u32. Use
    :func:`meter_value` to convert once that type is known.
    """

    index: int
    bits: int


@dataclass(frozen=True)
class MetersFrame:
    """``METERS`` 0xC6 (§20): the mask says which streams this frame carries."""

    streams_mask: int
    peak_l: Optional[int] = None
    peak_r: Optional[int] = None
    rms_l: Optional[int] = None
    rms_r: Optional[int] = None
    layout_fp: Optional[int] = None
    effective: Tuple[MeterPair, ...] = ()
    meters_fp: Optional[int] = None
    block: Tuple[MeterPair, ...] = ()

    @property
    def has_levels(self) -> bool:
        return bool(self.streams_mask & STREAM_LEVELS)

    @property
    def has_effective(self) -> bool:
        return bool(self.streams_mask & STREAM_EFFECTIVE)

    @property
    def has_block_meters(self) -> bool:
        return bool(self.streams_mask & STREAM_BLOCK_METERS)

    def levels_db(self) -> Tuple[Optional[float], ...]:
        """Peak/RMS in dBFS; ``None`` where the module sent ``-32768`` (silence)."""
        out: List[Optional[float]] = []
        for value in (self.peak_l, self.peak_r, self.rms_l, self.rms_r):
            if value is None or value <= SILENCE_CDB:
                out.append(None)
            else:
                out.append(value / 100.0)
        return tuple(out)


def _meter_list(cur: _Cur, what: str) -> Tuple[int, Tuple[MeterPair, ...]]:
    """``u32 fp | u8 count | count × (u16 index | 4 raw bytes)`` (§20)."""
    fp = cur.u32(f"{what}.fp")
    count = cur.u8(f"{what}.count")
    pairs: List[MeterPair] = []
    for i in range(count):
        index = cur.u16(f"{what}[{i}].index")
        bits = cur.u32(f"{what}[{i}].bits")
        pairs.append(MeterPair(index=index, bits=bits))
    return fp, tuple(pairs)


def decode_meters(payload: bytes) -> MetersFrame:
    """Parse ``METERS`` following the mask order of §20 exactly.

    The document fixes both the order (ascending bit) and the contents. Bits the
    document does not define for 1.x are a firmware defect: §20 says bits 1–4 are
    unused, and the golden vector ``meters_reserved_stream`` rejects such a frame.
    Bits above 6 are future streams (``meters_future_stream``): their data comes
    after the known streams and is not decoded, so this parser stops after the
    last known stream instead of failing.

    Pair counts are **upper** bounds only (§20, main): one list holds up to 85
    pairs, levels plus one list 84, two lists 84 together, levels plus two lists
    83 — a frame may carry fewer, including ``count = 0`` for a stream whose bit
    is set ("если в потоке нечего передать ... хост принимает и ``count = 0``").
    A pair whose f32 is NaN is a value, not an error: NaN means "no data" (block
    off, bypass, no measurement), and such a pair is still transmitted.
    """
    n = len(payload)
    if n < 2:
        raise ProtoDecodeError(f"METERS: need a 2-byte mask, got {n}")
    cur = _Cur(payload, 0, n, "METERS")
    mask = cur.u16("streams_mask")
    if mask & STREAM_RESERVED_BITS:
        raise ProtoDecodeError(
            f"METERS: reserved stream bit(s) 0x{mask & STREAM_RESERVED_BITS:04X} set (§20)"
        )

    peak_l = peak_r = rms_l = rms_r = None
    if mask & STREAM_LEVELS:
        peak_l = cur.i16("peak_l")
        peak_r = cur.i16("peak_r")
        rms_l = cur.i16("rms_l")
        rms_r = cur.i16("rms_r")

    layout_fp = None
    effective: Tuple[MeterPair, ...] = ()
    if mask & STREAM_EFFECTIVE:
        layout_fp, effective = _meter_list(cur, "effective")

    meters_fp = None
    block: Tuple[MeterPair, ...] = ()
    if mask & STREAM_BLOCK_METERS:
        meters_fp, block = _meter_list(cur, "block")

    return MetersFrame(
        streams_mask=mask,
        peak_l=peak_l,
        peak_r=peak_r,
        rms_l=rms_l,
        rms_r=rms_r,
        layout_fp=layout_fp,
        effective=effective,
        meters_fp=meters_fp,
        block=block,
    )


def meter_value(bits: int, value_type: int):
    """Convert the raw 4 bytes of a meter reading using its METER_DESC type (§19).

    ``value_type`` 0 is f32 (NaN means "no data": block off, bypass, no
    measurement — §20), 1 is u32 (a counter, always sent, §20). An unknown type
    returns the raw int: better a number than a guess.
    """
    if value_type == METER_VALUE_F32:
        return struct.unpack("<f", struct.pack("<I", bits & 0xFFFFFFFF))[0]
    if value_type == METER_VALUE_U32:
        return bits & 0xFFFFFFFF
    return bits & 0xFFFFFFFF


def meter_is_no_data(bits: int, value_type: int) -> bool:
    """True when a reading carries "no data" rather than a value (§20).

    Only f32 meters can say that, and they say it with NaN: the block is off, the
    chain is bypassed, or nothing is being measured right now. The document names
    NaN specifically, so an infinity is not "no data" — it is a broken reading,
    and the caller can see it as a non-finite value of its own. A u32 counter
    always carries a number, so it is never "no data".
    """
    if value_type != METER_VALUE_F32:
        return False
    return math.isnan(meter_value(bits, value_type))


def meters_pair_limit(streams_mask: int) -> int:
    """How many pairs fit one ``METERS`` frame for this mask shape (§20, main).

    These are the documented upper bounds: one list 85, levels plus one list 84,
    two lists 84 **together**, levels plus two lists 83. They follow from the
    520-byte payload limit (a pair is 6 bytes, the mask 2, the levels 8, a list
    header 5), so this is a capacity figure for the sender, not a rule the
    receiver enforces: the decoder accepts any smaller count, including zero.
    With two lists the answer is the total across both lists, not per list.
    """
    lists = (1 if streams_mask & STREAM_EFFECTIVE else 0) + (
        1 if streams_mask & STREAM_BLOCK_METERS else 0
    )
    if lists == 0:
        return 0
    if lists == 2:
        return (
            METERS_MAX_PAIRS_LEVELS_TWO_LISTS
            if streams_mask & STREAM_LEVELS
            else METERS_MAX_PAIRS_TWO_LISTS
        )
    return (
        METERS_MAX_PAIRS_LEVELS_ONE_LIST
        if streams_mask & STREAM_LEVELS
        else METERS_MAX_PAIRS_ONE_LIST
    )


def _u32_delta(new: int, old: int) -> int:
    return (new - old) & 0xFFFFFFFF


def counter_delta(new: int, old: int, new_boot_id: int, old_boot_id: int) -> int:
    """Difference between two readings of a 32-bit counter (§20).

    The module counts from load and wraps at the maximum, so the host computes
    differences modulo 2^32: "хост считает разности по модулю 2³²". A new
    ``boot_id`` means the counter started over, so the reading itself is the
    delta — there is no previous value in this boot to subtract.
    """
    if new_boot_id != old_boot_id:
        return new & 0xFFFFFFFF
    return _u32_delta(new, old)


# ---- §15 ACK ---------------------------------------------------------------


@dataclass(frozen=True)
class AckFrame:
    seq: int
    result: AckResult
    result_code: int
    actual_rate_hz: Optional[int] = None

    @property
    def ok(self) -> bool:
        return self.result is AckResult.OK


def decode_ack(payload: bytes) -> AckFrame:
    n = len(payload)
    if n < 2:
        raise ProtoDecodeError(f"ACK: need seq and result, got {n} bytes")
    cur = _Cur(payload, 0, n, "ACK")
    seq = cur.u8("seq")
    code = cur.u8("result")
    # §15: an unknown result code is read as FAILED; the raw code is kept so a
    # caller can still log what the module actually sent.
    result = AckResult(code) if code in AckResult._value2member_map_ else AckResult.FAILED

    actual_rate_hz: Optional[int] = None
    for tag, value in _tlv_run(cur, "ACK", ACK_TLV_TAGS):
        if tag == TLV_ACTUAL_RATE_HZ:
            if len(value) != 1:
                raise ProtoDecodeError(
                    f"ACK.ACTUAL_RATE_HZ: {len(value)} bytes, expected 1"
                )
            actual_rate_hz = value[0]
    return AckFrame(seq=seq, result=result, result_code=code, actual_rate_hz=actual_rate_hz)


# ---- §23 LOG ---------------------------------------------------------------

LOG_LEVEL_ERROR = 1
LOG_LEVEL_WARN = 2
LOG_LEVEL_NAMES = {LOG_LEVEL_ERROR: "ERROR", LOG_LEVEL_WARN: "WARN"}


@dataclass(frozen=True)
class LogFrame:
    level: int
    text: str

    @property
    def level_name(self) -> str:
        return LOG_LEVEL_NAMES[self.level]


def decode_log(payload: bytes) -> LogFrame:
    n = len(payload)
    if n < 1:
        raise ProtoDecodeError("LOG: empty payload, needs a level byte")
    cur = _Cur(payload, 0, n, "LOG")
    level = cur.u8("level")
    # §23 defines exactly two levels. Anything else is not something this host
    # can display honestly, so it is rejected rather than guessed — see report.
    if level not in LOG_LEVEL_NAMES:
        raise ProtoDecodeError(f"LOG: level {level} is not 1 (ERROR) or 2 (WARN)")

    text: Optional[str] = None
    for tag, value in _tlv_run(cur, "LOG", LOG_TLV_TAGS):
        if tag == TLV_TEXT:  # 0x20 only; 0x31 is not a v1.0 text tag (§23, §24)
            text = _utf8(value, "LOG.TEXT")
        # Anything else, including 0x31, is skipped as an unknown tag (§31).
    if text is None:
        raise ProtoDecodeError("LOG: mandatory TLV 0x20 TEXT missing")
    return LogFrame(level=level, text=text)


# ---- §23 EVENT -------------------------------------------------------------


@dataclass(frozen=True)
class EventFrame:
    code: int
    raw_tlvs: Tuple[Tuple[int, bytes], ...] = ()
    rate_hz: Optional[int] = None
    slot_bits: Optional[int] = None
    state_revision: Optional[int] = None
    resync_reason: Optional[int] = None
    preset_id: Optional[bytes] = None
    skipped: Optional[int] = None

    @property
    def name(self) -> str:
        return EVENT_NAMES.get(self.code, f"0x{self.code:02X}")

    @property
    def is_known(self) -> bool:
        return self.code in EVENT_NAMES

    @property
    def resync_reason_name(self) -> Optional[str]:
        if self.resync_reason is None:
            return None
        return RESYNC_REASON_NAMES.get(self.resync_reason, str(self.resync_reason))


def decode_event(payload: bytes) -> EventFrame:
    n = len(payload)
    if n < 1:
        raise ProtoDecodeError("EVENT: empty payload, needs a code byte")
    cur = _Cur(payload, 0, n, "EVENT")
    code = cur.u8("code")
    # §23: "Известный TLV неверной длины или повторный ... делают сообщение
    # повреждённым." Which tags are known depends on the code, so the set comes
    # from EVENT_TLV_TAGS; an unknown code has no table and its TLVs are opaque.
    tlvs = _tlv_run(cur, "EVENT", EVENT_TLV_TAGS.get(code))

    rate_hz: Optional[int] = None
    slot_bits: Optional[int] = None
    state_revision: Optional[int] = None
    reason: Optional[int] = None
    preset_id: Optional[bytes] = None
    skipped: Optional[int] = None

    if code == EVT_FORMAT_CHANGED:
        for tag, value in tlvs:
            if tag == TLV_RATE_HZ:
                if len(value) != 4:
                    raise ProtoDecodeError(f"EVENT.FORMAT_CHANGED.RATE_HZ: {len(value)} of 4")
                rate_hz = int.from_bytes(value, "little")
            elif tag == TLV_SLOT_BITS:
                if len(value) != 1:
                    raise ProtoDecodeError(f"EVENT.FORMAT_CHANGED.SLOT_BITS: {len(value)} of 1")
                slot_bits = value[0]
    elif code == EVT_STATE_RESYNC:
        for tag, value in tlvs:
            if tag == TLV_NAME:  # 0x34 = state_revision inside STATE_RESYNC (§3.3)
                if len(value) != 4:
                    raise ProtoDecodeError(f"EVENT.STATE_RESYNC.REVISION: {len(value)} of 4")
                state_revision = int.from_bytes(value, "little")
            elif tag == TLV_CORE_VERSION:  # 0x35 = cause inside STATE_RESYNC (§3.3)
                if len(value) != 1:
                    raise ProtoDecodeError(f"EVENT.STATE_RESYNC.REASON: {len(value)} of 1")
                if value[0] not in RESYNC_REASON_NAMES:
                    raise ProtoDecodeError(f"EVENT.STATE_RESYNC: reason {value[0]} not 1..3")
                reason = value[0]
    elif code == EVT_PRESET_APPLIED:
        # §26: preset_id is the 16-byte identifier, skipped is a u16.
        for tag, value in tlvs:
            if tag == TLV_PRESET_ID:
                if len(value) != 16:
                    raise ProtoDecodeError(f"EVENT.PRESET_APPLIED.ID: {len(value)} of 16")
                preset_id = bytes(value)
            elif tag == TLV_PRESET_SKIPPED:
                if len(value) != 2:
                    raise ProtoDecodeError(f"EVENT.PRESET_APPLIED.SKIPPED: {len(value)} of 2")
                skipped = int.from_bytes(value, "little")

    # An unknown code is not malformed: new events may appear in a later minor
    # version (§31) and §23 makes the TLV set per-code. It is kept with its raw
    # TLVs so the caller can log it.
    return EventFrame(
        code=code,
        raw_tlvs=tuple(tlvs),
        rate_hz=rate_hz,
        slot_bits=slot_bits,
        state_revision=state_revision,
        resync_reason=reason,
        preset_id=preset_id,
        skipped=skipped,
    )


# ---- Fingerprints (§13, §19) ----------------------------------------------


def fnv1a32(data: bytes) -> int:
    """FNV-1a 32 bit: offset basis 0x811C9DC5, prime 0x01000193."""
    h = 0x811C9DC5
    for byte in data:
        h = ((h ^ byte) * 0x01000193) & 0xFFFFFFFF
    return h


def is_service_param(param_id: str) -> bool:
    """§13: a service param has the part after the first dot starting with ``_``.

    Such params are absent from DESC, STATE, ``param_count`` and both
    fingerprints.
    """
    _, dot, rest = param_id.partition(".")
    return bool(dot) and rest.startswith("_")


def layout_fingerprint(chain: Sequence[Tuple[str, Sequence[str]]]) -> int:
    """``layout_fp`` of §13 over ``[(slot_name, [full_param_id, ...]), ...]``.

    For each slot in chain order (``out`` last) the slot name and ``0x00``,
    then each of its params' **full** ids and ``0x00``. Service params are
    skipped. Reference: ``mono(mode), tone(ls_gain, hs_gain), out(norm_on)`` is
    0x0095B3D4 over 62 bytes; an empty chain is 0x811C9DC5.
    """
    stream = bytearray()
    for slot_name, param_ids in chain:
        stream += slot_name.encode("utf-8") + b"\x00"
        for param_id in param_ids:
            if is_service_param(param_id):
                continue
            stream += param_id.encode("utf-8") + b"\x00"
    return fnv1a32(bytes(stream))


def meters_fingerprint(meter_ids: Sequence[str]) -> int:
    """``meters_fp`` of §19: every meter id in index order, each with ``0x00``."""
    stream = bytearray()
    for meter_id in meter_ids:
        stream += meter_id.encode("utf-8") + b"\x00"
    return fnv1a32(bytes(stream))


# ---- GET requests (§1, §6-§9, §19) ----------------------------------------


def _u16(value: int, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{what} must be an int, got {type(value).__name__}")
    if not 0 <= value <= 0xFFFF:
        raise ValueError(f"{what} out of u16 range: {value}")
    return value


def _paged(first_index: int, max_count: int) -> bytes:
    """§7/§8/§9/§19: ``u16 first_index | u16 max_count`` (0 = as many as fit)."""
    return struct.pack("<HH", _u16(first_index, "first_index"), _u16(max_count, "max_count"))


def encode_ping() -> bytes:
    """§1.2: PING has an empty payload."""
    return b""


def encode_get_protocol_info() -> bytes:
    """§1.3: the request is empty."""
    return b""


def encode_get_device_info() -> bytes:
    """§1.4: the request is empty."""
    return b""


def encode_get_caps() -> bytes:
    """§6: ``DSP_GET_CAPS`` 0x40 is empty."""
    return b""


def encode_get_block_desc(first_index: int = 0, max_count: int = 0) -> bytes:
    """§7: ``GET_BLOCK_DESC`` 0x4F."""
    return _paged(first_index, max_count)


def encode_get_meter_desc(first_index: int = 0, max_count: int = 0) -> bytes:
    """§19: ``GET_METER_DESC`` 0x5C."""
    return _paged(first_index, max_count)


def encode_get_desc(first_index: int = 0, max_count: int = 0) -> bytes:
    """§8: ``DSP_GET_DESC`` 0x41."""
    return _paged(first_index, max_count)


def encode_get_state(first_index: int = 0, max_count: int = 0) -> bytes:
    """§9: ``DSP_GET_STATE`` 0x42, same shape as GET_DESC (note: 14-byte header)."""
    return _paged(first_index, max_count)


def encode_state(
    *,
    first_index: int,
    params_left: int,
    layout_fp: int,
    state_revision: int,
    values: Sequence[float],
) -> bytes:
    """Build a ``DSP_STATE`` payload: 14-byte header then ``count`` f32 values (§9)."""
    n = len(values)
    if n > STATE_MAX_VALUES:
        raise ValueError(f"STATE: {n} values, limit is {STATE_MAX_VALUES} per frame")
    out = bytearray()
    out += struct.pack("<HHH", int(first_index) & 0xFFFF, n & 0xFFFF, int(params_left) & 0xFFFF)
    out += struct.pack("<II", int(layout_fp) & 0xFFFFFFFF, int(state_revision) & 0xFFFFFFFF)
    for v in values:
        out += struct.pack("<f", float(v))
    if len(out) > MAX_PAYLOAD:
        raise ValueError(f"STATE payload is {len(out)} bytes, limit is {MAX_PAYLOAD}")
    return bytes(out)


# ---- Write commands and the remaining GET requests (§10, §11, §16-§18, §21, §22)
#
# §31: "Запросы хоста модуль проверяет строго: лишнее — BAD_ARG." This module is
# the host side, so the same strictness starts here: every argument is checked and
# a bad one raises ``ValueError`` instead of producing a frame the module would
# only reject. The one optional tail is EXPECTED_REVISION (§10), at most once.


def _u8(value: int, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{what} must be an int, got {type(value).__name__}")
    if not 0 <= value <= 0xFF:
        raise ValueError(f"{what} out of u8 range: {value}")
    return value


def _i8(value: int, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{what} must be an int, got {type(value).__name__}")
    if not -0x80 <= value <= 0x7F:
        raise ValueError(f"{what} out of i8 range: {value}")
    return value


def _u32(value: int, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{what} must be an int, got {type(value).__name__}")
    if not 0 <= value <= 0xFFFFFFFF:
        raise ValueError(f"{what} out of u32 range: {value}")
    return value


def _i16(value: int, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{what} must be an int, got {type(value).__name__}")
    if not -0x8000 <= value <= 0x7FFF:
        raise ValueError(f"{what} out of i16 range: {value}")
    return value


def _f32(value: float, what: str) -> bytes:
    """A value the wire can carry: a finite float that fits f32 (§10: NaN/Inf is BAD_ARG)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{what} must be a number, got {type(value).__name__}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{what} must be finite, got {result!r}")
    try:
        packed = struct.pack("<f", result)
    except (OverflowError, ValueError):
        raise ValueError(f"{what} does not fit f32: {result!r}") from None
    if not math.isfinite(struct.unpack("<f", packed)[0]):
        raise ValueError(f"{what} does not fit f32: {result!r}")
    return packed


def _session_text(value: str, what: str, limit: int) -> bytes:
    """§2.2: a name/version of ``1..limit`` bytes of UTF-8, empty is BAD_ARG."""
    if not isinstance(value, str):
        raise ValueError(f"{what} must be a str, got {type(value).__name__}")
    raw = value.encode("utf-8")
    if not raw:
        raise ValueError(f"{what} must not be empty")
    if len(raw) > limit:
        raise ValueError(f"{what} is {len(raw)} bytes, limit is {limit}")
    return raw


def _revision_tail(expected_revision: Optional[int]) -> bytes:
    """§10: the only optional TLV of a write command, at most once."""
    if expected_revision is None:
        return b""
    return bytes([TLV_EXPECTED_REVISION, 4]) + struct.pack(
        "<I", _u32(expected_revision, "expected_revision")
    )


def encode_set_param_index(
    index: int, layout_fp: int, value: float, expected_revision: Optional[int] = None
) -> bytes:
    """§10, form "by index": ``u8 0 | u16 index | u32 layout_fp | f32 value | TLV``.

    The form is chosen by the first byte, not by the length, so a caller must say
    which one it wants: this function always builds the index form.
    """
    out = bytearray([0])
    out += struct.pack("<H", _u16(index, "index"))
    out += struct.pack("<I", _u32(layout_fp, "layout_fp"))
    out += _f32(value, "value")
    out += _revision_tail(expected_revision)
    return bytes(out)


def encode_set_param_id(
    param_id: str, value: float, expected_revision: Optional[int] = None
) -> bytes:
    """§10, form "by id": ``u8 1 | u8 id_len | id | f32 value | TLV``.

    The id is the **full** id ``<slot>.<id>`` (§5), 1..63 bytes of UTF-8.
    """
    if not isinstance(param_id, str):
        raise ValueError(f"param_id must be a str, got {type(param_id).__name__}")
    raw = param_id.encode("utf-8")
    if not raw:
        raise ValueError("param_id must not be empty")
    if len(raw) > PARAM_ID_MAX:
        raise ValueError(f"param_id is {len(raw)} bytes, limit is {PARAM_ID_MAX}")
    out = bytearray([1, len(raw)])
    out += raw
    out += _f32(value, "value")
    out += _revision_tail(expected_revision)
    return bytes(out)


def encode_set_block(
    slot: int, enabled: int, layout_fp: int, expected_revision: Optional[int] = None
) -> bytes:
    """§11: ``u16 slot | u8 enabled (0/1) | u32 layout_fp | TLV``."""
    if enabled not in (0, 1) or isinstance(enabled, bool):
        raise ValueError(f"enabled must be 0 or 1, got {enabled!r}")
    out = bytearray()
    out += struct.pack("<H", _u16(slot, "slot"))
    out.append(int(enabled))
    out += struct.pack("<I", _u32(layout_fp, "layout_fp"))
    out += _revision_tail(expected_revision)
    return bytes(out)


def encode_bypass_read() -> bytes:
    """§16: an empty payload reads the current bypass state."""
    return b""


def encode_bypass(on: int, expected_revision: Optional[int] = None) -> bytes:
    """§16 write form: ``u8 on (0/1) | TLV``."""
    if on not in (0, 1) or isinstance(on, bool):
        raise ValueError(f"on must be 0 or 1, got {on!r}")
    return bytes([int(on)]) + _revision_tail(expected_revision)


def encode_volume_read() -> bytes:
    """§17: an empty payload reads volume, mute and balance."""
    return b""


def encode_volume(
    volume_cdb: int,
    mute: int,
    balance_db: int,
    expected_revision: Optional[int] = None,
) -> bytes:
    """§17 write form: ``i16 volume_cdb | u8 mute (0/1) | i8 balance_db | TLV``.

    The module clamps the range itself (§17), so an out-of-range level is a
    caller mistake here, not something to silently clamp: it raises.
    """
    if mute not in (0, 1) or isinstance(mute, bool):
        raise ValueError(f"mute must be 0 or 1, got {mute!r}")
    out = bytearray()
    out += struct.pack("<h", _i16(volume_cdb, "volume_cdb"))
    out.append(int(mute))
    out += struct.pack("<b", _i8(balance_db, "balance_db"))
    out += _revision_tail(expected_revision)
    return bytes(out)


def encode_subscribe(
    streams_mask: int,
    rate_hz: int,
    meters_fp: Optional[int] = None,
    mask: Optional[bytes] = None,
) -> bytes:
    """§18: ``u16 streams_mask | u8 rate_hz`` and, with bit 6, ``meters_fp | mask_len | mask``.

    The shape follows the mask, and the document forbids both mismatches: a tail
    without BLOCK_METERS ("неверный хвост — BAD_ARG") and BLOCK_METERS without a
    tail ("subscribe_no_tail" in the vectors). ``rate_hz`` 0 unsubscribes, 1..30 is
    the documented range and a larger value is clipped by the module — this
    function rejects it instead, because the host should not send what it knows
    will be changed.
    """
    mask_u16 = _u16(streams_mask, "streams_mask")
    rate = _u8(rate_hz, "rate_hz")
    if rate > SUBSCRIBE_RATE_MAX_HZ:
        raise ValueError(f"rate_hz is {rate}, above {SUBSCRIBE_RATE_MAX_HZ}")

    wants_block_meters = bool(mask_u16 & STREAM_BLOCK_METERS)
    has_tail = meters_fp is not None or mask is not None
    if wants_block_meters and not has_tail:
        raise ValueError("streams_mask has BLOCK_METERS but no meters_fp/mask tail")
    if has_tail and not wants_block_meters:
        raise ValueError("meters_fp/mask tail given without BLOCK_METERS in streams_mask")

    out = bytearray()
    out += struct.pack("<H", mask_u16)
    out.append(rate)
    if not wants_block_meters:
        return bytes(out)

    if meters_fp is None:
        raise ValueError("meters_fp is required with BLOCK_METERS")
    raw_mask = b"" if mask is None else bytes(mask)
    if not 1 <= len(raw_mask) <= SUBSCRIBE_MASK_MAX_LEN:
        raise ValueError(
            f"mask is {len(raw_mask)} bytes, must be 1..{SUBSCRIBE_MASK_MAX_LEN}"
        )
    out += struct.pack("<I", _u32(meters_fp, "meters_fp"))
    out.append(len(raw_mask))
    out += raw_mask
    return bytes(out)


def encode_get_load() -> bytes:
    """§21: ``GET_LOAD`` 0x50 is empty."""
    return b""


def encode_eq_curve(
    slot: int,
    f_min_hz: int,
    f_max_hz: int,
    points: Tuple[int, ...],
) -> bytes:
    """§22 reply form: header plus ``n × i16`` hundredths of a dB."""
    n = len(points)
    if not 1 <= n <= EQ_POINTS_MAX:
        raise ValueError(f"point count must be 1..{EQ_POINTS_MAX}, got {n}")
    out = bytearray()
    out += struct.pack("<HHHB", _u16(slot, "slot"), _u16(f_min_hz, "f_min_hz"),
                       _u16(f_max_hz, "f_max_hz"), n)
    for i, p in enumerate(points):
        out += struct.pack("<h", _i16(int(p), f"points[{i}]"))
    return bytes(out)


def encode_get_eq_curve(slot: int, n_points: int) -> bytes:
    """§22: ``u16 slot | u8 n_points (1..128)``."""
    if not isinstance(n_points, int) or isinstance(n_points, bool):
        raise ValueError(f"n_points must be an int, got {type(n_points).__name__}")
    if not 1 <= n_points <= EQ_POINTS_MAX:
        raise ValueError(f"n_points must be 1..{EQ_POINTS_MAX}, got {n_points}")
    return struct.pack("<HB", _u16(slot, "slot"), n_points)


def encode_session_open(
    client_id: bytes,
    requested_role: int,
    name: str,
    version: str,
    client_capabilities: int = 0,
) -> bytes:
    """§2.2: ``client_id[16] | u8 requested_role | u8 name_len | name | u8 ver_len | version | u32 caps``.

    Every limit is checked here rather than at the module: a role outside 1..3, a
    name of 0 or more than 31 bytes, or a version of 0 or more than 23 bytes is a
    BAD_ARG on the module side (§2.2), so the host must not build such a frame.
    ``client_capabilities`` is reserved and 0 in this version; the module does not
    check it, but a non-zero value would be a host claiming a feature that does
    not exist yet.
    """
    if not isinstance(client_id, (bytes, bytearray)):
        raise ValueError(f"client_id must be bytes, got {type(client_id).__name__}")
    if len(client_id) != SESSION_CLIENT_ID:
        raise ValueError(
            f"client_id is {len(client_id)} bytes, must be exactly {SESSION_CLIENT_ID}"
        )
    if isinstance(requested_role, bool) or not isinstance(requested_role, int):
        raise ValueError(f"requested_role must be an int, got {type(requested_role).__name__}")
    if not ROLE_MIN <= requested_role <= ROLE_MAX:
        raise ValueError(f"requested_role must be {ROLE_MIN}..{ROLE_MAX}, got {requested_role}")

    name_raw = _session_text(name, "name", SESSION_NAME_MAX)
    version_raw = _session_text(version, "version", SESSION_VERSION_MAX)

    out = bytearray(client_id)
    out.append(requested_role)
    out.append(len(name_raw))
    out += name_raw
    out.append(len(version_raw))
    out += version_raw
    out += struct.pack("<I", _u32(client_capabilities, "client_capabilities"))
    return bytes(out)


def encode_session_close() -> bytes:
    """§2.2: ``SESSION_CLOSE`` 0x54 has an empty payload; the answer is an ACK."""
    return b""


def encode_volume_owner_read() -> bytes:
    """§27: an empty payload reads the current volume owner."""
    return b""


def encode_volume_owner(owner: int) -> bytes:
    """§27: ``u8 owner`` — 0 shared, 1 module, 2 host; anything else is BAD_ARG."""
    if isinstance(owner, bool) or not isinstance(owner, int):
        raise ValueError(f"owner must be an int, got {type(owner).__name__}")
    if not OWNER_SHARED <= owner <= OWNER_MAX:
        raise ValueError(f"owner must be {OWNER_SHARED}..{OWNER_MAX}, got {owner}")
    return bytes([owner])


# ---- §26 presets -----------------------------------------------------------
#
# Device-side presets (CAPS bit 15). The wire format of this section is fixed by
# the golden vectors of ``vectors/presets.json``, which is why every limit below
# cites the vector that pins it as well as the section that states it.


@dataclass(frozen=True)
class PresetTransfer:
    """``PRESET_BEGIN`` reply 0xD8: ``u32 transfer_id | u16 max_chunk``."""

    transfer_id: int
    max_chunk: int


def decode_preset_transfer(payload: bytes) -> PresetTransfer:
    """§26: ``max_chunk`` is 1..510; 0 or 511 is a damaged reply."""
    cur = _fixed(payload, 6, "PRESET_TRANSFER")
    transfer_id = cur.u32("transfer_id")
    max_chunk = cur.u16("max_chunk")
    if not 1 <= max_chunk <= PRESET_MAX_CHUNK:
        raise ProtoDecodeError(
            f"PRESET_TRANSFER.max_chunk: {max_chunk} outside 1..{PRESET_MAX_CHUNK}"
        )
    return PresetTransfer(transfer_id=transfer_id, max_chunk=max_chunk)


@dataclass(frozen=True)
class PresetEntry:
    """One record of ``PRESET_LIST``: ``preset_id[16] | u8 name_len | name``."""

    preset_id: bytes
    name: str


@dataclass(frozen=True)
class PresetListFrame:
    """``PRESET_LIST`` 0xD3, paged (§26)."""

    first_index: int
    count: int
    left: int
    max_size: int
    max_presets: int
    presets: Tuple[PresetEntry, ...]


PRESET_LIST_HEADER = 12             # §26: first_index, count, left, max_size, max_presets


def decode_preset_list(payload: bytes) -> PresetListFrame:
    """§26: fewer records than ``count``, or an empty/over-long name, is damage."""
    n = len(payload)
    if n < PRESET_LIST_HEADER:
        raise ProtoDecodeError(
            f"PRESET_LIST: need {PRESET_LIST_HEADER} header bytes, got {n}"
        )
    # Not _fixed(): the records live after the header, so the cursor must span
    # the whole payload rather than stop at the documented header size.
    cur = _Cur(payload, 0, n, "PRESET_LIST")
    first_index = cur.u16("first_index")
    count = cur.u16("count")
    left = cur.u16("left")
    max_size = cur.u32("max_size")
    max_presets = cur.u16("max_presets")

    presets: List[PresetEntry] = []
    for i in range(count):
        if cur.left < PRESET_ID_SIZE + 1:
            raise ProtoDecodeError(
                f"PRESET_LIST: record {i} of {count} does not fit, {cur.left} bytes left"
            )
        preset_id = cur.take(PRESET_ID_SIZE, f"preset[{i}].preset_id")
        name_len = cur.u8(f"preset[{i}].name_len")
        name = _utf8(
            _need_len(
                cur.take(name_len, f"preset[{i}].name"),
                1,
                PRESET_NAME_MAX,
                f"PRESET_LIST.preset[{i}].name",
            ),
            f"PRESET_LIST.preset[{i}].name",
        )
        presets.append(PresetEntry(preset_id=preset_id, name=name))

    return PresetListFrame(
        first_index=first_index,
        count=count,
        left=left,
        max_size=max_size,
        max_presets=max_presets,
        presets=tuple(presets),
    )


@dataclass(frozen=True)
class PresetDataFrame:
    """``PRESET_DATA`` 0xD9: ``preset_id[16] | u32 total_size | u32 offset | data``.

    ``data`` is everything up to the end of the message, so this one cannot be
    extended at the tail in a later minor version (§26).
    """

    preset_id: bytes
    total_size: int
    offset: int
    data: bytes

    @property
    def end_offset(self) -> int:
        return self.offset + len(self.data)

    @property
    def is_complete(self) -> bool:
        """True when this piece reaches ``total_size`` and the preset is whole."""
        return self.offset == 0 and self.end_offset == self.total_size


PRESET_DATA_HEADER = 24             # §26: preset_id[16] + total_size + offset


def decode_preset_data(payload: bytes) -> PresetDataFrame:
    """§26: ``offset + len(data)`` past ``total_size`` means a damaged message."""
    cur = _fixed(payload, PRESET_DATA_HEADER, "PRESET_DATA")
    preset_id = cur.take(PRESET_ID_SIZE, "preset_id")
    total_size = cur.u32("total_size")
    offset = cur.u32("offset")
    data = bytes(payload[cur.pos :])

    if offset + len(data) > total_size:
        raise ProtoDecodeError(
            f"PRESET_DATA: offset {offset} + {len(data)} bytes runs past total_size {total_size}"
        )
    return PresetDataFrame(
        preset_id=preset_id, total_size=total_size, offset=offset, data=data
    )


#: Record types of preset content (§26).
PRESET_REC_BLOCK = 1        # slot: u8 name_len | name | u8 enabled
PRESET_REC_PARAM = 2        # parameter: u8 id_len | full id | f32 value
PRESET_REC_CHECK = 3        # Coordinator check: u8 id_len | full id
PRESET_REC_COORD = 4        # Coordinator switch: u8 on


@dataclass(frozen=True)
class PresetContentRecord:
    """One record of preset content (§26). Unknown types are skipped, not kept."""

    type: int
    name: str = ""                  # slot name (type 1) or full id (types 2, 3)
    on: Optional[int] = None        # type 1 ``enabled``, type 4 Coordinator switch
    value: Optional[float] = None   # type 2


@dataclass(frozen=True)
class PresetContentFrame:
    """Decoded preset content: records in file order (§26)."""

    records: Tuple[PresetContentRecord, ...]

    def blocks(self) -> Tuple[PresetContentRecord, ...]:
        return tuple(r for r in self.records if r.type == PRESET_REC_BLOCK)

    def params(self) -> Tuple[PresetContentRecord, ...]:
        return tuple(r for r in self.records if r.type == PRESET_REC_PARAM)

    def checks(self) -> Tuple[PresetContentRecord, ...]:
        return tuple(r for r in self.records if r.type == PRESET_REC_CHECK)

    def coord_switch(self) -> Optional[int]:
        """§26: no type-4 record at all means "Coordinator off" on apply."""
        for rec in reversed(self.records):
            if rec.type == PRESET_REC_COORD:
                return rec.on
        return None


def decode_preset_content(payload: bytes) -> PresetContentFrame:
    """§26: ``records`` are ``u8 type | u16 len | data`` back to back.

    Unknown types are skipped (§26 "неизвестные пропускаются"), but a *known*
    type with a wrong length, a slot name outside 1..31, an id outside 1..63, an
    ``enabled``/``on`` other than 0/1, or a NaN/Inf value makes the content
    damaged: the module would refuse to store it.
    """
    n = len(payload)
    cur = _Cur(payload, 0, n, "PRESET_CONTENT")
    records: List[PresetContentRecord] = []

    while cur.pos < cur.end:
        if cur.left < 3:
            raise ProtoDecodeError(
                f"PRESET_CONTENT: record header truncated at {cur.pos}, {cur.left} left"
            )
        rec_type = cur.u8("record.type")
        rec_len = cur.u16("record.len")
        if cur.left < rec_len:
            raise ProtoDecodeError(
                f"PRESET_CONTENT: record {rec_type} of {rec_len} bytes runs past the "
                f"end ({cur.left} left)"
            )
        body = cur.take(rec_len, f"record[{rec_type}].data")
        where = f"PRESET_CONTENT.record[{rec_type}]"

        if rec_type == PRESET_REC_BLOCK:
            bcur = _Cur(body, 0, len(body), where)
            name_len = bcur.u8("name_len")
            name = _utf8(
                _need_len(
                    bcur.take(name_len, "name"),
                    1,
                    PRESET_CONTENT_SLOT_NAME_MAX,
                    f"{where}.name",
                ),
                f"{where}.name",
            )
            enabled = _preset_bool(bcur.u8("enabled"), f"{where}.enabled")
            if bcur.left:
                raise ProtoDecodeError(f"{where}: {bcur.left} trailing bytes")
            records.append(PresetContentRecord(type=rec_type, name=name, on=enabled))
        elif rec_type in (PRESET_REC_PARAM, PRESET_REC_CHECK):
            bcur = _Cur(body, 0, len(body), where)
            id_len = bcur.u8("id_len")
            param_id = _utf8(
                _need_len(
                    bcur.take(id_len, "id"), 1, PRESET_CONTENT_ID_MAX, f"{where}.id"
                ),
                f"{where}.id",
            )
            if rec_type == PRESET_REC_PARAM:
                value = bcur.f32("value")
                if not math.isfinite(value):
                    raise ProtoDecodeError(f"{where}.value: {value!r} is not finite")
                if bcur.left:
                    raise ProtoDecodeError(f"{where}: {bcur.left} trailing bytes")
                records.append(
                    PresetContentRecord(type=rec_type, name=param_id, value=value)
                )
            else:
                if bcur.left:
                    raise ProtoDecodeError(f"{where}: {bcur.left} trailing bytes")
                records.append(PresetContentRecord(type=rec_type, name=param_id))
        elif rec_type == PRESET_REC_COORD:
            bcur = _Cur(body, 0, len(body), where)
            on = _preset_bool(bcur.u8("on"), f"{where}.on")
            if bcur.left:
                raise ProtoDecodeError(f"{where}: {bcur.left} trailing bytes")
            records.append(PresetContentRecord(type=rec_type, on=on))
        # Any other type: skipped (§26).

    return PresetContentFrame(records=tuple(records))


def _preset_bool(value: int, where: str) -> int:
    """§26: ``enabled`` and ``on`` are 0 or 1; anything else is damage."""
    if value not in (0, 1):
        raise ProtoDecodeError(f"{where}: {value} is not 0 or 1")
    return value


def encode_preset_begin(
    preset_id: bytes,
    total_size: int,
    crc32: int,
    name: str,
    format_version: int = PRESET_FORMAT_VERSION,
) -> bytes:
    """§26: ``preset_id[16] | u16 format_version | u32 total_size | u32 crc32 | u8 name_len | name``."""
    if format_version != PRESET_FORMAT_VERSION:
        raise ValueError(
            f"format_version must be {PRESET_FORMAT_VERSION}, got {format_version}"
        )
    out = bytearray(_preset_id(preset_id))
    out += struct.pack("<H", PRESET_FORMAT_VERSION)
    out += struct.pack("<I", _u32(total_size, "total_size"))
    out += struct.pack("<I", _u32(crc32, "crc32"))
    raw_name = _session_text(name, "name", PRESET_NAME_MAX)
    out.append(len(raw_name))
    out += raw_name
    return bytes(out)


def encode_preset_chunk(transfer_id: int, offset: int, data: bytes) -> bytes:
    """§26: ``u32 transfer_id | u32 offset | u16 len | data``, ``len`` 1..510."""
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError(f"data must be bytes, got {type(data).__name__}")
    if not 1 <= len(data) <= PRESET_MAX_CHUNK:
        raise ValueError(
            f"chunk data is {len(data)} bytes, must be 1..{PRESET_MAX_CHUNK}"
        )
    out = bytearray()
    out += struct.pack("<I", _u32(transfer_id, "transfer_id"))
    out += struct.pack("<I", _u32(offset, "offset"))
    out += struct.pack("<H", len(data))
    out += bytes(data)
    return bytes(out)


def encode_preset_commit(transfer_id: int, crc32: int) -> bytes:
    """§26: ``u32 transfer_id | u32 crc32``."""
    return struct.pack(
        "<II", _u32(transfer_id, "transfer_id"), _u32(crc32, "crc32")
    )


def encode_get_preset_list(first_index: int = 0, max_count: int = 0) -> bytes:
    """§26: ``u16 first_index | u16 max_count`` (0 = as many as fit)."""
    return _paged(first_index, max_count)


def encode_get_preset(preset_id: bytes, offset: int = 0) -> bytes:
    """§26: ``preset_id[16] | u32 offset``."""
    return _preset_id(preset_id) + struct.pack("<I", _u32(offset, "offset"))


def encode_preset_apply(
    preset_id: bytes, expected_revision: Optional[int] = None
) -> bytes:
    """§26: ``preset_id[16] | TLV`` with the optional EXPECTED_REVISION guard."""
    return _preset_id(preset_id) + _revision_tail(expected_revision)


def encode_preset_delete(preset_id: bytes) -> bytes:
    """§26: ``preset_id[16]`` and nothing else."""
    return _preset_id(preset_id)


def _preset_id(preset_id: bytes) -> bytes:
    """§26: the identifier is exactly 16 bytes."""
    if not isinstance(preset_id, (bytes, bytearray)):
        raise ValueError(f"preset_id must be bytes, got {type(preset_id).__name__}")
    if len(preset_id) != PRESET_ID_SIZE:
        raise ValueError(
            f"preset_id is {len(preset_id)} bytes, must be exactly {PRESET_ID_SIZE}"
        )
    return bytes(preset_id)


def encode_preset_content(content: PresetContentFrame) -> bytes:
    """Serialize preset content back to the ``u8 type | u16 len | data`` stream.

    Building content from decoded records is the only path here, so the encoder
    cannot produce a NaN value or an out-of-range name: the decoder that fed it
    already rejected those.
    """
    out = bytearray()
    for rec in content.records:
        if rec.type == PRESET_REC_BLOCK:
            raw_name = _session_text(rec.name, "slot name", PRESET_CONTENT_SLOT_NAME_MAX)
            body = bytes([len(raw_name)]) + raw_name + bytes([_preset_bool_value(rec.on)])
        elif rec.type == PRESET_REC_PARAM:
            raw_id = _session_text(rec.name, "id", PRESET_CONTENT_ID_MAX)
            body = (
                bytes([len(raw_id)]) + raw_id
                + struct.pack("<f", _f32_value(rec.value))
            )
        elif rec.type == PRESET_REC_CHECK:
            raw_id = _session_text(rec.name, "id", PRESET_CONTENT_ID_MAX)
            body = bytes([len(raw_id)]) + raw_id
        elif rec.type == PRESET_REC_COORD:
            body = bytes([_preset_bool_value(rec.on)])
        else:
            raise ValueError(f"unknown preset record type {rec.type}")
        out += bytes([rec.type])
        out += struct.pack("<H", len(body))
        out += body
    return bytes(out)


def _preset_bool_value(value: Optional[int]) -> int:
    if value not in (0, 1):
        raise ValueError(f"preset flag must be 0 or 1, got {value!r}")
    return int(value)


def _f32_value(value: Optional[float]):
    if value is None:
        raise ValueError("preset parameter record needs a value")
    return float(value)


def preset_crc32(data: bytes) -> int:
    """§26: plain zlib CRC32; "123456789" gives ``0xCBF43926``."""
    return zlib.crc32(bytes(data)) & 0xFFFFFFFF


# ---- Module-side encoders (§19, §20) ---------------------------------------
#
# The pult is the host, so it does not build these on the wire. They exist for the
# demo module and for tests, which have to produce exactly what a module would —
# and they are the mirror of the decoders above, so a mistake in either side shows
# up as a round-trip mismatch rather than as a silently wrong reading.


def encode_meter_record(rec: MeterRecord) -> bytes:
    """One ``METER_DESC`` record (§19)."""
    raw_id = rec.meter_id.encode("utf-8")
    if not 1 <= len(raw_id) <= METER_ID_MAX:
        raise ValueError(f"meter id is {len(raw_id)} bytes, must be 1..{METER_ID_MAX}")
    raw_unit = rec.unit.encode("utf-8")
    if len(raw_unit) > METER_UNIT_MAX:
        raise ValueError(f"unit is {len(raw_unit)} bytes, limit is {METER_UNIT_MAX}")
    if rec.value_type not in (METER_VALUE_F32, METER_VALUE_U32):
        raise ValueError(f"value_type must be 0 or 1, got {rec.value_type}")
    extra = b"".join(encode_tlv(tag, value) for tag, value in rec.extra_tlvs)

    out = bytearray()
    out += struct.pack("<HHBB", rec.index, rec.slot, rec.kind, rec.value_type)
    out += struct.pack("<ff", float(rec.min), float(rec.max))
    out.append(len(raw_id))
    out += raw_id
    out.append(len(raw_unit))
    out += raw_unit
    out.append(len(extra))
    out += extra
    return bytes(out)


def encode_meter_desc(
    first_index: int,
    meters_left: int,
    meters_fp: int,
    records: Sequence[MeterRecord],
) -> bytes:
    """``METER_DESC`` 0xD7: ``u16 first_index | u16 count | u16 meters_left | u32 fp | records``."""
    out = bytearray()
    out += struct.pack("<HHH", _u16(first_index, "first_index"), len(records),
                       _u16(meters_left, "meters_left"))
    out += struct.pack("<I", _u32(meters_fp, "meters_fp"))
    for rec in records:
        out += encode_meter_record(rec)
    return bytes(out)


def encode_meters(
    streams_mask: int,
    *,
    peak_l: Optional[int] = None,
    peak_r: Optional[int] = None,
    rms_l: Optional[int] = None,
    rms_r: Optional[int] = None,
    layout_fp: Optional[int] = None,
    effective: Sequence[MeterPair] = (),
    meters_fp: Optional[int] = None,
    block: Sequence[MeterPair] = (),
) -> bytes:
    """``METERS`` 0xC6 in the mask order of §20 (ascending bit).

    Only the streams named in the mask are written; a stream whose data is not
    supplied and whose bit is set raises, because emitting a half-filled frame
    would look to the host like a module defect.
    """
    mask = _u16(streams_mask, "streams_mask")
    out = bytearray(struct.pack("<H", mask))

    if mask & STREAM_LEVELS:
        if None in (peak_l, peak_r, rms_l, rms_r):
            raise ValueError("LEVELS bit is set but a level reading is missing")
        out += struct.pack("<hhhh", peak_l, peak_r, rms_l, rms_r)
    if mask & STREAM_EFFECTIVE:
        if layout_fp is None:
            raise ValueError("EFFECTIVE bit is set but layout_fp is missing")
        out += _encode_meter_list(_u32(layout_fp, "layout_fp"), effective)
    if mask & STREAM_BLOCK_METERS:
        if meters_fp is None:
            raise ValueError("BLOCK_METERS bit is set but meters_fp is missing")
        out += _encode_meter_list(_u32(meters_fp, "meters_fp"), block)
    return bytes(out)


def _encode_meter_list(fp: int, pairs: Sequence[MeterPair]) -> bytes:
    """``u32 fp | u8 count | count × (u16 index | 4 bytes)`` (§20)."""
    if len(pairs) > 0xFF:
        raise ValueError(f"{len(pairs)} pairs do not fit an u8 count")
    out = bytearray(struct.pack("<I", fp))
    out.append(len(pairs))
    for pair in pairs:
        out += struct.pack("<HI", _u16(pair.index, "index"), _u32(pair.bits, "bits"))
    return bytes(out)


# ---- Convenience -----------------------------------------------------------


def tlv_map(tlvs: Sequence[Tuple[int, bytes]]) -> Dict[int, bytes]:
    """Tag -> value for a TLV run; the last occurrence wins (as in :mod:`codec`)."""
    return {tag: value for tag, value in tlvs}
