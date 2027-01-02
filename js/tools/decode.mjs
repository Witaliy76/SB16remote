// Helper of tests/js_parity.py: reads cases on stdin, prints what the JavaScript port makes of them.
import * as P from "../proto_v1.js";
import * as rc from "../preset_rc5.js";

const view = new DataView(new ArrayBuffer(8));
const unhex = (text) => Uint8Array.from(Buffer.from(text, "hex"));

/** Same shape as plain() in js_parity.py: numbers as f64 bits, bytes as hex, getters included. */
function plain(value) {
  if (value === null || value === undefined) return null;
  if (typeof value === "number") {
    if (Number.isNaN(value)) return "nan";
    view.setFloat64(0, value);
    return `n${view.getBigUint64(0).toString(16).padStart(16, "0")}`;
  }
  if (typeof value === "string") return `s${value}`;
  if (typeof value !== "object") return value;
  if (value instanceof Uint8Array) return `b${Buffer.from(value).toString("hex")}`;
  if (Array.isArray(value)) return value.map(plain);
  const out = Object.fromEntries(Object.entries(value).map(([k, v]) => [k, plain(v)]));
  for (let proto = Object.getPrototypeOf(value); proto && proto !== Object.prototype; proto = Object.getPrototypeOf(proto)) {
    for (const [name, d] of Object.entries(Object.getOwnPropertyDescriptors(proto))) if (d.get) out[name] = plain(value[name]);
  }
  for (const name of ["levels_db", "coord_switch"]) if (typeof value[name] === "function") out[name] = plain(value[name]());
  return out;
}

function attempt(run) {
  try {
    return plain(run());
  } catch (error) {
    if (error instanceof P.ProtoDecodeError || error instanceof P.ArgumentError) return "REJECTED";
    return `CRASH ${error.stack}`;
  }
}

const RC5 = {
  metadata: rc.metadata,
  event: rc.event,
  save: (data) => rc.validate("save", data),
  rename: (data) => rc.validate("rename", data),
  delete: (data) => rc.validate("delete", data),
};

let input = "";
for await (const chunk of process.stdin) input += chunk;
const { cases, rc5, stream } = JSON.parse(input);
const decoder = new P.SlipDecoder();
const frames = decoder.feed_all(unhex(stream)).map((f) => [f.type, f.flags, f.seq, Buffer.from(f.payload).toString("hex")]);
const { frames_ok, err_crc, err_len, err_overlong, err_escape } = decoder;
process.stdout.write(JSON.stringify({
  cases: cases.map(([name, payload]) => attempt(() => P[name](unhex(payload)))),
  rc5: rc5.map(([name, payload]) => attempt(() => RC5[name](unhex(payload)))),
  constants: Object.fromEntries(Object.entries(P).filter(([, v]) => typeof v === "number")),
  slip: { frames, counters: [frames_ok, err_crc, err_len, err_overlong, err_escape] },
}));
