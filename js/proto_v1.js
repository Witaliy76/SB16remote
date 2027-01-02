// DFE protocol v1.0, host side: read every module message, build every request.
//
// Port of proto_v1.py. Function and field names are kept exactly, so the two can
// be compared field by field (tests/js_parity.py). Rules of §31: a longer reply
// is fine and its tail is skipped; anything cut short rejects the whole frame;
// unknown TLVs are skipped; an unknown ACK code reads as FAILED.
//
// Types: bytes are Uint8Array, a missing value is null, text is a string.
// A damaged message throws ProtoDecodeError, a wrong argument ArgumentError.
import { ArgumentError, ProtoDecodeError } from "./codec.js";
import * as C from "./proto_const.js";

export * from "./codec.js";
export * from "./proto_const.js";

const names = (object) => Object.freeze(object);
export const ROLE_NAMES = names({ 1: "Observer", 2: "Controller", 3: "Admin" });
export const PARAM_TYPE_NAMES = names({ 0: "FLOAT", 1: "INT", 2: "BOOL", 3: "ENUM" });
export const LOG_LEVEL_NAMES = names({ 1: "ERROR", 2: "WARN" });
export const RESYNC_REASON_NAMES = names({ 1: "OVERFLOW", 2: "MASS_CHANGE", 3: "PRESET" });
export const EVENT_NAMES = names({
  [C.EVT_I2S_CLOCK_LOST]: "I2S_CLOCK_LOST",
  [C.EVT_BOOTED]: "BOOTED",
  [C.EVT_CLOCK_BACK]: "CLOCK_BACK",
  [C.EVT_FORMAT_CHANGED]: "FORMAT_CHANGED",
  [C.EVT_FORMAT_ERROR]: "FORMAT_ERROR",
  [C.EVT_OVERLOAD]: "OVERLOAD",
  [C.EVT_PRESET_APPLIED]: "PRESET_APPLIED",
  [C.EVT_DEVICE_READY]: "DEVICE_READY",
  [C.EVT_DSP_LAYOUT_CHANGED]: "DSP_LAYOUT_CHANGED",
  [C.EVT_DEVICE_RESTARTING]: "DEVICE_RESTARTING",
  [C.EVT_STATE_RESYNC]: "STATE_RESYNC",
});
/** §15. STALE_LAYOUT is 9, not 5. */
export const AckResult = names({
  OK: 0, BAD_ARG: 1, BUSY: 2, UNSUPPORTED: 3, FAILED: 4, UNAUTHORIZED: 5,
  CONFLICT: 6, NOT_FOUND: 7, RATE_LIMITED: 8, STALE_LAYOUT: 9, TOO_LARGE: 10, INTERNAL: 11,
});
const ACK_MAX = AckResult.INTERNAL;

// Tags a message knows. Only these may not repeat; unknown ones are opaque (§31).
const DEVICE_INFO_TAGS = new Set([C.TLV_NAME, C.TLV_FW_VERSION, C.TLV_ENUM_ITEMS, C.TLV_GROUP, C.TLV_UNIT, C.TLV_SERIAL_NUMBER]);
const IDENTITY_TAGS = new Set([C.TLV_NAME, C.TLV_CORE_VERSION, C.TLV_FW_VERSION]);
const DESC_RECORD_TAGS = new Set([C.TLV_LABEL, C.TLV_ENUM_ITEMS, C.TLV_GROUP, C.TLV_UNIT, C.TLV_UI_HINT, C.TLV_PRECISION]);
const ACK_TAGS = new Set([C.TLV_ACTUAL_RATE_HZ]);
const LOG_TAGS = new Set([C.TLV_TEXT]);
const EVENT_TAGS = {
  [C.EVT_FORMAT_CHANGED]: new Set([C.TLV_RATE_HZ, C.TLV_SLOT_BITS]),
  [C.EVT_STATE_RESYNC]: new Set([C.TLV_NAME, C.TLV_CORE_VERSION]),
  [C.EVT_PRESET_APPLIED]: new Set([C.TLV_PRESET_ID, C.TLV_PRESET_SKIPPED]),
};

// ---- Bounded reading ---------------------------------------------------------

const bad = (message) => { throw new ProtoDecodeError(message); };
const utf8 = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });

function text_of(raw, what) {
  try {
    return utf8.decode(raw);
  } catch {
    return bad(`${what}: not valid UTF-8`);
  }
}

/** Cursor where every read either fits or throws: a cut frame never yields undefined. */
class Cur {
  constructor(buf, where, end = buf.length) {
    this.buf = buf;
    this.view = new DataView(buf.buffer, buf.byteOffset, buf.byteLength);
    this.pos = 0;
    this.end = end;
    this.where = where;
  }
  get left() { return this.end - this.pos; }
  skip(n, what) {
    if (n > this.left) bad(`${this.where}.${what}: need ${n} bytes at ${this.pos}, have ${this.left}`);
    const at = this.pos;
    this.pos += n;
    return at;
  }
  u8(what) { return this.view.getUint8(this.skip(1, what)); }
  i8(what) { return this.view.getInt8(this.skip(1, what)); }
  u16(what) { return this.view.getUint16(this.skip(2, what), true); }
  i16(what) { return this.view.getInt16(this.skip(2, what), true); }
  u32(what) { return this.view.getUint32(this.skip(4, what), true); }
  f32(what) { return this.view.getFloat32(this.skip(4, what), true); }
  take(n, what) {
    const at = this.skip(n, what);
    return this.buf.slice(at, at + n);
  }
  /** u8 length + UTF-8, length within lo..hi. */
  text(lo, hi, what) {
    const n = this.u8(`${what}_len`);
    if (n < lo || n > hi) bad(`${this.where}.${what}: length ${n} outside ${lo}..${hi}`);
    return text_of(this.take(n, what), `${this.where}.${what}`);
  }
}

