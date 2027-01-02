// Protocol numbers. Same names as in proto_v1.py; tests/js_parity.py compares every one.
// Section numbers refer to docs/PROTOCOL.md of Witaliy76/DFE_proto.

// Message types (§32 registry)
export const MSG_PING = 0x0D;
export const MSG_GET_CAPS = 0x40; // DSP_GET_CAPS
export const MSG_GET_DESC = 0x41; // DSP_GET_DESC
export const MSG_GET_STATE = 0x42; // DSP_GET_STATE
export const MSG_SET_PARAM = 0x43; // DSP_SET_PARAM (§10)
export const MSG_SET_BLOCK = 0x44; // SET_BLOCK (§11)
export const MSG_PRESET_BEGIN = 0x45; // start a preset transfer (§26)
export const MSG_PRESET_CHUNK = 0x46; // one piece of a preset (§26)
export const MSG_PRESET_COMMIT = 0x47; // commit a preset transfer (§26)
export const MSG_VOLUME = 0x48; // DSP_SET_VOLUME / read (§17)
export const MSG_SUBSCRIBE = 0x49; // DSP_SUBSCRIBE (§18)
export const MSG_BYPASS = 0x4C; // BYPASS (§16)
export const MSG_VOLUME_OWNER = 0x4D; // volume owner, read/write (§27)
export const MSG_GET_EQ_CURVE = 0x4E; // (§22)
export const MSG_GET_BLOCK_DESC = 0x4F;
export const MSG_GET_LOAD = 0x50; // (§21)
export const MSG_GET_DEVICE_INFO = 0x51;
export const MSG_GET_PROTOCOL_INFO = 0x52;
export const MSG_SESSION_OPEN = 0x53; // SESSION_OPEN (§2.2)
export const MSG_SESSION_CLOSE = 0x54; // SESSION_CLOSE (§2.2)
export const MSG_GET_PRESET_LIST = 0x55; // preset list request (§26)
export const MSG_PRESET_APPLY = 0x56; // apply a stored preset (§26)
export const MSG_PRESET_DELETE = 0x57; // delete a stored preset (§26)
export const MSG_GET_METER_DESC = 0x5C;
export const MSG_GET_PRESET = 0x5D; // read stored preset content (§26)
export const MSG_EVENT = 0x89;
export const MSG_LOG = 0x8A;
export const MSG_PONG = 0x8B;
export const MSG_CAPS = 0xC0; // DSP_CAPS
export const MSG_DESC = 0xC1; // DSP_DESC
export const MSG_STATE = 0xC2; // DSP_STATE
export const MSG_PARAM = 0xC3; // DSP_PARAM (§10.1)
export const MSG_VOLUME_STATE = 0xC4; // DSP_VOLUME (§17)
export const MSG_METERS = 0xC6; // (§20)
export const MSG_LOAD = 0xC8; // (§21)
export const MSG_EQ_CURVE = 0xCA; // (§22)
export const MSG_BLOCK_DESC = 0xCB;
export const MSG_BYPASS_STATE = 0xCC; // (§16)
export const MSG_BLOCK_EVENT = 0xCD; // (§11)
export const MSG_DEVICE_INFO = 0xD0;
export const MSG_PROTOCOL_INFO = 0xD1;
export const MSG_SESSION_INFO = 0xD2; // SESSION_INFO (§2.2)
export const MSG_PRESET_LIST = 0xD3; // preset list reply (§26)
export const MSG_PRESET_TRANSFER = 0xD8; // BEGIN reply: transfer_id, max_chunk
export const MSG_PRESET_DATA = 0xD9; // stored preset content piece (§26)
export const MSG_METER_DESC = 0xD7;
export const MSG_ACK = 0xFE;
export const DSP_PROTO_VERSION_V1 = 3;

// TLV tags
export const TLV_TEXT = 0x20; // LOG text (§23) — the only text tag of v1.0
export const TLV_RATE_HZ = 0x32; // EVENT FORMAT_CHANGED: u32 (§23)
export const TLV_SLOT_BITS = 0x33; // EVENT FORMAT_CHANGED: u8 (§23)
export const TLV_NAME = 0x34; // DEVICE_INFO / CAPS / DESC identity; STATE_RESYNC revision
export const TLV_CORE_VERSION = 0x35; // CAPS / DESC identity; STATE_RESYNC reason
export const TLV_FW_VERSION = 0x36; // DEVICE_INFO / CAPS / DESC identity; PRESET_APPLIED id
export const TLV_LABEL = 0x37; // DSP_DESC record
export const TLV_ENUM_ITEMS = 0x38; // DSP_DESC record; DEVICE_INFO MODEL
export const TLV_GROUP = 0x39; // DSP_DESC record; DEVICE_INFO HW_VERSION
export const TLV_UNIT = 0x3A; // DSP_DESC record; DEVICE_INFO MANUFACTURER
export const TLV_SERIAL_NUMBER = 0x3B; // DEVICE_INFO
export const TLV_UI_HINT = 0x3C; // DSP_DESC record
export const TLV_PRECISION = 0x3D; // DSP_DESC record
export const TLV_EXPECTED_REVISION = 0x3E; // optional guard on host write commands (§10)
export const TLV_ACTUAL_RATE_HZ = 0x3F; // ACK (§15)

