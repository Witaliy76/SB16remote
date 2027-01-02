// SB16 preset extensions (DFE_proto fd77d89, sections 26.1-26.2). Port of preset_rc5.py.
// One error class for both directions, as in Python: an invalid payload throws ArgumentError.
import { ArgumentError } from "./codec.js";

export const STORAGE = 1 << 15;
export const CAPTURE = 1 << 24;
export const MANAGE = 1 << 26;
export const NOW = 1 << 27;

const hex = (bytes) => Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
const any = (bytes) => bytes.some((b) => b !== 0);
const u32 = (b, at) => (b[at] | (b[at + 1] << 8) | (b[at + 2] << 16) | (b[at + 3] << 24)) >>> 0;
const u16 = (b, at) => b[at] | (b[at + 1] << 8);

export function require(test) {
  if (!test) throw new ArgumentError("Invalid preset payload");
}

/** TLV run as a Map; a repeated tag or a cut value is damage. */
export function tags(data) {
  const fields = new Map();
  for (let at = 0; at < data.length; ) {
    require(data.length - at >= 2);
    const [key, size] = data.subarray(at, at + 2);
    require(!fields.has(key) && data.length - at >= size + 2);
    fields.set(key, data.slice(at + 2, at + 2 + size));
    at += 2 + size;
  }
  return fields;
}

export function status(operation, phase, result, token, pid) {
  require(operation >= 1 && operation <= 4 && phase >= 1 && phase <= 4 && any(token));
  require((phase === 4) === (result !== 0));
  return { operation, phase, result, request_id: hex(token), preset_id: hex(pid) };
}

export function event(data) {
  require(data[0] === 0x4b);
  const f = tags(data.subarray(1));
  for (const [tag, size] of [[54, 16], [64, 16], [65, 1], [66, 1], [67, 1]]) require(f.get(tag)?.length === size);
  return status(f.get(65)[0], f.get(66)[0], f.get(67)[0], f.get(64), f.get(54));
}

/** Slots, active preset and last operation from PRESET_LIST; {} when the module has none. */
export function metadata(data) {
  require(data.length >= 12);
  const first = u16(data, 0);
  let at = 12;
  for (let i = u16(data, 2); i > 0; i--) {
    require(data.length - at >= 17);
    const n = data[at + 16];
    require(n >= 1 && n <= 31 && data.length - at >= 17 + n);
    at += 17 + n;
  }
  const fields = tags(data.subarray(at));
  if (first || ![64, 65, 66, 67].some((tag) => fields.has(tag))) return {};
  for (const [tag, size] of [[64, 55], [65, 59], [66, 35], [67, 64]]) require(fields.get(tag)?.length === size);
  const [slots, active, last, committed] = [64, 65, 66, 67].map((tag) => fields.get(tag));
  require(slots[0] === 3 && committed[0] === 3);

  const users = {};
  for (let i = 1; i < slots.length; i += 18) {
    const number = slots[i];
    const pid = slots.subarray(i + 1, i + 17);
    const used = slots[i + 17];
    require(number >= 1 && number <= 3 && used <= 1 && !(number in users) && any(pid));
    users[number] = { id: hex(pid), populated: used === 1 };
  }
  require(new Set(Object.values(users).map((u) => u.id)).size === 3);
  const markers = {};
  for (let i = 1; i < committed.length; i += 21) {
    const number = committed[i];
    require(number in users && !(number in markers));
    markers[number] = { request_id: hex(committed.subarray(i + 1, i + 17)), crc: u32(committed, i + 17) };
  }
  const result = {
    first_index: first,
    left: u16(data, 4),
    max_size: u32(data, 6),
    max_presets: u16(data, 10),
    slots: [users[1], users[2], users[3]],
    committed: markers,
    last: any(last) ? status(last[0], last[1], last[2], last.subarray(3, 19), last.subarray(19)) : null,
  };
  ["active", "durable", "restored"].forEach((label, i) => {
    const kind = active[i * 17];
    const pid = active.subarray(i * 17 + 1, i * 17 + 17);
    require(kind <= 2 && (kind !== 0 || !any(pid)));
    result[label] = kind ? hex(pid) : null;
  });
  require(active[51] <= 2);
  return {
    ...result,
    dirty: active[51],
    pending_flags: active[52],
    restore_skipped: u16(active, 53),
    state_revision: u32(active, 55),
  };
}

const utf8 = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });

/** Check a SAVE_CURRENT (op "save") or MANAGE ("rename", "delete") payload. */
export function validate(op, data) {
  if (op !== "save") {
    require(data[0] === 2 && data[1] === (op === "rename" ? 1 : 2));
    data = data.subarray(2);
  }
  require(data.length >= 32 && any(data.subarray(16, 32)) && hex(data.subarray(0, 16)) !== hex(data.subarray(16, 32)));
  data = data.subarray(32);
  if (op !== "delete") {
    const n = data[0];
    require(data.length > 0 && n >= (op === "rename" ? 1 : 0) && n <= 31 && data.length > n);
    let name = null;
    try {
      name = utf8.decode(data.subarray(1, 1 + n));
    } catch {
      require(false);
    }
    require(!/[\x00-\x1f\x7f]/.test(name));
    data = data.subarray(1 + n);
  }
  for (const [tag, value] of tags(data)) {
    require((tag === 68 && value.length === 1 && value[0] <= 1) || (op === "save" && tag === 62 && value.length === 4));
  }
}

/** [message type, payload] for a save, rename or delete, by what the module can do. */
export function command(bits, op, pid, token, name, now) {
  require(bits & STORAGE && bits & CAPTURE && ["save", "rename", "delete"].includes(op));
  require(pid.length === 16 && token.length === 16 && (!now || bits & NOW));
  if (op === "delete" && !(bits & MANAGE)) {
    require(!now);
    return [0x57, pid];
  }
  require(op === "save" || bits & MANAGE);
  const out = op === "save" ? [] : [2, op === "rename" ? 1 : 2];
  out.push(...pid, ...token);
  if (op !== "delete") {
    require(!/\p{Surrogate}/u.test(name));
    const raw = new TextEncoder().encode(name);
    require(raw.length <= 31);
    out.push(raw.length, ...raw);
  }
  if (bits & NOW) out.push(68, 1, now ? 1 : 0);
  const data = Uint8Array.from(out);
  validate(op, data);
  return [op === "save" ? 0x5e : 0x5f, data];
}