function header(payload, size, what) {
  if (payload.length < size) bad(`${what}: payload is ${payload.length} bytes, need at least ${size}`);
  return new Cur(payload, what);
}

function tlv_run(cur, what, known = null) {
  const out = [];
  const seen = new Set();
  while (cur.left > 0) {
    if (cur.left < 2) bad(`${what}: TLV header truncated at ${cur.pos}`);
    const tag = cur.u8("tag");
    const n = cur.u8("len");
    if (n > cur.left) bad(`${what}: TLV 0x${tag.toString(16)} length ${n} runs past the frame`);
    if (known?.has(tag)) {
      if (seen.has(tag)) bad(`${what}: TLV 0x${tag.toString(16)} appears twice`);
      seen.add(tag);
    }
    out.push([tag, cur.take(n, "value")]);
  }
  return out;
}

function record_tlvs(cur, where, known) {
  return tlv_run(new Cur(cur.take(cur.u8("tlv_len"), "tlv"), where), where, known);
}

function need_len(value, lo, hi, what) {
  if (value.length < lo || value.length > hi) bad(`${what}: length ${value.length} outside ${lo}..${hi}`);
  return value;
}
const tlv_text = (value, hi, what) => text_of(need_len(value, 1, hi, what), what);

/** §6: NAME, CORE_VERSION, FW_VERSION, all mandatory. */
function identity(cur, what) {
  const got = { name: "", core_version: "", fw_version: "" };
  for (const [tag, value] of tlv_run(cur, what, IDENTITY_TAGS)) {
    if (tag === C.TLV_NAME) got.name = tlv_text(value, C.NAME_MAX, `${what}.NAME`);
    else if (tag === C.TLV_CORE_VERSION) got.core_version = tlv_text(value, C.VERSION_MAX, `${what}.CORE_VERSION`);
    else if (tag === C.TLV_FW_VERSION) got.fw_version = tlv_text(value, C.VERSION_MAX, `${what}.FW_VERSION`);
  }
  for (const [key, value] of Object.entries(got)) if (!value) bad(`${what}: mandatory TLV missing: ${key}`);
  return got;
}

const times = (n, make) => Array.from({ length: n }, (_, i) => make(i));

/** Decoded messages are frozen: a reader cannot change what the module said. */
class Message {
  constructor(fields) {
    Object.assign(this, fields);
    Object.freeze(this);
  }
}

// ---- §1, §2: who is there ----------------------------------------------------

export class Pong extends Message {
  /** §1.2: one PONG alone does not prove DFE. */
  get is_v1() { return this.protocol === C.DSP_PROTO_VERSION_V1; }
}
export function decode_pong(payload) {
  const c = header(payload, C.PONG_SIZE, "PONG");
  return new Pong({ protocol: c.u8("protocol"), fw_major: c.u8("fw_major"), fw_minor: c.u8("fw_minor"), fw_build: c.u16("fw_build") });
}

export class ProtocolInfo extends Message {
  get feature_bits() { return this.protocol_feature_bits; }
  get is_v1() { return this.major === 1; }
  has(bit) { return (this.protocol_feature_bits & bit) !== 0; }
}
export function decode_protocol_info(payload) {
  const c = header(payload, C.PROTOCOL_INFO_SIZE, "PROTOCOL_INFO");
  return new ProtocolInfo({
    major: c.u8("major"),
    minor: c.u8("minor"),
    patch: c.u8("patch"),
    min_compatible_minor: c.u8("min_compatible_minor"),
    max_payload: c.u16("max_payload"),
    max_inflight: c.u8("max_inflight"),
    transport_bits: c.u16("transport_bits"),
    protocol_feature_bits: c.u32("protocol_feature_bits"),
    session_id: c.u32("session_id"),
    state_revision: c.u32("state_revision"),
  });
}

export class DeviceInfo extends Message {}
export function decode_device_info(payload) {
  const c = header(payload, C.DEVICE_INFO_FIXED, "DEVICE_INFO");
  const f = {
    device_id: c.take(16, "device_id"),
    boot_id: c.u32("boot_id"),
    device_class: c.u8("device_class"),
    max_sessions: c.u8("max_sessions"),
    active_sessions: c.u8("active_sessions"),
    flags: c.u8("flags"),
    name: "", fw_version: "", model: "", hw_version: "", manufacturer: "", serial_number: "",
  };
  const fields = {
    [C.TLV_NAME]: ["name", C.NAME_MAX],
    [C.TLV_FW_VERSION]: ["fw_version", C.VERSION_MAX],
    [C.TLV_ENUM_ITEMS]: ["model", C.NAME_MAX], // 0x38 means MODEL in this message
    [C.TLV_GROUP]: ["hw_version", C.VERSION_MAX], // 0x39 means HW_VERSION
    [C.TLV_UNIT]: ["manufacturer", C.NAME_MAX], // 0x3A means MANUFACTURER
    [C.TLV_SERIAL_NUMBER]: ["serial_number", C.NAME_MAX],
  };
  for (const [tag, value] of tlv_run(c, "DEVICE_INFO", DEVICE_INFO_TAGS)) {
    if (fields[tag]) f[fields[tag][0]] = tlv_text(value, fields[tag][1], `DEVICE_INFO.${fields[tag][0]}`);
  }
  if (!f.name || !f.fw_version) bad("DEVICE_INFO: mandatory NAME or FW_VERSION missing");
  return new DeviceInfo(f);
}

export class SessionInfo extends Message {
  get role_name() { return ROLE_NAMES[this.granted_role] ?? `role ${this.granted_role}`; }
  get has_heartbeat() { return this.heartbeat_s > 0; }
  get flags_reserved() { return this.session_flags !== 0; }
}
export function decode_session_info(payload) {
  const c = header(payload, C.SESSION_INFO_SIZE, "SESSION_INFO");
  return new SessionInfo({
    session_id: c.u32("session_id"),
    granted_role: c.u8("granted_role"),
    max_inflight: c.u8("max_inflight"),
    heartbeat_s: c.u8("heartbeat_s"),
    session_flags: c.u8("session_flags"),
    boot_id: c.u32("boot_id"),
  });
}

