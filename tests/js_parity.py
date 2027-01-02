"""The JavaScript port must read every message exactly like the Python pult does.

Run: ``python3 tests/js_parity.py [cases per vector]`` (needs Node.js 20+).
Not a ``test_*`` module on purpose: the Windows checks have no Node.js.

Inputs: all golden payloads, the same payloads damaged at random (fixed seed),
the recorded demo session and a noisy SLIP stream. Compared: accepted or
rejected, every field, every property, all shared constants.
"""
import dataclasses
import json
import math
import random
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import codec  # noqa: E402
import preset_rc5 as rc  # noqa: E402
import proto_v1 as p1  # noqa: E402
from test_golden_vectors import DECODERS, _hex, _load_vectors  # noqa: E402


def plain(v):
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return "nan" if math.isnan(v) else "n" + struct.pack(">d", v).hex()
    if isinstance(v, str):
        return "s" + v
    if isinstance(v, (bytes, bytearray)):
        return "b" + bytes(v).hex()
    if isinstance(v, (list, tuple)):
        return [plain(x) for x in v]
    if isinstance(v, dict):
        return {str(k): plain(x) for k, x in v.items()}
    out = {f.name: plain(getattr(v, f.name)) for f in dataclasses.fields(v)}
    for cls in type(v).__mro__:
        out.update({k: plain(getattr(v, k)) for k, d in vars(cls).items() if isinstance(d, property)})
    for name in ("levels_db", "coord_switch"):
        if callable(getattr(v, name, None)):
            out[name] = plain(getattr(v, name)())
    return out


def attempt(fn, data, errors):
    try:
        return plain(fn(data))
    except errors:
        return "REJECTED"


def damage(rng, data):
    """One to three typical injuries: cut, tail, bit, byte, removed or repeated piece."""
    b = bytearray(data)
    for _ in range(rng.randint(1, 3)):
        at = rng.randrange(len(b)) if b else 0
        kind = rng.randrange(7)
        if kind == 0:
            del b[at:]
        elif kind == 1:
            b += rng.randbytes(rng.randint(1, 6))
        elif kind == 2 and b:
            b[at] ^= 1 << rng.randrange(8)
        elif kind == 3 and b:
            b[at] = rng.choice((0, 1, 2, 3, 127, 128, 255, rng.randrange(256)))
        elif kind == 4:
            del b[at : at + rng.randint(1, 4)]
        elif kind == 5:
            b[at:at] = b[at : at + rng.randint(1, 8)]
        elif kind == 6 and len(b) >= 4:
            at = rng.randrange(len(b) - 3)
            b[at : at + 4] = struct.pack("<f", rng.choice((math.nan, math.inf, -math.inf, -0.0, 1e-40)))
    return bytes(b)


def main():
    per_vector = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    rng = random.Random(20270102)
    by_type = {getattr(p1, "MSG_" + name): fn.__name__ for name, fn in DECODERS.items()}
    by_message = {name: fn.__name__ for name, fn in DECODERS.items()}
    by_message["PRESET_CONTENT"] = "decode_preset_content"

    cases = []
    for _, v in _load_vectors():
        name = by_message.get(v["message"])
        if name:
            data = _hex(v["payload"])
            cases.append((name, data))
            cases += [(name, damage(rng, data)) for _ in range(per_vector)]

    rc5 = []
    for v in json.loads((ROOT / "tests/presets_rc5.json").read_text("utf-8"))["vectors"]:
        data = bytes.fromhex(v["payload"])
        kinds = {211: ["metadata"], 137: ["event"]}.get(v["type"], ["save", "rename", "delete"])
        for kind in kinds:
            rc5 += [(kind, data)] + [(kind, damage(rng, data)) for _ in range(per_vector)]

    session = json.loads((ROOT / "js/fixtures/demo_session.json").read_text("utf-8"))
    incoming = b"".join(bytes.fromhex(x[2]) for x in session["wire"] if x[1] == "module")
    decoder = codec.SlipDecoder()
    recorded = [f for f in map(decoder.feed, incoming) if f]
    live = [(by_type[f.type], f.payload) for f in recorded if f.type in by_type]
    cases += live

    # The same bytes with noise: every 400th byte or so is lost, changed or doubled.
    noisy = bytearray()
    for byte in incoming:
        luck = rng.randrange(1200)
        noisy += b"" if luck == 0 else bytes([rng.randrange(256)]) if luck == 1 else bytes([byte] * (2 if luck == 2 else 1))
    noisy += b"\xc0" + bytes(4000) + b"\xc0\xdb\x01\xc0\xdb\xc0" + codec.encode_frame(3, b"ok", seq=9)

    given = {"cases": [(n, d.hex()) for n, d in cases], "rc5": [(n, d.hex()) for n, d in rc5], "stream": noisy.hex()}
    run = subprocess.run(["node", str(ROOT / "js/tools/decode.mjs")], input=json.dumps(given), text=True,
                         capture_output=True, check=True, encoding="utf-8")
    got = json.loads(run.stdout)

    failures = []
    accepted = rejected = 0
    for (name, data), theirs in zip(cases, got["cases"], strict=True):
        ours = attempt(getattr(p1, name), data, p1.ProtoDecodeError)
        accepted += ours != "REJECTED"
        rejected += ours == "REJECTED"
        if ours != theirs:
            failures.append((name, data.hex(), ours, theirs))

    checks = {"metadata": rc.metadata, "event": rc.event}
    checks.update({op: lambda d, op=op: rc.validate(op, d) for op in ("save", "rename", "delete")})
    for (name, data), theirs in zip(rc5, got["rc5"], strict=True):
        ours = attempt(checks[name], data, (ValueError, IndexError))
        if ours != theirs:
            failures.append((name, data.hex(), ours, theirs))

    decoder = codec.SlipDecoder()
    frames = [[f.type, f.flags, f.seq, f.payload.hex()] for f in map(decoder.feed, noisy) if f]
    counters = [decoder.frames_ok, decoder.err_crc, decoder.err_len, decoder.err_overlong, decoder.err_escape]
    if got["slip"] != {"frames": frames, "counters": counters}:
        failures.append(("SLIP", "", counters, got["slip"]["counters"]))

    shared = 0
    for name, value in got["constants"].items():
        ours = getattr(p1, name, getattr(codec, name, None))
        shared += ours is not None
        if ours is None or ours != value:
            failures.append(("constant", name, ours, value))

    print(f"messages {len(cases)}: accepted {accepted}, rejected {rejected}; recorded live {len(live)}")
    print(f"rc5 payloads {len(rc5)}; noisy stream {len(noisy)} bytes, counters {counters}; constants {shared}")
    for failure in failures[:10]:
        print("DIFFERS", *failure, sep="\n  ")
    print(f"differences: {len(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