// Limits from the document
export const PONG_SIZE = 5; // §1.2
export const PROTOCOL_INFO_SIZE = 21; // §1.3
export const DEVICE_INFO_FIXED = 24; // §1.4
export const CAPS_FIXED = 18; // §6
export const BLOCK_DESC_HEADER = 14; // §7
export const METER_DESC_HEADER = 10; // §19
export const DESC_HEADER = 10; // §8
export const STATE_HEADER = 14; // §9
export const NAME_MAX = 31; // §1.4, §6
export const VERSION_MAX = 23; // §1.4, §6
export const SLOT_NAME_MAX = 31; // §7
export const TYPE_ID_MAX = 31; // §7
export const PARAM_ID_MAX = 63; // §5, §8
export const METER_ID_MAX = 63; // §19
export const METER_UNIT_MAX = 15; // §19
export const GROUP_MAX = 39; // §8
export const UNIT_MAX = 15; // §8
export const LABEL_MAX = 31; // §8
export const ENUM_ITEMS_MAX = 16; // §8: n <= 16
export const ENUM_ITEMS_MAX_BYTES = 128; // §8: value up to 128 bytes
export const UI_HINT_SIZE = 2; // §8
export const PRECISION_MAX = 6; // §8
export const DESC_RECORD_FIXED = 29; // §8: fixed part before id_len
export const DESC_RECORD_MAX = 321; // §8: the worst legal record
export const STATE_MAX_VALUES = 126; // §9: "в кадре не больше 126 значений"
export const PARAM_EVENT_SIZE = 18; // §10.1 DSP_PARAM
export const BLOCK_EVENT_SIZE = 15; // §11
export const BYPASS_STATE_SIZE = 10; // §16
export const VOLUME_STATE_SIZE = 13; // §17
export const SESSION_INFO_SIZE = 12; // §2.2
export const SESSION_CLIENT_ID = 16; // §2.2 SESSION_OPEN client_id
export const SESSION_NAME_MAX = 31; // §2.2: name 1..31
export const SESSION_VERSION_MAX = 23; // §2.2: version 1..23
export const PRESET_ID_SIZE = 16; // §26: preset_id is 16 bytes
export const PRESET_NAME_MAX = 31; // §26: name 1..31
export const PRESET_FORMAT_VERSION = 1; // §26: the only format this version accepts
export const PRESET_MAX_CHUNK = 510; // §26: CHUNK len and max_chunk are 1..510
export const PRESET_CONTENT_SLOT_NAME_MAX = 31; // §26 record type 1: slot name 1..31
export const PRESET_CONTENT_ID_MAX = 63; // §26 record type 2/3: full id 1..63
export const LOAD_SIZE = 11; // §21: fixed part before the optional tail
export const LOAD_HAS_SLOTS = 0x01; // §21: flags bit 0
export const EQ_POINTS_MAX = 128; // §22: 1..128 requested points
export const EQ_POINTS_DEFAULT_MAX = EQ_POINTS_MAX; // a module may send fewer than requested

// Stream bits of SUBSCRIBE / METERS (§18, §20)
export const STREAM_LEVELS = 1 << 0; // LEVELS: output peak/rms
export const STREAM_EFFECTIVE = 1 << 5; // EFFECTIVE: Coordinator values
export const STREAM_BLOCK_METERS = 1 << 6; // BLOCK_METERS: block meter list
export const STREAM_RESERVED_BITS = 0x001E;
export const STREAMS_KNOWN = STREAM_LEVELS | STREAM_EFFECTIVE | STREAM_BLOCK_METERS;
export const SILENCE_CDB = -32768;
export const SUBSCRIBE_MASK_MAX_LEN = 32; // §18: mask_len 1..32
export const SUBSCRIBE_RATE_MAX_HZ = 30; // §18: rate 1..30, larger is clipped by the module
export const METERS_MAX_PAIRS_ONE_LIST = 85;
export const METERS_MAX_PAIRS_LEVELS_ONE_LIST = 84;
export const METERS_MAX_PAIRS_TWO_LISTS = 84;
export const METERS_MAX_PAIRS_LEVELS_TWO_LISTS = 83;

// Feature bits, DSP_CAPS.feature_bits (§6.1)
export const FEAT_EQ_CURVE = 1 << 0;
export const FEAT_STATE = 1 << 1;
export const FEAT_SET_BY_ID = 1 << 2;
export const FEAT_PARAM_EVENT = 1 << 3;
export const FEAT_ENUM_ITEMS = 1 << 4;
export const FEAT_METERS = 1 << 5;
export const FEAT_BLOCK_DESC = 1 << 6;
export const FEAT_SET_BLOCK = 1 << 7;
export const FEAT_BYPASS_RW = 1 << 8;
export const FEAT_LOAD = 1 << 10;
export const FEAT_BLOCK_EVENT = 1 << 14;
export const FEAT_PRESET_STORAGE = 1 << 15; // §6.1 bit 15, §26 device-side presets
export const FEAT_METER_DESC = 1 << 23;