// ---- §6-§9, §19: the model ---------------------------------------------------

export class Caps extends Message {
  /** §6.1: look at bits, never at the version number. */
  has(bit) { return (this.feature_bits & bit) !== 0; }
  get is_v1() { return this.dsp_proto_version === C.DSP_PROTO_VERSION_V1; }
}
export function decode_caps(payload) {
  const c = header(payload, C.CAPS_FIXED, "CAPS");
  const fixed = {
    dsp_proto_version: c.u8("dsp_proto_version"),
    layout_fp: c.u32("layout_fp"),
    param_count: c.u16("param_count"),
    slot_count: c.u16("slot_count"),
    feature_bits: c.u32("feature_bits"),
    max_rate_hz: c.u32("max_rate_hz"),
    slot_bits_mask: c.u8("slot_bits_mask"),
  };
  return new Caps({ ...fixed, ...identity(c, "CAPS") });
}

class SlotFlags extends Message {
  get is_block() { return (this.flags & C.SLOT_FLAG_IS_BLOCK) !== 0; }
  get is_present() { return (this.flags & C.SLOT_FLAG_PRESENT) !== 0; }
  get is_enabled() { return (this.flags & C.SLOT_FLAG_ENABLED) !== 0; }
  get can_disable() { return (this.flags & C.SLOT_FLAG_CAN_DISABLE) !== 0; }
  get auto_off() { return (this.flags & C.SLOT_FLAG_AUTO_OFF) !== 0; }
  get persisted() { return (this.flags & C.SLOT_FLAG_PERSISTED) !== 0; }
  /** §7: a block runs when ENABLED = 1 and AUTO_OFF = 0. */
  get is_running() { return this.is_enabled && !this.auto_off; }
}
export class SlotRecord extends SlotFlags {}
export class BlockDescFrame extends Message {}
export function decode_block_desc(payload) {
  const c = header(payload, C.BLOCK_DESC_HEADER, "BLOCK_DESC");
  const head = {
    first_index: c.u16("first_index"),
    count: c.u16("count"),
    slots_left: c.u16("slots_left"),
    layout_fp: c.u32("layout_fp"),
    state_revision: c.u32("state_revision"),
  };
  const records = times(head.count, (i) => {
    c.where = `BLOCK_DESC.record[${i}]`;
    const slot = c.u16("slot");
    const flags = c.u8("flags");
    if (flags & C.SLOT_FLAGS_RESERVED) bad(`${c.where}: reserved flag bits set`);
    const name = c.text(1, C.SLOT_NAME_MAX, "name");
    const type_id = c.text(1, C.TYPE_ID_MAX, "type_id");
    return new SlotRecord({ slot, flags, name, type_id, extra_tlvs: record_tlvs(c, `${c.where}.tlv`) });
  });
  return new BlockDescFrame({ ...head, records });
}

export class MeterRecord extends Message {
  /** §19: an unknown kind reads as "common". */
  get kind_known() { return this.kind <= C.METER_KIND_FLAG ? this.kind : C.METER_KIND_COMMON; }
  get value_size() { return 4; }
}
export class MeterDescFrame extends Message {}
export function decode_meter_desc(payload) {
  const c = header(payload, C.METER_DESC_HEADER, "METER_DESC");
  const head = {
    first_index: c.u16("first_index"),
    count: c.u16("count"),
    meters_left: c.u16("meters_left"),
    meters_fp: c.u32("meters_fp"),
  };
  const records = times(head.count, (i) => {
    c.where = `METER_DESC.record[${i}]`;
    const index = c.u16("index");
    const slot = c.u16("slot");
    const kind = c.u8("kind");
    const value_type = c.u8("value_type");
    if (value_type > C.METER_VALUE_U32) bad(`${c.where}: value_type ${value_type} is not 0 or 1`);
    return new MeterRecord({
      index, slot, kind, value_type,
      min: c.f32("min"),
      max: c.f32("max"),
      meter_id: c.text(1, C.METER_ID_MAX, "id"),
      unit: c.text(0, C.METER_UNIT_MAX, "unit"),
      extra_tlvs: record_tlvs(c, `${c.where}.tlv`),
    });
  });
  return new MeterDescFrame({ ...head, records });
}

export class ParamDesc extends Message {
  get type_name() { return PARAM_TYPE_NAMES[this.type] ?? `?${this.type}`; }
  get is_advanced() { return (this.flags & C.PARAM_FLAG_ADVANCED) !== 0; }
  get is_read_only() { return (this.flags & C.PARAM_FLAG_READ_ONLY) !== 0; }
  get requires_restart() { return (this.flags & C.PARAM_FLAG_REQUIRES_RESTART) !== 0; }
  get is_hidden() { return (this.flags & C.PARAM_FLAG_HIDDEN) !== 0; }
  get is_volatile() { return (this.flags & C.PARAM_FLAG_VOLATILE) !== 0; }
  get is_auto_capable() { return (this.flags & C.PARAM_FLAG_AUTO_CAPABLE) !== 0; }
}
export class DescFrame extends Message {}

function enum_items_of(value, where) {
  need_len(value, 1, C.ENUM_ITEMS_MAX_BYTES, where);
  const c = new Cur(value, where);
  const n = c.u8("n");
  if (n > C.ENUM_ITEMS_MAX) bad(`${where}: ${n} items, limit is ${C.ENUM_ITEMS_MAX}`);
  const items = times(n, () => c.text(0, 255, "item"));
  if (c.left) bad(`${where}: ${c.left} bytes after ${n} items`);
  return items;
}

