// The same vectors the Python program is checked with (tests/golden, tests/presets_rc5.json).
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { test } from "node:test";
import * as P from "../proto_v1.js";
import * as rc from "../preset_rc5.js";

const ROOT = new URL("../../tests/", import.meta.url);
const json = (path) => JSON.parse(readFileSync(new URL(path, ROOT), "utf8")).vectors;
const unhex = (text = "") => Uint8Array.from(text.replaceAll(" ", "").match(/../g) ?? [], (x) => parseInt(x, 16));
const hex = (bytes) => Buffer.from(bytes).toString("hex");
const clean = (text) => text.toLowerCase().replaceAll(" ", "");

const ENCODERS = {
  PING: () => P.encode_ping(),
  GET_PROTOCOL_INFO: () => P.encode_get_protocol_info(),
  GET_DEVICE_INFO: () => P.encode_get_device_info(),
  GET_CAPS: () => P.encode_get_caps(),
  GET_BLOCK_DESC: (f) => P.encode_get_block_desc(f.first_index, f.max_count),
  GET_METER_DESC: (f) => P.encode_get_meter_desc(f.first_index, f.max_count),
  GET_DESC: (f) => P.encode_get_desc(f.first_index, f.max_count),
  GET_STATE: (f) => P.encode_get_state(f.first_index, f.max_count),
  GET_LOAD: () => P.encode_get_load(),
  GET_EQ_CURVE: (f) => P.encode_get_eq_curve(f.slot, f.n_points),
  SET_PARAM: (f) => f.by_id
    ? P.encode_set_param_id(f.id, f.value, f.expected_revision)
    : P.encode_set_param_index(f.index, f.layout_fp, f.value, f.expected_revision),
  SET_BLOCK: (f) => P.encode_set_block(f.slot, Number(f.enabled), f.layout_fp, f.expected_revision),
  BYPASS: (f) => (f.is_write ? P.encode_bypass(Number(f.on), f.expected_revision) : P.encode_bypass_read()),
  VOLUME_CMD: (f) => f.is_write
    ? P.encode_volume(f.volume_cdb, Number(f.mute), f.balance_db, f.expected_revision)
    : P.encode_volume_read(),
  SUBSCRIBE: (f) => P.encode_subscribe(f.streams_mask, f.rate_hz, f.meters_fp ?? null, f.mask == null ? null : unhex(f.mask)),
  SESSION_OPEN: (f) => P.encode_session_open(unhex(f.client_id), f.requested_role, f.name, f.version, f.client_capabilities),
  SESSION_CLOSE: () => P.encode_session_close(),
  VOLUME_OWNER: (f) => (f.is_write ? P.encode_volume_owner(f.owner) : P.encode_volume_owner_read()),
  PRESET_BEGIN: (f) => P.encode_preset_begin(unhex(f.preset_id), f.total_size, f.crc32, f.name, f.format_version),
  PRESET_CHUNK: (f) => P.encode_preset_chunk(f.transfer_id, f.offset, unhex(f.data)),
  PRESET_COMMIT: (f) => P.encode_preset_commit(f.transfer_id, f.crc32),
  PRESET_LIST_GET: (f) => P.encode_get_preset_list(f.first_index, f.max_count),
  PRESET_GET: (f) => P.encode_get_preset(unhex(f.preset_id), f.offset),
  PRESET_APPLY: (f) => P.encode_preset_apply(unhex(f.preset_id), f.expected_revision),
  PRESET_DELETE: (f) => P.encode_preset_delete(unhex(f.preset_id)),
};

// The Python pult has no code for these messages either.
const NOT_PORTED = new Set(`AUTO AUTO_STATE COORDINATOR COORD_STATE DIAGNOSTICS FORMAT GET_DIAGNOSTICS
  GET_SCOPE JR_I2S_FORMAT JR_LEVEL JR_SET_VOLUME JR_VOLUME RESET SCOPE
  STREAM`.split(/\s+/));

