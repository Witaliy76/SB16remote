// View-only pult: reads the module and answers the page like bridge.py does.
// It never sends a command that changes sound: the session asks for the Observer role.
import * as P from "./proto_v1.js";
import * as T from "./tables.js";

const REPLY_TIMEOUT = 0.5; // §4.2
const ATTEMPTS = 3; // one send and two repeats with the same seq
const BUSY_WAIT = 0.15;
const BUSY_LIMIT = 20;
const RETRY_AFTER = 1;
const METERS_STALE = 2;
const NO_REPLY = 3;
const LOAD_EVERY = 0.5;
const LOAD_STALE = 2;
const LOG_KEEP = 500;
const MAX_PAGES = 600;
const VIEW_HINT = "только чтение"; // this phrase is in the page dictionary

class Stale extends Error {} // the connection this work belonged to is gone
class Failed extends Error {} // the module did not answer as the protocol asks

const newer = (rev, than) => rev !== than && ((rev - than) >>> 0) < 0x80000000;
const has = (bits, bit) => (bits & bit) !== 0;

/** Python round(): a half goes to the even neighbour. */
export function round_even(x) {
  const r = Math.round(x);
  return Math.abs(x % 1) === 0.5 && r % 2 !== 0 ? r - 1 : r;
}

/** Python f"{x:.{digits}f}": toFixed() differs only on exact halves. */
export function fixed(x, digits) {
  const twice = x * 10 ** digits * 2;
  const half = Number.isInteger(x * 2 ** (digits + 1)) && Number.isInteger(twice) && twice % 2 !== 0;
  const text = half ? (round_even(twice / 2) / 10 ** digits).toFixed(digits) : x.toFixed(digits);
  return Number(text) === 0 ? text.replace("-", "") : text;
}

function decimals({ precision, step, min, max }) {
  if (precision !== null) return Math.max(0, Math.min(6, precision));
  if (step > 0) {
    const whole = (x) => Math.abs(x - round_even(x)) < 1e-9;
    if (whole(step)) return 0;
    return whole(step * 10) ? 1 : 2;
  }
  const span = Math.abs(max - min);
  return span >= 100 ? 0 : span >= 10 ? 1 : 2;
}

export function format_value(param, value) {
  if (value === null) return "—";
  if (param.type === 3) {
    const i = round_even(value);
    return param.enum_items[i] ?? String(i);
  }
  if (param.type === 2) return value >= 0.5 ? "вкл" : "выкл";
  return fixed(value, decimals(param));
}

function param_entry(param, value, is_protected) {
  const [label = "", unit = ""] = T.PARAM_LABELS[param.param_id] ?? [];
  const name = label || param.label;
  return {
    index: param.index,
    id: param.param_id,
    name: name || param.param_id,
    has_label: Boolean(name),
    unit: unit || param.unit,
    desc_label: param.label,
    desc_unit: param.unit,
    widget: param.ui_widget,
    ui_flags: param.ui_flags ?? 0,
    precision: param.precision,
    requires_restart: param.requires_restart,
    type: param.type,
    type_name: param.type_name,
    scale: param.scale,
    advanced: param.is_advanced,
    min: param.min,
    max: param.max,
    step: param.step,
    ...(param.param_id.startsWith("adaptive_eq.") && { default: param.default }),
    enum: [...param.enum_items],
    value,
    text: format_value(param, value),
    read_only: true,
    protected: is_protected,
  };
}

const slot_name = (id) => id.split(".", 1)[0];
const title_of = (slot) => T.SLOT_TITLES[slot] ?? slot;

function build_columns({ params, values }) {
  const slots = new Map(); // slot number -> its parameters
  for (const p of params) slots.set(p.slot, [...(slots.get(p.slot) ?? []), p]);
  const named = [...slots].map(([slot, list]) => ({ slot, list, name: slot_name(list[0].param_id) }));
  const place = ({ name }) => (T.CHAIN_ORDER.includes(name) ? T.CHAIN_ORDER.indexOf(name) : T.CHAIN_ORDER.length);
  named.sort((a, b) => place(a) - place(b));
  return named.map(({ slot, list, name }) => {
    const is_protected = T.PROTECTED_SLOTS.includes(name);
    const entries = list.map((p) => param_entry(p, values[p.index] ?? null, is_protected));
    const advanced_count = entries.filter((e) => e.advanced).length;
    return {
      slot,
      slot_name: name,
      title: title_of(name),
      known: T.CHAIN_ORDER.includes(name),
      params: entries,
      expected: Object.entries(T.PARAM_LABELS)
        .filter(([id]) => id.startsWith(`${name}.`))
        .map(([id, [label]]) => ({ id, name: label })),
      param_count: entries.length,
      advanced_count,
      default_count: entries.length - advanced_count,
      read_only: true,
      protected: is_protected,
    };
  });
}