function desc_record(c, where) {
  c.where = where;
  const f = {
    index: c.u16("index"),
    slot: c.u16("slot"),
    type: c.u8("type"),
    scale: c.u8("scale"),
    flags: c.u8("flags"),
    value_size: c.u8("value_size"),
  };
  if (f.type > C.PARAM_TYPE_ENUM) bad(`${where}: type ${f.type} is not 0..3`);
  if (f.scale > C.PARAM_SCALE_LOG) bad(`${where}: scale ${f.scale} is not 0 or 1`);
  if (f.value_size !== 4) bad(`${where}: value_size ${f.value_size}, only 4 (f32) is defined`);
  if (f.flags & C.PARAM_FLAGS_RESERVED) bad(`${where}: reserved flag bits set`);
  for (const key of ["min", "max", "default", "step", "smooth_ms"]) f[key] = c.f32(key);
  f.param_id = c.text(1, C.PARAM_ID_MAX, "id");
  Object.assign(f, { label: "", enum_items: [], group: "", unit: "", ui_widget: null, ui_flags: 0, precision: null });

  for (const [tag, value] of record_tlvs(c, `${where}.tlv`, DESC_RECORD_TAGS)) {
    if (tag === C.TLV_LABEL) f.label = tlv_text(value, C.LABEL_MAX, `${where}.LABEL`);
    else if (tag === C.TLV_GROUP) f.group = tlv_text(value, C.GROUP_MAX, `${where}.GROUP`);
    else if (tag === C.TLV_UNIT) f.unit = tlv_text(value, C.UNIT_MAX, `${where}.UNIT`);
    else if (tag === C.TLV_ENUM_ITEMS) f.enum_items = enum_items_of(value, `${where}.ENUM_ITEMS`);
    else if (tag === C.TLV_UI_HINT) {
      need_len(value, C.UI_HINT_SIZE, C.UI_HINT_SIZE, `${where}.UI_HINT`);
      if (value[0] > C.UI_WIDGET_MAX) bad(`${where}.UI_HINT: widget ${value[0]} above ${C.UI_WIDGET_MAX}`);
      [f.ui_widget, f.ui_flags] = value;
    } else if (tag === C.TLV_PRECISION) {
      need_len(value, 1, 1, `${where}.PRECISION`);
      if (value[0] > C.PRECISION_MAX) bad(`${where}.PRECISION: ${value[0]} above ${C.PRECISION_MAX}`);
      f.precision = value[0];
    }
  }
  // §8: an ENUM must name its items, and nothing else may carry them.
  if ((f.type === C.PARAM_TYPE_ENUM) !== f.enum_items.length > 0) bad(`${where}: type and ENUM_ITEMS disagree`);
  return new ParamDesc(f);
}

export function decode_desc(payload) {
  const c = header(payload, C.DESC_HEADER, "DESC");
  const head = {
    first_index: c.u16("first_index"),
    count: c.u16("count"),
    params_left: c.u16("params_left"),
    layout_fp: c.u32("layout_fp"),
  };
  const records = times(head.count, (i) => desc_record(c, `DESC.record[${i}]`));
  // §8: only the first page carries the identity; on later pages the rest is skipped.
  const who = head.first_index === 0 ? identity(c, "DESC") : { name: "", core_version: "", fw_version: "" };
  return new DescFrame({ ...head, records, ...who });
}

export class StateFrame extends Message {}
export function decode_state(payload) {
  const c = header(payload, C.STATE_HEADER, "STATE");
  const head = {
    first_index: c.u16("first_index"),
    count: c.u16("count"),
    params_left: c.u16("params_left"),
    layout_fp: c.u32("layout_fp"),
    state_revision: c.u32("state_revision"),
  };
  if (head.count > C.STATE_MAX_VALUES) bad(`STATE: count ${head.count} above ${C.STATE_MAX_VALUES}`);
  return new StateFrame({ ...head, values: times(head.count, () => c.f32("value")) });
}

// ---- §10-§17: what changed ---------------------------------------------------

export class ParamEvent extends Message {}
export function decode_param(payload) {
  const c = header(payload, C.PARAM_EVENT_SIZE, "PARAM");
  return new ParamEvent({
    index: c.u16("index"),
    value: c.f32("value"),
    layout_fp: c.u32("layout_fp"),
    state_revision: c.u32("state_revision"),
    origin_session_id: c.u32("origin_session_id"),
  });
}

export class BlockEvent extends SlotFlags {}
export function decode_block_event(payload) {
  const c = header(payload, C.BLOCK_EVENT_SIZE, "BLOCK_EVENT");
  return new BlockEvent({
    slot: c.u16("slot"),
    flags: c.u8("flags"),
    layout_fp: c.u32("layout_fp"),
    state_revision: c.u32("state_revision"),
    origin_session_id: c.u32("origin_session_id"),
  });
}

export class BypassState extends Message {
  get is_on() { return this.on === 1; }
  /** §16: the second message after the crossfade carries transitioning = 0. */
  get is_settled() { return this.transitioning === 0; }
}
export function decode_bypass_state(payload) {
  const c = header(payload, C.BYPASS_STATE_SIZE, "BYPASS_STATE");
  return new BypassState({
    on: c.u8("on"),
    transitioning: c.u8("transitioning"),
    state_revision: c.u32("state_revision"),
    origin_session_id: c.u32("origin_session_id"),
  });
}

export class VolumeState extends Message {
  get is_muted() { return this.mute === 1; }
  get volume_db() { return this.volume_cdb / 100; }
}
export function decode_volume_state(payload) {
  const c = header(payload, C.VOLUME_STATE_SIZE, "VOLUME_STATE");
  return new VolumeState({
    volume_cdb: c.i16("volume_cdb"),
    mute: c.u8("mute"),
    balance_db: c.i8("balance_db"),
    owner: c.u8("owner"),
    state_revision: c.u32("state_revision"),
    origin_session_id: c.u32("origin_session_id"),
  });
}

// ---- §20-§22: live readings --------------------------------------------------