const id = new Uint8Array(16);
const REFUSED = {
  "params/set_param_nan": () => P.encode_set_param_index(1, 9810900, NaN),
  "params/set_param_inf": () => P.encode_set_param_id("tone.ls_gain", Infinity),
  "params/set_param_empty_id": () => P.encode_set_param_id("", 1),
  "blocks/set_block_enabled_2": () => P.encode_set_block(0, 2, 0),
  "live/bypass_value_2": () => P.encode_bypass(2),
  "live/volume_mute_2": () => P.encode_volume(0, 2, 0),
  "live/subscribe_mask_len_0": () => P.encode_subscribe(0x40, 20, 0x11223344, new Uint8Array(0)),
  "live/subscribe_mask_len_33": () => P.encode_subscribe(0x40, 20, 0x11223344, new Uint8Array(33)),
  "live/subscribe_no_tail": () => P.encode_subscribe(0x40, 20),
  "live/subscribe_extra": () => P.encode_subscribe(1, 20, 0, new Uint8Array(1)),
  "live/get_eq_curve_zero": () => P.encode_get_eq_curve(1, 0),
  "live/get_eq_curve_129": () => P.encode_get_eq_curve(1, 129),
  "control/session_open_role_0": () => P.encode_session_open(id, 0, "c", "1"),
  "control/session_open_role_4": () => P.encode_session_open(id, 4, "c", "1"),
  "control/session_open_no_name": () => P.encode_session_open(id, 1, "", "1"),
  "control/session_open_long_name": () => P.encode_session_open(id, 1, "n".repeat(32), "1"),
  "control/session_open_long_version": () => P.encode_session_open(id, 1, "c", "v".repeat(24)),
  "control/owner_3": () => P.encode_volume_owner(3),
  "presets/preset_begin_format_2": () => P.encode_preset_begin(id, 1, 0, "a", 2),
  "presets/preset_begin_no_name": () => P.encode_preset_begin(id, 1, 0, ""),
  "presets/preset_begin_long_name": () => P.encode_preset_begin(id, 1, 0, "n".repeat(32)),
  "presets/preset_chunk_empty": () => P.encode_preset_chunk(0, 0, new Uint8Array(0)),
  "presets/preset_get_short": () => P.encode_get_preset(new Uint8Array(15)),
};

const ALIASES = {
  PROTOCOL_INFO: { feature_bits: "protocol_feature_bits" },
  DEVICE_INFO: { serial: "serial_number" },
  EVENT: { reason: "resync_reason" },
  BLOCK_DESC: { slots: "records" },
  METER_DESC: { meters: "records", id: "meter_id" },
  DESC: { params: "records", id: "param_id", def: "default" },
};

function same(got, want, aliases, where) {
  if (got instanceof Uint8Array) return assert.equal(hex(got), clean(want), where);
  if (typeof want === "number" && typeof got === "number") {
    return assert.ok(Math.abs(got - want) <= Math.max(1e-6, 1e-6 * Math.abs(want)), `${where}: ${got}, expected ${want}`);
  }
  if (typeof want === "boolean" && typeof got === "number") return assert.equal(got, Number(want), where);
  if (Array.isArray(want)) {
    assert.equal(got.length, want.length, `${where}: length`);
    return want.forEach((item, i) => same(got[i], item, aliases, `${where}[${i}]`));
  }
  if (want && typeof want === "object") {
    for (const [key, value] of Object.entries(want)) {
      const target = key === "identity" ? got : got[aliases[key] ?? key];
      assert.notEqual(target, undefined, `${where}.${key}: no such field`);
      same(target, value, aliases, `${where}.${key}`);
    }
    return undefined;
  }
  return assert.equal(got, want, where);
}

const MSG_NAMES = Object.fromEntries(Object.entries(P).filter(([k]) => k.startsWith("MSG_")).map(([k, v]) => [k.slice(4), v]));