// Protocol feature bits, PROTOCOL_INFO.protocol_feature_bits (§1.3)
export const PROTO_FEAT_SESSION = 1 << 0;
export const PROTO_FEAT_MULTI_SESSION = 1 << 1;
export const PROTO_FEAT_MULTI_CONTROLLER = 1 << 2;
export const PROTO_FEAT_STATE_REVISION = 1 << 3;
export const PROTO_FEAT_SECURITY_ROLES = 1 << 4;
export const PROTO_FEAT_DYNAMIC_UI_METADATA = 1 << 5;
export const PROTO_FEAT_EXPECTED_REVISION = 1 << 6;

// Session roles (§2.2)
export const ROLE_OBSERVER = 1;
export const ROLE_CONTROLLER = 2;
export const ROLE_ADMIN = 3;
export const ROLE_MIN = ROLE_OBSERVER;
export const ROLE_MAX = ROLE_ADMIN;

// Volume owner (§27)
export const OWNER_SHARED = 0;
export const OWNER_MODULE = 1;
export const OWNER_HOST = 2;
export const OWNER_MAX = OWNER_HOST;

// Block slot flags (§7)
export const SLOT_FLAG_IS_BLOCK = 1 << 0;
export const SLOT_FLAG_PRESENT = 1 << 1;
export const SLOT_FLAG_ENABLED = 1 << 2;
export const SLOT_FLAG_CAN_DISABLE = 1 << 3;
export const SLOT_FLAG_AUTO_OFF = 1 << 4;
export const SLOT_FLAG_PERSISTED = 1 << 5;
export const SLOT_FLAGS_RESERVED = 0xC0; // §7: bits 6-7 are reserved, 0

// Parameter record flags (§8)
export const PARAM_FLAG_ADVANCED = 1 << 0;
export const PARAM_FLAG_READ_ONLY = 1 << 1;
export const PARAM_FLAG_REQUIRES_RESTART = 1 << 2;
export const PARAM_FLAG_HIDDEN = 1 << 3;
export const PARAM_FLAG_VOLATILE = 1 << 4;
export const PARAM_FLAG_AUTO_CAPABLE = 1 << 5;
export const PARAM_FLAGS_RESERVED = 0xC0; // §8: bits 6-7 are reserved, 0

// Parameter type / scale (§8)
export const PARAM_TYPE_FLOAT = 0;
export const PARAM_TYPE_INT = 1;
export const PARAM_TYPE_BOOL = 2;
export const PARAM_TYPE_ENUM = 3;
export const PARAM_SCALE_LIN = 0;
export const PARAM_SCALE_LOG = 1;

// Meter kind / value type (§19)
export const METER_KIND_COMMON = 0;
export const METER_KIND_LEVEL = 1;
export const METER_KIND_REDUCTION = 2;
export const METER_KIND_GAIN = 3;
export const METER_KIND_COUNTER = 4;
export const METER_KIND_FLAG = 5;
export const METER_VALUE_F32 = 0;
export const METER_VALUE_U32 = 1;

// UI hint widgets (§8)
export const UI_WIDGET_AUTO = 0;
export const UI_WIDGET_SLIDER = 1;
export const UI_WIDGET_NUMBER = 2;
export const UI_WIDGET_SWITCH = 3;
export const UI_WIDGET_SELECT = 4;
export const UI_WIDGET_READ_ONLY = 5;
export const UI_WIDGET_MAX = UI_WIDGET_READ_ONLY;

// Events (§23)
export const EVT_I2S_CLOCK_LOST = 0x03;
export const EVT_BOOTED = 0x04;
export const EVT_CLOCK_BACK = 0x40;
export const EVT_FORMAT_CHANGED = 0x41;
export const EVT_FORMAT_ERROR = 0x42;
export const EVT_OVERLOAD = 0x43;
export const EVT_PRESET_APPLIED = 0x44;
export const EVT_DEVICE_READY = 0x45;
export const EVT_DSP_LAYOUT_CHANGED = 0x48;
export const EVT_DEVICE_RESTARTING = 0x49;
export const EVT_STATE_RESYNC = 0x4A;
export const RESYNC_REASON_OVERFLOW = 1;
export const RESYNC_REASON_MASS_CHANGE = 2;
export const RESYNC_REASON_PRESET = 3;
export const TLV_PRESET_ID = 0x36;
export const TLV_PRESET_SKIPPED = 0x37;

// §23 LOG
export const LOG_LEVEL_ERROR = 1;
export const LOG_LEVEL_WARN = 2;

// §26 presets
export const PRESET_LIST_HEADER = 12; // §26: first_index, count, left, max_size, max_presets
export const PRESET_DATA_HEADER = 24; // §26: preset_id[16] + total_size + offset
export const PRESET_REC_BLOCK = 1; // slot: u8 name_len | name | u8 enabled
export const PRESET_REC_PARAM = 2; // parameter: u8 id_len | full id | f32 value
export const PRESET_REC_CHECK = 3; // Coordinator check: u8 id_len | full id
export const PRESET_REC_COORD = 4; // Coordinator switch: u8 on