export class SlotLoad extends Message {}
export class LoadFrame extends Message {
  get has_slots() { return (this.flags & C.LOAD_HAS_SLOTS) !== 0; }
}
export function decode_load(payload) {
  const c = header(payload, C.LOAD_SIZE, "LOAD");
  const f = {
    flags: c.u8("flags"),
    mean_cdeg: c.u16("mean_cdeg"),
    peak_cdeg: c.u16("peak_cdeg"),
    overload_count: c.u32("overload_count"),
    window_ms: c.u16("window_ms"),
    layout_fp: null,
    slots: [],
  };
  if (f.flags & C.LOAD_HAS_SLOTS) {
    f.layout_fp = c.u32("layout_fp");
    f.slots = times(c.u8("count"), () =>
      new SlotLoad({ slot: c.u16("slot"), mean_cdeg: c.u16("mean_cdeg"), peak_cdeg: c.u16("peak_cdeg") }));
  }
  return new LoadFrame(f);
}

export class EqCurve extends Message {}
export function decode_eq_curve(payload) {
  const c = header(payload, 7, "EQ_CURVE");
  const head = { slot: c.u16("slot"), f_min_hz: c.u16("f_min_hz"), f_max_hz: c.u16("f_max_hz") };
  const n = c.u8("n");
  if (n > C.EQ_POINTS_MAX) bad(`EQ_CURVE: ${n} points above ${C.EQ_POINTS_MAX}`);
  return new EqCurve({ ...head, points: times(n, () => c.i16("point")) });
}

/** Raw 4 bytes as u32: their meaning depends on METER_DESC, see meter_value(). */
export class MeterPair extends Message {}
export class MetersFrame extends Message {
  get has_levels() { return (this.streams_mask & C.STREAM_LEVELS) !== 0; }
  get has_effective() { return (this.streams_mask & C.STREAM_EFFECTIVE) !== 0; }
  get has_block_meters() { return (this.streams_mask & C.STREAM_BLOCK_METERS) !== 0; }
  /** Peak L/R and RMS L/R in dBFS, null where there is silence. */
  levels_db() {
    return [this.peak_l, this.peak_r, this.rms_l, this.rms_r].map((v) => (v === null || v <= C.SILENCE_CDB ? null : v / 100));
  }
}
function meter_list(c, what) {
  const fp = c.u32(`${what}.fp`);
  return [fp, times(c.u8(`${what}.count`), () => new MeterPair({ index: c.u16("index"), bits: c.u32("bits") }))];
}
/** §20: streams follow in ascending bit order; bits above 6 are future data at the end. */
export function decode_meters(payload) {
  const c = header(payload, 2, "METERS");
  const mask = c.u16("streams_mask");
  if (mask & C.STREAM_RESERVED_BITS) bad("METERS: reserved stream bits set (§20)");
  const f = {
    streams_mask: mask, peak_l: null, peak_r: null, rms_l: null, rms_r: null,
    layout_fp: null, effective: [], meters_fp: null, block: [],
  };
  if (mask & C.STREAM_LEVELS) for (const key of ["peak_l", "peak_r", "rms_l", "rms_r"]) f[key] = c.i16(key);
  if (mask & C.STREAM_EFFECTIVE) [f.layout_fp, f.effective] = meter_list(c, "effective");
  if (mask & C.STREAM_BLOCK_METERS) [f.meters_fp, f.block] = meter_list(c, "block");
  return new MetersFrame(f);
}

const scratch = new DataView(new ArrayBuffer(4));
/** f32 meters use NaN for "no data"; an unknown type returns the raw number. */
export function meter_value(bits, value_type) {
  if (value_type !== C.METER_VALUE_F32) return bits >>> 0;
  scratch.setUint32(0, bits >>> 0);
  return scratch.getFloat32(0);
}
export function meter_is_no_data(bits, value_type) {
  return value_type === C.METER_VALUE_F32 && Number.isNaN(meter_value(bits, value_type));
}
/** How many pairs fit one frame for this mask, both lists together (§20). */
export function meters_pair_limit(streams_mask) {
  const lists = (streams_mask & C.STREAM_EFFECTIVE ? 1 : 0) + (streams_mask & C.STREAM_BLOCK_METERS ? 1 : 0);
  const levels = (streams_mask & C.STREAM_LEVELS) !== 0;
  if (lists === 0) return 0;
  if (lists === 2) return levels ? C.METERS_MAX_PAIRS_LEVELS_TWO_LISTS : C.METERS_MAX_PAIRS_TWO_LISTS;
  return levels ? C.METERS_MAX_PAIRS_LEVELS_ONE_LIST : C.METERS_MAX_PAIRS_ONE_LIST;
}
/** §20: differences are modulo 2^32; a new boot_id starts the counter over. */
export function counter_delta(now, old, new_boot_id, old_boot_id) {
  return (new_boot_id !== old_boot_id ? now : now - old) >>> 0;
}

// ---- §15 ACK, §23 LOG and EVENT ----------------------------------------------

export class AckFrame extends Message {
  get ok() { return this.result === AckResult.OK; }
}
export function decode_ack(payload) {
  const c = header(payload, 2, "ACK");
  const seq = c.u8("seq");
  const result_code = c.u8("result");
  let actual_rate_hz = null;
  for (const [tag, value] of tlv_run(c, "ACK", ACK_TAGS)) {
    if (tag === C.TLV_ACTUAL_RATE_HZ) actual_rate_hz = need_len(value, 1, 1, "ACK.ACTUAL_RATE_HZ")[0];
  }
  return new AckFrame({ seq, result: result_code <= ACK_MAX ? result_code : AckResult.FAILED, result_code, actual_rate_hz });
}