const level = (cdb) => (cdb <= P.SILENCE_CDB ? null : cdb / 100);

/** §19 meter list and the clip counter of §20. */
class MeterBook {
  by_index = new Map();
  fp = null;
  clips_total = 0;
  #clip_base = null;

  load(records, fp) {
    this.by_index = new Map(records.map((r) => [r.index, r]));
    this.fp = fp;
    this.#clip_base = null;
  }

  missing(ids) {
    const present = new Set([...this.by_index.values()].map((r) => r.meter_id));
    return ids.filter((id) => !present.has(id));
  }

  /** §18 bitmap of the meters this page can draw. */
  mask() {
    const wanted = new Set([...T.PUBLISHED_METERS, ...T.CARD_METERS, ...T.ADAPTIVE_METERS, ...T.MONO_METERS]);
    const indexes = [...this.by_index.values()].filter((r) => wanted.has(r.meter_id)).map((r) => r.index);
    const mask = new Uint8Array(Math.floor(Math.max(0, ...indexes) / 8) + 1);
    for (const i of indexes) mask[i >> 3] |= 1 << (i & 7);
    return mask;
  }

  decode(frame) {
    const out = { mask: frame.streams_mask };
    if (frame.peak_l !== null) {
      out.out_peak_db = [level(frame.peak_l), level(frame.peak_r)];
      out.out_rms_db = [level(frame.rms_l), level(frame.rms_r)];
    }
    const block = {};
    for (const { index, bits } of frame.block) {
      const rec = this.by_index.get(index);
      if (!rec) continue;
      const value = P.meter_is_no_data(bits, rec.value_type) ? null : P.meter_value(bits, rec.value_type);
      block[rec.meter_id] = value;
      if (rec.meter_id !== "limiter.clips_total" || rec.value_type !== P.METER_VALUE_U32 || value === null) continue;
      if (this.#clip_base !== null) this.clips_total += (value - this.#clip_base) >>> 0;
      this.#clip_base = value;
    }
    if (Object.keys(block).length) Object.assign(out, { block, clips_total: this.clips_total });
    return out;
  }
}

function widgets_of({ block, clips_total }, quality) {
  if (!block) return null;
  const get = (id) => block[id] ?? null;
  const pick = (ids) => Object.fromEntries(ids.map((id) => [id, get(id)]));
  const any = (ids) => ids.some((id) => id in block);
  return {
    cards: pick(T.CARD_METERS),
    ...(any(T.ADAPTIVE_METERS) && { adaptive_eq: pick(T.ADAPTIVE_METERS) }),
    ...(any(T.MONO_METERS) && { mono: pick(T.MONO_METERS) }),
    agc2: Object.fromEntries(["gain_low_db", "gain_high_db", "gain_s_low_db", "gain_s_high_db"].map((k) => [k, get(`agc2.${k}`)])),
    multiband: {
      active_bands: T.QUALITY_BANDS[quality] ?? 6,
      bands: [1, 2, 3, 4, 5, 6].map((n) => {
        const [in_db, out_db, gr_db] = ["in", "out", "gr"].map((kind) => get(`multiband.${kind}_${n}_db`));
        const neutral = in_db !== null && out_db !== null && gr_db !== null && in_db <= -120 && out_db <= -120 && gr_db >= 0;
        return { in_db, out_db, gr_db, neutral };
      }),
    },
    limiter: { gr_db: get("limiter.gr_db"), clips_total, safety_clips_display: get("limiter.safety_clips") },
    lufs: { m: get("out.lufs_m"), s: get("out.lufs_s"), station: get("out.lufs_station"), station_valid: Boolean(get("out.station_valid")) },
  };
}

function load_view(frame, at) {
  const measured = frame.window_ms !== 0;
  const pct = ({ mean_cdeg, peak_cdeg }, ok = true) => ({
    mean_cdeg, peak_cdeg, mean_pct: ok ? mean_cdeg / 100 : null, peak_pct: ok ? peak_cdeg / 100 : null,
  });
  return {
    flags: frame.flags,
    ...pct(frame, measured),
    overload_count: frame.overload_count,
    window_ms: frame.window_ms,
    measured,
    has_slots: frame.has_slots,
    ...(frame.has_slots && { layout_fp: frame.layout_fp, slots: frame.slots.map((s) => ({ slot: s.slot, ...pct(s) })) }),
    at,
  };
}

function curve_view({ slot, f_min_hz, f_max_hz, points }, at) {
  if (!points.length || f_min_hz <= 0 || f_max_hz <= f_min_hz) return null;
  const x = (i) => (points.length === 1 ? 0.5 : i / (points.length - 1)); // points are log-spaced (§22)
  return {
    slot, f_min_hz, f_max_hz, count: points.length,
    points: [...points].map((cdeg, i) => ({ x: x(i), db: cdeg / 100, cdeg })),
    at, config_revision: 0,
  };
}

const empty_session = () => ({
  firmware: "", format: null, link: null, link_at: 0, model: null, blocks: null, meter_list: null,
  bypass: null, volume: null, meters: null, meters_at: 0, load: null, load_at: 0, load_available: false,
  eq: null, eq_available: false, peaks: null, meters_out: null,
});

export class Pult {
  #send;
  #now;
  #client_id;
  #decoder = new P.SlipDecoder();
  #seq = 0;
  #asked = null; // the one request without an answer yet
  #run = 0; // changes when the connection or the module starts over
  #open = false;
  #opened_at = 0;
  #last_frame_at = 0;
  #s = empty_session();
  #live = null; // values that arrive while the pages are being read
  #book = new MeterBook();
  #epoch = 0;
  #ready = false;
  #reread = false;
  #eq_dirty = false;
  #subscribed_at = 0;
  #load_at = 0;
  #heartbeat_at = 0;
  #working = false;
  #retry = null;
  #logs = [];
  #log_seq = 0;
  #link_status = "";
  #name;

