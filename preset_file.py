"""Loss-aware conversion between SB16 JSON and the existing preset codec."""
import json
import struct
from pathlib import Path

import proto_v1 as proto

FILE_LIMIT = 256 * 1024
ROOT = Path(__file__).resolve().parent / "ui" / "factory_presets"
SET = ("radio", "small_speaker", "drunken_scream")
SKIP = {"volume", "volume_db", "vol_db", "vol", "balance", "mute", "mute_on",
        "bypass", "global_bypass", "night", "night_on"}


def _reject(value):
    raise ValueError("Invalid number: " + value)


def _mapping(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate key: " + key)
        result[key] = value
    return result


def _bit(n):
    return type(n) is int and n in (0, 1)


def load(data):
    if len(data) > FILE_LIMIT:
        raise ValueError("256 KB")
    p = json.loads(data.decode("utf-8-sig"), parse_constant=_reject, object_pairs_hook=_mapping)
    if (not isinstance(p, dict) or p.get("format") != "sb16-preset"
            or type(p.get("version")) is not int or p["version"] != 1):
        raise ValueError("sb16-preset v1")
    name = p.get("name")
    if (not isinstance(name, str) or not name.strip() or len(name.encode()) > 31
            or any(ord(c) < 32 or ord(c) == 127 for c in name)):
        raise ValueError("name (1–31 UTF-8 bytes)")
    for field in ("blocks", "params"):
        if not isinstance(p.get(field), dict):
            raise ValueError(field)
    if not isinstance(p.get("checks", []), list):
        raise ValueError("checks")
    for key in [*p["blocks"], *p["params"], *p.get("checks", [])]:
        if not isinstance(key, str) or not key or not key.isprintable():
            raise ValueError("id")
    if "coordinator_on" in p and not _bit(p["coordinator_on"]):
        raise ValueError("coordinator_on")
    for key, value in p["blocks"].items():
        if not _bit(value):
            raise ValueError(key)
    for key, value in p["params"].items():
        if type(value) not in (int, float) or not -3.4028234663852886e38 <= value <= 3.4028234663852886e38:
            raise ValueError(key)
    if p["blocks"].get("clipper") and p["blocks"].get("prelimiter"):
        raise ValueError("cpu")
    return p


def read(path):
    with Path(path).open("rb") as stream:
        return load(stream.read(FILE_LIMIT + 1))


def to_content(p):
    record = proto.PresetContentRecord
    records = [record(proto.PRESET_REC_BLOCK, k, on=v) for k, v in p["blocks"].items()]
    records.extend(record(proto.PRESET_REC_PARAM, k, value=v) for k, v in p["params"].items())
    records.extend(record(proto.PRESET_REC_CHECK, k) for k in p.get("checks", []))
    if "coordinator_on" in p:
        records.append(record(proto.PRESET_REC_COORD, on=p["coordinator_on"]))
    return proto.encode_preset_content(proto.PresetContentFrame(tuple(records)))


def check(p, model, blocks=None, limit=8192):
    desc = {r.param_id: r for r in model.params}
    if blocks is None:
        blocks = {k.partition(".")[0] for k in desc}
    unknown, skipped = [], []
    def keep(key, known):
        if key.lower().split(".")[-1] in SKIP or key.lower().startswith("out.night_"):
            skipped.append(key)
        elif key not in known:
            unknown.append(key)
        else:
            return True
        return False

    clean = dict(p)
    clean["blocks"] = {k: v for k, v in p["blocks"].items() if keep(k, blocks)}
    clean["params"] = {k: v for k, v in p["params"].items() if keep(k, desc)}
    clean["checks"] = [k for k in p.get("checks", []) if keep(k, desc)]
    for key, value in clean["params"].items():
        d = desc[key]
        if not _float32(d.min) <= _float32(value) <= _float32(d.max):
            raise ValueError(key)
    body = to_content(clean)
    if not body or len(body) > limit:
        raise ValueError("size")
    return clean, unknown, skipped


def _float32(v):
    return struct.unpack("<f", struct.pack("<f", v))[0]


def _portable(v):
    # Seven digits normally suffice. Preserve exact float32 round trips otherwise.
    short = float(format(v, ".7g"))
    return short if _float32(short) == _float32(v) else float(format(v, ".9g"))


def from_summary(name, summary, fw):
    p = dict(format="sb16-preset", version=1, name=name, for_firmware=fw,
             blocks={r["name"]: int(r["on"]) for r in summary["blocks"]},
             params={r["id"]: _portable(r["value"]) for r in summary["params"]})
    if summary.get("checks"):
        p["checks"] = summary["checks"]
    if summary.get("coordinator_on") is not None:
        p["coordinator_on"] = int(summary["coordinator_on"])
    return p