export class LogFrame extends Message {
  get level_name() { return LOG_LEVEL_NAMES[this.level]; }
}
export function decode_log(payload) {
  const c = header(payload, 1, "LOG");
  const level = c.u8("level");
  if (!LOG_LEVEL_NAMES[level]) bad(`LOG: level ${level} is not 1 or 2`);
  let text = null;
  for (const [tag, value] of tlv_run(c, "LOG", LOG_TAGS)) if (tag === C.TLV_TEXT) text = text_of(value, "LOG.TEXT");
  if (text === null) bad("LOG: mandatory TLV 0x20 TEXT missing");
  return new LogFrame({ level, text });
}

const le = (value) => value.reduceRight((acc, byte) => acc * 256 + byte, 0);

export class EventFrame extends Message {
  get name() { return EVENT_NAMES[this.code] ?? `0x${this.code.toString(16).toUpperCase().padStart(2, "0")}`; }
  get is_known() { return this.code in EVENT_NAMES; }
  get resync_reason_name() { return this.resync_reason === null ? null : RESYNC_REASON_NAMES[this.resync_reason]; }
}
export function decode_event(payload) {
  const c = header(payload, 1, "EVENT");
  const code = c.u8("code");
  const raw_tlvs = tlv_run(c, "EVENT", EVENT_TAGS[code]);
  const f = {
    code, raw_tlvs, rate_hz: null, slot_bits: null, state_revision: null,
    resync_reason: null, preset_id: null, skipped: null,
  };
  for (const [tag, value] of raw_tlvs) {
    const exact = (n) => need_len(value, n, n, `EVENT 0x${code.toString(16)} TLV 0x${tag.toString(16)}`);
    if (code === C.EVT_FORMAT_CHANGED) {
      if (tag === C.TLV_RATE_HZ) f.rate_hz = le(exact(4));
      else if (tag === C.TLV_SLOT_BITS) f.slot_bits = le(exact(1));
    } else if (code === C.EVT_STATE_RESYNC) {
      if (tag === C.TLV_NAME) f.state_revision = le(exact(4));
      else if (tag === C.TLV_CORE_VERSION) {
        f.resync_reason = le(exact(1));
        if (!RESYNC_REASON_NAMES[f.resync_reason]) bad(`EVENT.STATE_RESYNC: reason ${f.resync_reason} not 1..3`);
      }
    } else if (code === C.EVT_PRESET_APPLIED) {
      if (tag === C.TLV_PRESET_ID) f.preset_id = exact(16);
      else if (tag === C.TLV_PRESET_SKIPPED) f.skipped = le(exact(2));
    }
  }
  return new EventFrame(f);
}

// ---- §13, §19: fingerprints --------------------------------------------------

export function fnv1a32(data) {
  let h = 0x811c9dc5;
  for (const byte of data) h = Math.imul(h ^ byte, 0x01000193);
  return h >>> 0;
}
/** §13: "slot._name" is a service parameter and stays out of the fingerprint. */
export function is_service_param(param_id) {
  const dot = param_id.indexOf(".");
  return dot >= 0 && param_id[dot + 1] === "_";
}
const fingerprint = (list) => fnv1a32(utf8_bytes(list.map((item) => `${item}\0`).join("")));
/** §13 over [[slot_name, [full_param_id, ...]], ...] in chain order. */
export function layout_fingerprint(chain) {
  return fingerprint(chain.flatMap(([slot, ids]) => [slot, ...ids.filter((id) => !is_service_param(id))]));
}
export const meters_fingerprint = (meter_ids) => fingerprint([...meter_ids]);

// ---- Requests: every argument is checked before a byte is built (§31) --------

const refuse = (message) => { throw new ArgumentError(message); };

function int_in(value, lo, hi, what) {
  if (!Number.isInteger(value)) refuse(`${what} must be an integer, got ${String(value)}`);
  if (value < lo || value > hi) refuse(`${what} must be ${lo}..${hi}, got ${value}`);
  return value;
}
function pack(size, method, value) {
  const out = new Uint8Array(size);
  new DataView(out.buffer)[method](0, value, true);
  return out;
}
const u8 = (v, what) => pack(1, "setUint8", int_in(v, 0, 0xff, what));
const i8 = (v, what) => pack(1, "setInt8", int_in(v, -0x80, 0x7f, what));
const u16 = (v, what) => pack(2, "setUint16", int_in(v, 0, 0xffff, what));
const i16 = (v, what) => pack(2, "setInt16", int_in(v, -0x8000, 0x7fff, what));
const u32 = (v, what) => pack(4, "setUint32", int_in(v, 0, 0xffffffff, what));
const flag = (v, what) => u8(int_in(v, 0, 1, what), what);
/** §10: NaN, infinity and anything beyond f32 are BAD_ARG. */
function f32(value, what) {
  if (typeof value !== "number" || !Number.isFinite(Math.fround(value))) refuse(`${what} must be a finite f32, got ${String(value)}`);
  return pack(4, "setFloat32", value);
}

function join(...parts) {
  const out = new Uint8Array(parts.reduce((n, part) => n + part.length, 0));
  let at = 0;
  for (const part of parts) {
    out.set(part, at);
    at += part.length;
  }
  return out;
}
const EMPTY = () => new Uint8Array(0);

function utf8_bytes(value) {
  // TextEncoder would silently replace a lone surrogate; Python refuses it.
  if (/\p{Surrogate}/u.test(value)) refuse("text has a lone surrogate");
  return new TextEncoder().encode(value);
}
/** u8 length + UTF-8 of 1..limit bytes. */
function named(value, what, limit) {
  if (typeof value !== "string") refuse(`${what} must be a string`);
  const raw = utf8_bytes(value);
  if (raw.length < 1 || raw.length > limit) refuse(`${what} is ${raw.length} bytes, must be 1..${limit}`);
  return join([raw.length], raw);
}
function bytes_of(value, lo, hi, what) {
  if (!(value instanceof Uint8Array)) refuse(`${what} must be a Uint8Array`);
  if (value.length < lo || value.length > hi) refuse(`${what} is ${value.length} bytes, must be ${lo}..${hi}`);
  return value;
}
const preset_id_of = (value) => bytes_of(value, C.PRESET_ID_SIZE, C.PRESET_ID_SIZE, "preset_id").slice();
/** §10: the one optional tail of a write command. */
const revision_tail = (revision) =>
  revision == null ? EMPTY() : join([C.TLV_EXPECTED_REVISION, 4], u32(revision, "expected_revision"));