  /**
   * @param {(bytes: Uint8Array) => void} send writes bytes to the module
   * @param {{now?: () => number, client_id?: Uint8Array, name?: string}} options time is in seconds
   */
  constructor(send, { now = () => performance.now() / 1000, client_id = new Uint8Array(16).fill(1), name = "WEB" } = {}) {
    this.#send = send;
    this.#now = now;
    this.#client_id = client_id;
    this.#name = name;
    this.api = this.#make_api();
  }

  // ---- connection -----------------------------------------------------------

  opened() {
    this.#decoder.reset_partial();
    this.#open = true;
    this.#opened_at = this.#now();
    this.#last_frame_at = 0;
    this.#log("LOG", "Связь открыта", "link");
    this.#restart();
  }

  closed(reason = "") {
    if (!this.#open) return;
    this.#open = false;
    this.#last_frame_at = 0;
    this.#drop_session();
    this.#log("WARN", reason ? `Связь закрыта: ${reason}` : "Связь закрыта", "link");
  }

  receive(bytes) {
    if (!this.#open) return;
    for (const frame of this.#decoder.feed_all(bytes)) {
      try {
        this.#on_frame(frame);
      } catch (error) {
        if (!(error instanceof P.ProtoDecodeError)) throw error; // damaged messages are dropped
      }
    }
  }

  #drop_session() {
    this.#run++;
    const asked = this.#asked;
    this.#asked = null;
    asked?.reject(new Stale());
    this.#s = empty_session();
    this.#book = new MeterBook();
    this.#live = null;
    this.#ready = this.#reread = this.#eq_dirty = this.#working = false;
    this.#heartbeat_at = 0;
  }

  #restart() {
    this.#drop_session();
    this.#work(async () => {
      await this.#handshake();
      await this.#read_all();
    });
  }

  /** One job at a time; a failed one starts the whole connection over. */
  async #work(job) {
    const run = this.#run;
    this.#working = true;
    try {
      await job();
    } catch (error) {
      if (error instanceof Stale || run !== this.#run) return;
      if (!(error instanceof Failed || error instanceof P.ProtoDecodeError)) throw error;
      this.#log("WARN", `Чтение модуля не удалось: ${error.message}`, "link");
      this.#drop_session();
      const again = this.#run;
      this.#retry = { at: this.#now() + RETRY_AFTER, run: again };
      return;
    }
    if (run === this.#run) this.#working = false;
  }

  /** Call about every 20 ms. */
  tick() {
    if (!this.#open) return;
    const now = this.#now();
    const a = this.#asked;
    if (a && now >= a.at) {
      if (a.tries >= ATTEMPTS) {
        this.#asked = null;
        a.reject(new Failed(`нет ответа на 0x${a.type.toString(16)}`));
      } else this.#transmit(a);
    }
    if (this.#retry && now >= this.#retry.at) {
      const { run } = this.#retry;
      this.#retry = null;
      if (run === this.#run) this.#restart();
    }
    if (this.#heartbeat_at && now >= this.#heartbeat_at) {
      this.#heartbeat_at = now + this.#s.link.heartbeat_s;
      this.#write(P.MSG_PING, P.encode_ping(), 0);
    }
    if (!this.#ready || this.#working) return;
    if (this.#reread) this.#work(() => this.#read_all());
    else if (now - Math.max(this.#s.meters_at, this.#subscribed_at) >= METERS_STALE) this.#work(() => this.#subscribe());
    else if (this.#eq_dirty) this.#work(() => this.#read_curve());
    else if (this.#s.load_available && now >= this.#load_at) this.#work(() => this.#read_load());
  }

  // ---- requests -------------------------------------------------------------

  #write(type, payload, flags, seq = null) {
    if (seq === null) {
      seq = this.#seq;
      this.#seq = (seq + 1) & 0xff;
    }
    this.#send(P.encode_frame(type, payload, { flags, seq }));
    return seq;
  }

  #transmit(a) {
    a.seq = this.#write(a.type, a.payload, P.FLAG_WANT_ACK, a.seq);
    a.tries++;
    a.at = this.#now() + REPLY_TIMEOUT;
  }

  /** Send and wait for `reply` (a message type) or, without it, for the OK answer. */
  #ask(type, payload, reply = null) {
    if (this.#asked) throw new Error("one request at a time");
    return new Promise((resolve, reject) => {
      this.#asked = { type, payload, reply, resolve, reject, seq: null, tries: 0, busy: 0, at: 0 };
      this.#transmit(this.#asked);
    });
  }

  #on_ack(payload) {
    const { seq, result } = P.decode_ack(payload);
    const a = this.#asked;
    if (!a || seq !== a.seq) return;
    if (result === P.AckResult.OK) {
      if (a.reply !== null) return; // the answer itself is still on its way
      this.#asked = null;
      a.resolve(null);
    } else if (result === P.AckResult.BUSY && a.busy++ < BUSY_LIMIT) {
      a.seq = null;
      a.tries = 0;
      a.at = this.#now() + BUSY_WAIT;
    } else {
      this.#asked = null;
      const error = new Failed(`ответ ${result} на 0x${a.type.toString(16)}`);
      error.result = result;
      a.reject(error);
    }
  }

  // ---- reading the module ---------------------------------------------------

  async #handshake() {
    const pong = P.decode_pong(await this.#ask(P.MSG_PING, P.encode_ping(), P.MSG_PONG));
    if (!pong.is_v1) throw new Failed("модуль не поддерживает DFE v1.0");
    this.#s.firmware = `${pong.fw_major}.${pong.fw_minor}.${pong.fw_build}`;
    const info = P.decode_protocol_info(await this.#ask(P.MSG_GET_PROTOCOL_INFO, P.encode_get_protocol_info(), P.MSG_PROTOCOL_INFO));
    if (!info.is_v1) throw new Failed(`версия протокола ${info.major}`);
    const device = P.decode_device_info(await this.#ask(P.MSG_GET_DEVICE_INFO, P.encode_get_device_info(), P.MSG_DEVICE_INFO));
    let session = null;
    if (has(info.feature_bits, P.PROTO_FEAT_SESSION)) {
      const hello = P.encode_session_open(this.#client_id, P.ROLE_OBSERVER, "DFE web", "0.1");
      try {
        session = P.decode_session_info(await this.#ask(P.MSG_SESSION_OPEN, hello, P.MSG_SESSION_INFO));
      } catch (error) {
        if (![P.AckResult.UNSUPPORTED, P.AckResult.FAILED].includes(error.result)) throw error;
      }
    }
    const now = this.#now();
    this.#s.link = {
      name: device.name, model: device.model, manufacturer: device.manufacturer, serial: device.serial_number,
      fw_version: device.fw_version, boot_id: device.boot_id, proto: `${info.major}.${info.minor}.${info.patch}`,
      max_payload: info.max_payload, max_inflight: info.max_inflight, session_id: (session ?? info).session_id,
      implicit_session: !session, role: session?.granted_role ?? P.ROLE_CONTROLLER, can_write: false,
      heartbeat_s: session?.heartbeat_s ?? 0, session_flags: session?.session_flags ?? 0,
    };
    this.#s.link_at = now;
    if (session?.has_heartbeat) this.#heartbeat_at = now + session.heartbeat_s;
    this.#log("LOG", `DFE v1.0: ${device.name}, fw ${device.fw_version}, только просмотр`, "link");
  }

  /** §3.2: read a paged list; `left` names the field with the number of records still to come. */
  async #pages(type, encode, reply, decode, left, total, take) {
    for (let next = 0, page = 0; ; page++) {
      const frame = decode(await this.#ask(type, encode(next, 0), reply));
      if (page > MAX_PAGES || frame.first_index !== next || (!frame.count && frame[left])
        || (total !== null && frame[left] !== total - next - frame.count)) throw new Failed("страницы списка не сходятся");
      take(frame);
      next += frame.count;
      if (!frame[left]) return;
    }
  }

  async #read_all() {
    this.#ready = this.#reread = false;
    const s = this.#s;
    const live = (this.#live = { params: new Map(), blocks: new Map(), revision: null });
    const caps = P.decode_caps(await this.#ask(P.MSG_GET_CAPS, P.encode_get_caps(), P.MSG_CAPS));
    const layout = (frame) => {
      if (frame.layout_fp !== caps.layout_fp) throw new Failed("список параметров изменился во время чтения");
      return frame;
    };
    const seen = (rev) => {
      if (live.revision === null || newer(rev, live.revision)) live.revision = rev;
    };
    // An event is not buried by an older page (§3.2).
    const fresh = (events, key, value, rev) => {
      const event = events.get(key);
      return event && !newer(rev, event.revision) ? event.value : value;
    };
    const can = (bit) => has(caps.feature_bits, bit);

    const params = [];
    await this.#pages(P.MSG_GET_DESC, P.encode_get_desc, P.MSG_DESC, P.decode_desc, "params_left", caps.param_count, (f) => params.push(...layout(f).records));
    if (params.some((p, i) => p.index !== i)) throw new Failed("номера параметров идут не подряд");
    const values = [];
    await this.#pages(P.MSG_GET_STATE, P.encode_get_state, P.MSG_STATE, P.decode_state, "params_left", caps.param_count, (f) => {
      seen(layout(f).state_revision);
      for (const v of f.values) values.push(fresh(live.params, values.length, v, f.state_revision));
    });
    let blocks = null;
    if (can(P.FEAT_BLOCK_DESC)) {
      blocks = { layout_fp: caps.layout_fp, revision: 0, records: [] };
      await this.#pages(P.MSG_GET_BLOCK_DESC, P.encode_get_block_desc, P.MSG_BLOCK_DESC, P.decode_block_desc, "slots_left", caps.slot_count, (f) => {
        seen(layout(f).state_revision);
        blocks.revision = f.state_revision;
        for (const r of f.records) blocks.records.push({ slot: r.slot, name: r.name, type_id: r.type_id, flags: fresh(live.blocks, r.slot, r.flags, f.state_revision) });
      });
    }
    for (const [i, { value }] of live.params) if (i in values) values[i] = value;
    for (const r of blocks?.records ?? []) r.flags = live.blocks.get(r.slot)?.value ?? r.flags;
    s.model = { caps, params, values, revision: live.revision, epoch: this.#epoch++ };
    s.model.columns = build_columns(s.model);
    s.model_at = this.#now();
    s.blocks = blocks;
    this.#live = null;

    if (can(P.FEAT_METER_DESC)) {
      const records = [];
      let fp = null;
      await this.#pages(P.MSG_GET_METER_DESC, P.encode_get_meter_desc, P.MSG_METER_DESC, P.decode_meter_desc, "meters_left", null, (f) => {
        if (fp !== null && fp !== f.meters_fp) throw new Failed("список индикаторов изменился во время чтения");
        fp = f.meters_fp;
        records.push(...f.records);
      });
      this.#book.load(records, fp);
      s.meter_list = {
        count: records.length, meters_fp: fp,
        missing: this.#book.missing(T.PUBLISHED_METERS),
        card_missing: this.#book.missing([...T.CARD_METERS, ...T.MONO_METERS]),
      };
    }
    if (can(P.FEAT_BYPASS_RW)) this.#on_bypass(await this.#ask(P.MSG_BYPASS, P.encode_bypass_read(), P.MSG_BYPASS_STATE));
    else s.bypass = { available: false };
    this.#on_volume(await this.#ask(P.MSG_VOLUME, P.encode_volume_read(), P.MSG_VOLUME_STATE));
    s.load_available = can(P.FEAT_LOAD);
    s.eq_available = can(P.FEAT_EQ_CURVE) && Boolean(this.#eq_slot());
    this.#eq_dirty = s.eq_available;
    await this.#subscribe();
    this.#ready = true;
    this.#log("LOG", `Прочитано параметров: ${params.length}`, "module");
  }

  async #subscribe() {
    const listed = this.#book.fp !== null;
    const payload = listed
      ? P.encode_subscribe(P.STREAM_LEVELS | P.STREAM_BLOCK_METERS, 20, this.#book.fp, this.#book.mask())
      : P.encode_subscribe(P.STREAM_LEVELS, 20);
    await this.#ask(P.MSG_SUBSCRIBE, payload);
    this.#subscribed_at = this.#now();
  }

  #eq_slot() {
    return this.#s.blocks?.records.find((r) => r.type_id === "dfe.eq") ?? null;
  }

  async #read_curve() {
    this.#eq_dirty = false;
    const { slot } = this.#eq_slot();
    const payload = await this.#ask(P.MSG_GET_EQ_CURVE, P.encode_get_eq_curve(slot, P.EQ_POINTS_MAX), P.MSG_EQ_CURVE);
    const curve = P.decode_eq_curve(payload);
    this.#s.eq = curve.slot === slot ? curve_view(curve, this.#now()) : null;
  }

  async #read_load() {
    this.#load_at = this.#now() + LOAD_EVERY;
    const payload = await this.#ask(P.MSG_GET_LOAD, P.encode_get_load(), P.MSG_LOAD);
    this.#s.load_at = this.#now();
    this.#s.load = load_view(P.decode_load(payload), this.#s.load_at);
  }

  // ---- messages -------------------------------------------------------------

  #on_frame({ type, flags, payload }) {
    this.#last_frame_at = this.#now();
    if (has(flags, P.FLAG_IS_ACK)) return this.#on_ack(payload);
    const a = this.#asked;
    if (a && a.reply === type) {
      this.#asked = null;
      return a.resolve(payload);
    }
    if (type === P.MSG_METERS) this.#on_meters(P.decode_meters(payload));
    else if (type === P.MSG_PARAM) this.#on_param(P.decode_param(payload));
    else if (type === P.MSG_BLOCK_EVENT) this.#on_block(P.decode_block_event(payload));
    else if (type === P.MSG_VOLUME_STATE) this.#on_volume(payload);
    else if (type === P.MSG_BYPASS_STATE) this.#on_bypass(payload);
    else if (type === P.MSG_EVENT && payload[0] !== 0x4b) this.#on_event(P.decode_event(payload));
    else if (type === P.MSG_LOG) {
      const { level_name, text } = P.decode_log(payload);
      this.#log(level_name ?? "LOG", text, "module");
    }
  }

  #on_meters(frame) {
    const s = this.#s;
    s.meters = this.#book.decode(frame);
    s.meters_at = this.#now();
    const peaks = s.meters.out_peak_db ?? [null, null];
    const max = (a, b) => (a === null ? b : b === null ? a : Math.max(a, b));
    s.peaks = s.peaks ? [max(s.peaks[0], peaks[0]), max(s.peaks[1], peaks[1])] : peaks;
  }

  /** While the pages are being read an event waits in `#live`; afterwards it changes the model. */
  #keep(kind, key, value, revision) {
    const events = this.#live?.[kind];
    if (!events) return false;
    const old = events.get(key);
    if (!old || newer(revision, old.revision)) events.set(key, { value, revision });
    if (this.#live.revision === null || newer(revision, this.#live.revision)) this.#live.revision = revision;
    return true;
  }

  #on_param(ev) {
    if (this.#keep("params", ev.index, ev.value, ev.state_revision)) return;
    const m = this.#s.model;
    const param = m?.params[ev.index];
    if (!param || ev.layout_fp !== m.caps.layout_fp) return;
    if (param.param_id.startsWith("tone.") && m.values[ev.index] !== ev.value) this.#eq_dirty = this.#s.eq_available;
    m.values[ev.index] = ev.value;
    m.revision = ev.state_revision;
    const entry = m.columns.flatMap((c) => c.params).find((p) => p.index === ev.index);
    entry.value = ev.value;
    entry.text = format_value(param, ev.value);
  }

  #on_block(ev) {
    if (this.#keep("blocks", ev.slot, ev.flags, ev.state_revision)) return;
    const { blocks, model } = this.#s;
    const rec = blocks?.records.find((r) => r.slot === ev.slot);
    if (!rec || ev.layout_fp !== blocks.layout_fp) return;
    rec.flags = ev.flags;
    blocks.revision = model.revision = ev.state_revision;
    this.#eq_dirty = this.#s.eq_available;
    this.#log("LOG", `${title_of(rec.name)}: ${ev.is_enabled ? "включён" : "выключен"}`, "module");
  }

  #on_volume(payload) {
    const { volume_cdb, mute, balance_db } = P.decode_volume_state(payload);
    this.#s.volume = { volume_cdb, mute: mute ? 1 : 0, balance_db };
  }

  #on_bypass(payload) {
    const { on, transitioning, state_revision, origin_session_id } = P.decode_bypass_state(payload);
    this.#s.bypass = { available: true, on, transitioning, state_revision, origin_session_id };
  }

  #on_event(ev) {
    if (ev.code === P.EVT_BOOTED) {
      this.#log("LOG", "Модуль перезагрузился", "module");
      this.#restart();
    } else if (ev.code === P.EVT_STATE_RESYNC) {
      this.#reread = true; // tick() reads the model again after the current job
    } else if (ev.code === P.EVT_FORMAT_CHANGED) {
      this.#s.format = { rate_hz: ev.rate_hz, slot_bits: ev.slot_bits };
      this.#log("LOG", `Частота: ${ev.rate_hz / 1000} кГц, ${ev.slot_bits} бит`, "sound");
    } else this.#log("EVENT", ev.name, "module");
  }

  #log(level_name, text, cat) {
    const ts = new Date().toTimeString().slice(0, 8);
    this.#logs.push({ seq: ++this.#log_seq, ts, level: level_name, text, raw: null, cat });
    if (this.#logs.length > LOG_KEEP) this.#logs.shift();
  }

  // ---- what the page asks ---------------------------------------------------

  #status(now) {
    if (!this.#open) return "offline";
    if (this.#last_frame_at) return now - this.#last_frame_at >= NO_REPLY ? "no_reply" : "online";
    return now - this.#opened_at >= NO_REPLY ? "no_reply" : "waiting";
  }

  #block_live() {
    const { blocks } = this.#s;
    if (!blocks) return null;
    const by_name = {};
    for (const { slot, name, flags } of blocks.records) {
      const present = has(flags, P.SLOT_FLAG_PRESENT);
      const enabled = has(flags, P.SLOT_FLAG_ENABLED);
      const auto_off = has(flags, P.SLOT_FLAG_AUTO_OFF);
      by_name[name] = {
        slot, is_block: has(flags, P.SLOT_FLAG_IS_BLOCK), present, enabled, can_disable: false, auto_off,
        persisted: has(flags, P.SLOT_FLAG_PERSISTED), effective: present && enabled && !auto_off,
        pending: null, status: "live", error: "", error_text: "",
      };
    }
    return { layout_fp: blocks.layout_fp, revision: blocks.revision, by_name };
  }

  #param_live() {
    const { model: m, link } = this.#s;
    if (!m) return null;
    const by_id = {};
    for (const p of m.params) {
      const value = m.values[p.index];
      by_id[p.param_id] = {
        value, text: format_value(p, value), pending: null, status: "live", generation: null,
        error: "", error_text: "", epoch: m.epoch, session_id: link.session_id,
      };
    }
    return { epoch: m.epoch, revision: m.revision, layout_fp: m.caps.layout_fp, by_id };
  }

  #volume_ui() {
    const v = this.#s.volume;
    const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x));
    return {
      locked: true,
      hint: VIEW_HINT,
      volume_cdb: v?.volume_cdb ?? null,
      mute: v?.mute ?? null,
      balance_db: v?.balance_db ?? null,
      readout: v ? `${fixed(v.volume_cdb / 100, 1)} dB` : "—",
      fader_cdb: v && clamp(v.volume_cdb, -6000, 0),
      balance_thumb: v && clamp(v.balance_db, -12, 12),
      has_intent: false, gesture: false, intent_gen: 0, user_seq: 0,
    };
  }

  #model_summary() {
    const { caps, params, epoch, revision, columns } = this.#s.model;
    return {
      proto: caps.dsp_proto_version, layout_fp: caps.layout_fp, param_count: params.length, slot_count: caps.slot_count,
      feature_bits: caps.feature_bits, name: caps.name, core_version: caps.core_version, fw_version: caps.fw_version,
      epoch, columns: columns.length, state_revision: revision,
    };
  }

  #get_state() {
    const s = this.#s;
    const now = this.#now();
    const link_status = this.#status(now);
    if (link_status === "no_reply" && this.#link_status !== "no_reply") this.#log("WARN", "Модуль не отвечает", "link");
    this.#link_status = link_status;
    const fresh_load = s.load && now - s.load_at < LOAD_STALE ? s.load : null;
    const port = { device: this.#name, description: "Веб", is_esp32s3: true };
    const { frames_ok, err_crc, err_len, err_overlong, err_escape } = this.#decoder;
    return {
      demo: false, view_only: true,
      port_mode: "auto", port_manual: "", opened_port: this.#open ? this.#name : "", port_open: this.#open,
      port_opened_at: this.#opened_at, ports: [port],
      connected: link_status === "online", link_status, last_frame_at: this.#last_frame_at,
      firmware: s.firmware, format: s.format, link: s.link, link_at: s.link_at,
      meters: s.meters && now - s.meters_at < METERS_STALE ? s.meters : null, meters_at: s.meters_at,
      model: s.model && this.#model_summary(), model_at: s.model_at ?? 0, meter_list: s.meter_list,
      bypass: s.bypass, bypass_write: {},
      eq_curve: s.eq, eq_curve_at: s.eq?.at ?? 0, eq_curve_diag: { available: s.eq_available },
      eq_curve_status: s.eq ? (this.#eq_dirty ? "outdated" : "live") : s.eq_available ? "waiting" : "unavailable",
      load: fresh_load, load_at: s.load_at, load_diag: { available: s.load_available },
      load_status: s.load && !fresh_load ? "stale" : fresh_load?.measured ? "live" : s.load_available ? "waiting" : "unavailable",
      device_presets: this.#presets(),
      stats: { frames_ok, err_crc, err_len, err_overlong, err_escape, tx_dropped: 0 }, errors: [],
      console: { mode: "off", port: "", state: "off", message: "", auto_port: "", auto_reason: "", ports: [], baud: 115200, connected_port: "", lines: 0 },
      console_journal_now: "",
      spectrum_available: false, scope_pair_available: false, i2s: null,
      volume: s.volume, volume_ui: this.#volume_ui(), user_seq: 0,
      param_live: this.#param_live(), block_live: this.#block_live(),
      log_meta: { last_seq: this.#log_seq, dropped: 0, missed: 0, buffered: this.#logs.length },
    };
  }

  #presets() {
    return {
      status: "idle", error: null, items: [], max_presets: 0, max_size: 0, selected_id: "", preview: null,
      last_applied_id: "", apply_ack: false, apply_synced: false,
    };
  }

  #get_model(known = -1) {
    const { model, blocks } = this.#s;
    if (!model) return null;
    if (model.epoch === known) return { epoch: known, changed: false };
    const live = blocks && this.#block_live().by_name;
    for (const c of model.columns) {
      const b = live?.[c.slot_name];
      if (b) c.block = { enabled: b.enabled, can_disable: b.can_disable, pending: null, status: "live", error_text: "" };
    }
    const { columns: _count, state_revision: _rev, ...summary } = this.#model_summary();
    return structuredClone({ ...summary, changed: true, read_only: true, columns: model.columns });
  }

  #get_meters() {
    const s = this.#s;
    if (!s.meters || this.#now() - s.meters_at >= METERS_STALE) {
      s.peaks = s.meters_out = null;
      return null;
    }
    if (!s.peaks) return s.meters_out;
    const quality = s.model?.params.find((p) => p.param_id === "multiband.quality");
    const name = quality && ["eco", "normal", "hq"][round_even(s.model.values[quality.index])];
    const widgets = widgets_of(s.meters, name);
    s.meters_out = { out_peak_db: s.peaks, out_rms_db: s.meters.out_rms_db ?? null, ...(widgets && { widgets }) };
    s.peaks = null;
    return s.meters_out;
  }

  /** The same functions as the js_api of bridge.py; everything that writes is refused. */
  #make_api() {
    const api = {
      get_state: () => this.#get_state(),
      get_model: (epoch) => this.#get_model(epoch),
      get_meters: () => this.#get_meters(),
      get_logs: (after = 0) => ({
        lines: this.#logs.filter((l) => l.seq > after), last_seq: this.#log_seq, dropped: 0, missed: 0, buffered: this.#logs.length,
      }),
      clear_logs: () => {
        this.#logs = [];
        return { ok: true, last_seq: this.#log_seq, dropped: 0, missed: 0 };
      },
      get_device_presets: () => this.#presets(),
      refresh_ports: () => this.#get_state().ports,
      scope_pair: () => null,
      demo_scope_pair: () => null,
      spectrum_frame: () => null,
    };
    const refused = [
      "apply_device_preset", "apply_volume", "check_i2s_wires", "connect_console", "demo_action", "disconnect_console",
      "nudge_volume", "read_device_preset", "refresh_device_presets", "set_block", "set_bypass", "set_click_repair",
      "set_console_choice", "set_param", "set_port", "store_preset", "toggle_mute",
    ];
    for (const name of refused) api[name] = () => ({ ok: false, reason: "view_only", error: "view_only" });
    return api;
  }
}