test("golden vectors v1.0", () => {
  const count = { vectors: 0, checked: 0, skipped: [] };
  for (const file of readdirSync(new URL("golden/", ROOT)).filter((f) => f.endsWith(".json")).sort()) {
    for (const v of json(`golden/${file}`)) {
      const where = `${file.replace(".json", "")}/${v.name}`;
      const payload = unhex(v.payload);
      const content = v.message === "PRESET_CONTENT";
      const decode = content ? P.decode_preset_content : P.DECODERS.get(MSG_NAMES[v.message]);
      count.vectors += 1;
      count.checked += 1;
      if (!content) assert.equal(hex(P.encode_frame(v.type, payload, { flags: v.flags, seq: v.seq })), clean(v.frame), `${where}: frame`);
      if (decode && !v.valid) assert.throws(() => decode(payload), P.ProtoDecodeError, where);
      else if (decode) {
        const got = decode(payload);
        same(got, v.fields ?? {}, ALIASES[v.message] ?? {}, where);
        if (content && v.canonical) assert.equal(hex(P.encode_preset_content(got)), clean(v.payload), where);
      } else if (ENCODERS[v.message] && v.canonical) assert.equal(hex(ENCODERS[v.message](v.fields ?? {})), clean(v.payload), where);
      else if (REFUSED[where]) assert.throws(REFUSED[where], P.ArgumentError, where);
      else {
        assert.ok(ENCODERS[v.message] || NOT_PORTED.has(v.message), `${where}: message ${v.message} has no code`);
        count.checked -= 1;
        count.skipped.push(where);
      }
    }
  }
  console.log(`vectors ${count.vectors}, checked ${count.checked}, skipped ${count.skipped.length}: ${count.skipped.join(", ")}`);
  assert.equal(count.vectors, 278);
});

test("preset vectors rc5", () => {
  const vectors = json("presets_rc5.json");
  for (const v of vectors) {
    const data = unhex(v.payload);
    assert.equal(hex(P.encode_frame(v.type, data, { flags: v.flags, seq: v.seq })), v.frame, v.name);
    const run = () => {
      if (v.type === 211) {
        const got = rc.metadata(data);
        for (const key of Object.keys(v.fields)) assert.deepEqual(got[key], v.fields[key], `${v.name}.${key}`);
      } else if (v.type === 137) assert.deepEqual(rc.event(data), v.fields, v.name);
      else if (v.message === "EXTENSION") rc.require(data.length >= 2);
      else {
        const op = v.type === 94 ? "save" : data[1] === 1 ? "rename" : "delete";
        rc.validate(op, data);
        if (v.valid && !("expected_revision" in v.fields)) {
          const f = v.fields;
          const bits = rc.STORAGE | rc.CAPTURE | rc.MANAGE | ("save_mode" in f ? rc.NOW : 0);
          const [type, built] = rc.command(bits, op, unhex(f.preset_id), unhex(f.request_id), f.name ?? "", f.save_mode ?? 0);
          assert.deepEqual([type, hex(built)], [v.type, hex(data)], v.name);
        }
      }
    };
    if (v.valid) run();
    else assert.throws(run, P.ArgumentError, v.name);
  }
  assert.equal(vectors.length, 42);
});

test("preset command follows the capability bits", () => {
  const [a, b] = [new Uint8Array(16).fill(97), new Uint8Array(16).fill(98)];
  const bits = rc.STORAGE | rc.CAPTURE;
  assert.deepEqual(rc.command(bits, "delete", a, b, "name", false), [0x57, a]);
  for (const [caps, op, now] of [[bits, "rename", false], [bits, "save", true], [rc.STORAGE, "save", false]]) {
    assert.throws(() => rc.command(caps, op, a, b, "name", now), P.ArgumentError);
  }
});

test("SLIP stream: noise, a broken CRC and byte-by-byte arrival", () => {
  const good = P.encode_frame(P.MSG_PONG, Uint8Array.of(1, 0, 5, 0xc0, 0xdb), { seq: 7 });
  const broken = good.slice();
  broken[2] ^= 1;
  const stream = Uint8Array.of(...new TextEncoder().encode("boot log\r\n"), ...good, ...broken, ...good);
  const decoder = new P.SlipDecoder();
  const frames = [];
  for (const byte of stream) frames.push(...decoder.feed_all(Uint8Array.of(byte)));
  assert.equal(frames.length, 2);
  assert.equal(decoder.frames_ok, 2);
  assert.ok(decoder.err_crc + decoder.err_len >= 2);
  assert.equal(P.decode_pong(frames[1].payload).fw_build, 0xdbc0);
});