const paged = (first_index = 0, max_count = 0) => join(u16(first_index, "first_index"), u16(max_count, "max_count"));
export const encode_get_block_desc = (first_index, max_count) => paged(first_index, max_count);
export const encode_get_meter_desc = (first_index, max_count) => paged(first_index, max_count);
export const encode_get_desc = (first_index, max_count) => paged(first_index, max_count);
export const encode_get_state = (first_index, max_count) => paged(first_index, max_count);
export const encode_get_preset_list = (first_index, max_count) => paged(first_index, max_count);

export const encode_ping = EMPTY;
export const encode_get_protocol_info = EMPTY;
export const encode_get_device_info = EMPTY;
export const encode_get_caps = EMPTY;
export const encode_get_load = EMPTY;
export const encode_bypass_read = EMPTY;
export const encode_volume_read = EMPTY;
export const encode_volume_owner_read = EMPTY;
export const encode_session_close = EMPTY;

export function encode_session_open(client_id, requested_role, name, version, client_capabilities = 0) {
  return join(
    bytes_of(client_id, C.SESSION_CLIENT_ID, C.SESSION_CLIENT_ID, "client_id"),
    u8(int_in(requested_role, C.ROLE_MIN, C.ROLE_MAX, "requested_role"), "requested_role"),
    named(name, "name", C.SESSION_NAME_MAX),
    named(version, "version", C.SESSION_VERSION_MAX),
    u32(client_capabilities, "client_capabilities"),
  );
}

export function encode_set_param_index(index, layout_fp, value, expected_revision = null) {
  return join([0], u16(index, "index"), u32(layout_fp, "layout_fp"), f32(value, "value"), revision_tail(expected_revision));
}
export function encode_set_param_id(param_id, value, expected_revision = null) {
  return join([1], named(param_id, "param_id", C.PARAM_ID_MAX), f32(value, "value"), revision_tail(expected_revision));
}
export function encode_set_block(slot, enabled, layout_fp, expected_revision = null) {
  return join(u16(slot, "slot"), flag(enabled, "enabled"), u32(layout_fp, "layout_fp"), revision_tail(expected_revision));
}
export const encode_bypass = (on, expected_revision = null) => join(flag(on, "on"), revision_tail(expected_revision));
/** §17: the level is not clamped here, an out-of-range one is a mistake of the caller. */
export function encode_volume(volume_cdb, mute, balance_db, expected_revision = null) {
  return join(i16(volume_cdb, "volume_cdb"), flag(mute, "mute"), i8(balance_db, "balance_db"), revision_tail(expected_revision));
}
export const encode_volume_owner = (owner) => u8(int_in(owner, C.OWNER_SHARED, C.OWNER_MAX, "owner"), "owner");

/** §18: the meters_fp + mask tail is present exactly when BLOCK_METERS is asked for. */
export function encode_subscribe(streams_mask, rate_hz, meters_fp = null, mask = null) {
  const head = join(u16(streams_mask, "streams_mask"), u8(int_in(rate_hz, 0, C.SUBSCRIBE_RATE_MAX_HZ, "rate_hz"), "rate_hz"));
  if (!(streams_mask & C.STREAM_BLOCK_METERS)) {
    if (meters_fp !== null || mask !== null) refuse("meters_fp/mask given without BLOCK_METERS");
    return head;
  }
  const raw = bytes_of(mask ?? EMPTY(), 1, C.SUBSCRIBE_MASK_MAX_LEN, "mask");
  return join(head, u32(meters_fp, "meters_fp"), [raw.length], raw);
}
export function encode_get_eq_curve(slot, n_points) {
  return join(u16(slot, "slot"), u8(int_in(n_points, 1, C.EQ_POINTS_MAX, "n_points"), "n_points"));
}

// ---- §26 presets -------------------------------------------------------------

export class PresetTransfer extends Message {}
export function decode_preset_transfer(payload) {
  const c = header(payload, 6, "PRESET_TRANSFER");
  const f = { transfer_id: c.u32("transfer_id"), max_chunk: c.u16("max_chunk") };
  if (f.max_chunk < 1 || f.max_chunk > C.PRESET_MAX_CHUNK) bad(`PRESET_TRANSFER: max_chunk ${f.max_chunk}`);
  return new PresetTransfer(f);
}

export class PresetEntry extends Message {}
export class PresetListFrame extends Message {}
export function decode_preset_list(payload) {
  const c = header(payload, C.PRESET_LIST_HEADER, "PRESET_LIST");
  const head = {
    first_index: c.u16("first_index"),
    count: c.u16("count"),
    left: c.u16("left"),
    max_size: c.u32("max_size"),
    max_presets: c.u16("max_presets"),
  };
  const presets = times(head.count, () =>
    new PresetEntry({ preset_id: c.take(C.PRESET_ID_SIZE, "preset_id"), name: c.text(1, C.PRESET_NAME_MAX, "name") }));
  return new PresetListFrame({ ...head, presets });
}

export class PresetDataFrame extends Message {
  get end_offset() { return this.offset + this.data.length; }
  get is_complete() { return this.offset === 0 && this.end_offset === this.total_size; }
}
export function decode_preset_data(payload) {
  const c = header(payload, C.PRESET_DATA_HEADER, "PRESET_DATA");
  const f = { preset_id: c.take(C.PRESET_ID_SIZE, "preset_id"), total_size: c.u32("total_size"), offset: c.u32("offset") };
  f.data = c.take(c.left, "data");
  if (f.offset + f.data.length > f.total_size) bad("PRESET_DATA: data runs past total_size");
  return new PresetDataFrame(f);
}

