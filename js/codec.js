// SLIP + CRC-16/CCITT-FALSE frame layer. Port of codec.py (frame part only, no v0 messages).

export const END = 0xc0;
export const ESC = 0xdb;
export const ESC_END = 0xdc;
export const ESC_ESC = 0xdd;
export const MAX_PAYLOAD = 520;
export const MAX_FRAME_SIZE = 5 + MAX_PAYLOAD + 2; // header + payload + crc
export const FLAG_WANT_ACK = 0x01;
export const FLAG_IS_ACK = 0x02;

/** Damaged bytes from the module. Catch this one and drop the frame. */
export class ProtoDecodeError extends Error {
  constructor(message) {
    super(message);
    this.name = "ProtoDecodeError";
  }
}

/** A wrong argument from our own code (ValueError in Python). Never a wire problem. */
export class ArgumentError extends Error {
  constructor(message) {
    super(message);
    this.name = "ArgumentError";
  }
}

export function crc16(data) {
  let crc = 0xffff;
  for (const byte of data) {
    crc ^= byte << 8;
    for (let i = 0; i < 8; i++) crc = (crc & 0x8000 ? (crc << 1) ^ 0x1021 : crc << 1) & 0xffff;
  }
  return crc;
}

export function encode_frame(type, payload = new Uint8Array(0), { flags = 0, seq = 0 } = {}) {
  const n = payload.length;
  if (n > MAX_PAYLOAD) throw new ArgumentError(`payload too large: ${n} > ${MAX_PAYLOAD}`);
  const body = new Uint8Array(5 + n + 2);
  body.set([type & 0xff, flags & 0xff, seq & 0xff, n & 0xff, n >> 8]);
  body.set(payload, 5);
  const crc = crc16(body.subarray(0, 5 + n));
  body[5 + n] = crc & 0xff;
  body[6 + n] = crc >> 8;
  const out = [END];
  for (const byte of body) {
    if (byte === END) out.push(ESC, ESC_END);
    else if (byte === ESC) out.push(ESC, ESC_ESC);
    else out.push(byte);
  }
  out.push(END);
  return Uint8Array.from(out);
}

/** Byte-at-a-time SLIP + CRC decoder, same states and counters as codec.SlipDecoder. */
export class SlipDecoder {
  #buf = new Uint8Array(MAX_FRAME_SIZE);
  #len = 0;
  #esc = false;
  #dropping = false;
  frames_ok = 0;
  err_crc = 0;
  err_len = 0;
  err_overlong = 0;
  err_escape = 0;

  /** Forget an incomplete frame on reconnect; the counters stay. */
  reset_partial() {
    this.#len = 0;
    this.#esc = false;
    this.#dropping = false;
  }

  /** @returns {{type:number, flags:number, seq:number, payload:Uint8Array}|null} */
  feed(byte) {
    if (byte === END) return this.#finish();
    if (this.#dropping) return null;
    if (this.#esc) {
      this.#esc = false;
      if (byte === ESC_END) byte = END;
      else if (byte === ESC_ESC) byte = ESC;
      else return this.#drop("err_escape");
    } else if (byte === ESC) {
      this.#esc = true;
      return null;
    }
    if (this.#len >= MAX_FRAME_SIZE) return this.#drop("err_overlong");
    this.#buf[this.#len++] = byte;
    return null;
  }

  /** All frames completed by this piece of the stream. */
  feed_all(bytes) {
    const out = [];
    for (const byte of bytes) {
      const frame = this.feed(byte);
      if (frame) out.push(frame);
    }
    return out;
  }

  #drop(counter) {
    this.#dropping = true;
    this.#len = 0;
    this[counter]++;
    return null;
  }

  #finish() {
    const n = this.#len;
    const dropping = this.#dropping;
    const dangling = this.#esc;
    this.reset_partial();
    if (dropping) return null;
    if (dangling) {
      this.err_escape++;
      return null;
    }
    if (!n) return null;
    const b = this.#buf;
    const length = n < 7 ? 0 : b[3] | (b[4] << 8);
    if (n < 7 || length > MAX_PAYLOAD || n !== 5 + length + 2) {
      this.err_len++;
      return null;
    }
    if (crc16(b.subarray(0, 5 + length)) !== (b[5 + length] | (b[6 + length] << 8))) {
      this.err_crc++;
      return null;
    }
    this.frames_ok++;
    return { type: b[0], flags: b[1], seq: b[2], payload: b.slice(5, 5 + length) };
  }
}