export class PresetContentRecord extends Message {
  constructor({ type, name = "", on = null, value = null }) {
    super({ type, name, on, value });
  }
}
export class PresetContentFrame extends Message {
  blocks() { return this.records.filter((r) => r.type === C.PRESET_REC_BLOCK); }
  params() { return this.records.filter((r) => r.type === C.PRESET_REC_PARAM); }
  checks() { return this.records.filter((r) => r.type === C.PRESET_REC_CHECK); }
  /** §26: null means "Coordinator off" on apply; the last record wins. */
  coord_switch() { return this.records.findLast((r) => r.type === C.PRESET_REC_COORD)?.on ?? null; }
}
/** §26: unknown record types are skipped, a known one must be exact. */
export function decode_preset_content(payload) {
  const c = new Cur(payload, "PRESET_CONTENT");
  const records = [];
  while (c.left > 0) {
    const type = c.u8("type");
    const body = c.take(c.u16("len"), "data");
    if (type < C.PRESET_REC_BLOCK || type > C.PRESET_REC_COORD) continue;
    const b = new Cur(body, `PRESET_CONTENT.record[${type}]`);
    const f = { type };
    if (type === C.PRESET_REC_BLOCK) f.name = b.text(1, C.PRESET_CONTENT_SLOT_NAME_MAX, "name");
    else if (type !== C.PRESET_REC_COORD) f.name = b.text(1, C.PRESET_CONTENT_ID_MAX, "id");
    if (type === C.PRESET_REC_PARAM) {
      f.value = b.f32("value");
      if (!Number.isFinite(f.value)) bad(`${b.where}: value is not finite`);
    } else if (type !== C.PRESET_REC_CHECK) {
      f.on = b.u8("on");
      if (f.on > 1) bad(`${b.where}: ${f.on} is not 0 or 1`);
    }
    if (b.left) bad(`${b.where}: ${b.left} trailing bytes`);
    records.push(new PresetContentRecord(f));
  }
  return new PresetContentFrame({ records });
}

export function encode_preset_content(content) {
  return join(...content.records.map(({ type, name, on, value }) => {
    let body;
    if (type === C.PRESET_REC_BLOCK) body = join(named(name, "slot name", C.PRESET_CONTENT_SLOT_NAME_MAX), flag(on, "on"));
    else if (type === C.PRESET_REC_PARAM) body = join(named(name, "id", C.PRESET_CONTENT_ID_MAX), f32(value, "value"));
    else if (type === C.PRESET_REC_CHECK) body = named(name, "id", C.PRESET_CONTENT_ID_MAX);
    else if (type === C.PRESET_REC_COORD) body = flag(on, "on");
    else refuse(`unknown preset record type ${type}`);
    return join([type], u16(body.length, "len"), body);
  }));
}

export function encode_preset_begin(preset_id, total_size, crc32, name, format_version = C.PRESET_FORMAT_VERSION) {
  if (format_version !== C.PRESET_FORMAT_VERSION) refuse(`format_version must be ${C.PRESET_FORMAT_VERSION}`);
  return join(
    preset_id_of(preset_id),
    u16(format_version, "format_version"),
    u32(total_size, "total_size"),
    u32(crc32, "crc32"),
    named(name, "name", C.PRESET_NAME_MAX),
  );
}
export function encode_preset_chunk(transfer_id, offset, data) {
  bytes_of(data, 1, C.PRESET_MAX_CHUNK, "data");
  return join(u32(transfer_id, "transfer_id"), u32(offset, "offset"), u16(data.length, "len"), data);
}
export const encode_preset_commit = (transfer_id, crc32) => join(u32(transfer_id, "transfer_id"), u32(crc32, "crc32"));
export const encode_get_preset = (preset_id, offset = 0) => join(preset_id_of(preset_id), u32(offset, "offset"));
export const encode_preset_apply = (preset_id, expected_revision = null) =>
  join(preset_id_of(preset_id), revision_tail(expected_revision));
export const encode_preset_delete = preset_id_of;

const CRC32_TABLE = Uint32Array.from({ length: 256 }, (_, n) => {
  for (let k = 0; k < 8; k++) n = n & 1 ? (n >>> 1) ^ 0xedb88320 : n >>> 1;
  return n;
});
/** Plain zlib CRC32: "123456789" gives 0xCBF43926. */
export function preset_crc32(data) {
  let crc = 0xffffffff;
  for (const byte of data) crc = CRC32_TABLE[(crc ^ byte) & 0xff] ^ (crc >>> 8);
  return (crc ^ 0xffffffff) >>> 0;
}

/** Module message type -> decoder. */
export const DECODERS = new Map([
  [C.MSG_PONG, decode_pong],
  [C.MSG_PROTOCOL_INFO, decode_protocol_info],
  [C.MSG_DEVICE_INFO, decode_device_info],
  [C.MSG_SESSION_INFO, decode_session_info],
  [C.MSG_CAPS, decode_caps],
  [C.MSG_BLOCK_DESC, decode_block_desc],
  [C.MSG_METER_DESC, decode_meter_desc],
  [C.MSG_DESC, decode_desc],
  [C.MSG_STATE, decode_state],
  [C.MSG_PARAM, decode_param],
  [C.MSG_BLOCK_EVENT, decode_block_event],
  [C.MSG_BYPASS_STATE, decode_bypass_state],
  [C.MSG_VOLUME_STATE, decode_volume_state],
  [C.MSG_LOAD, decode_load],
  [C.MSG_EQ_CURVE, decode_eq_curve],
  [C.MSG_METERS, decode_meters],
  [C.MSG_ACK, decode_ack],
  [C.MSG_LOG, decode_log],
  [C.MSG_EVENT, decode_event],
  [C.MSG_PRESET_LIST, decode_preset_list],
  [C.MSG_PRESET_DATA, decode_preset_data],
  [C.MSG_PRESET_TRANSFER, decode_preset_transfer],
]);
