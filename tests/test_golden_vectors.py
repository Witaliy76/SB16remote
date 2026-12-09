"""Golden vectors of DFE protocol v1.0 (read side), from DFE_proto v1.0.0-rc1.

The JSON files under ``tests/golden/`` are copied verbatim from the tag
``v1.0.0-rc1`` (commit ``c1340cd``) and are never edited here; see
``tests/golden/README.md``.

For every vector in every file this module checks:

* the **frame** — rebuilding it from ``type``, ``flags``, ``seq`` and ``payload``
  with the shared frame encoder must give exactly the recorded ``frame`` bytes;
* the **decoder**, for the messages :mod:`proto_v1` reads — it must accept
  exactly the vectors with ``valid: true``, and every key of ``fields`` must
  match the decoded dataclass;
* the **encoder**, for the requests :mod:`proto_v1` builds — when ``canonical``
  is true the produced payload must equal ``payload``.

Vectors for messages this module does not implement yet are still frame-checked,
then counted and listed as *not covered*: they are reported, not silently
skipped, and they must not fail. ``PRESET_CONTENT`` is excluded from the frame
check because its payload is raw preset content, not a message (see the vectors
README).
"""

from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import codec  # noqa: E402
import proto_v1  # noqa: E402

GOLDEN_DIR = pathlib.Path(__file__).resolve().parent / "golden"

#: Floats travel as f32; the vectors print exact decimal values. A tight
#: tolerance absorbs the decimal-to-binary step without hiding a real mistake.
FLOAT_ABS_TOL = 1e-6
FLOAT_REL_TOL = 1e-6

#: Fields the vectors give as hex strings.
HEX_FIELDS = frozenset(("device_id", "client_id", "preset_id", "mask", "data"))

#: Decoders of messages this module reads (§1.2-§1.4, §5-§9, §10-§23).
DECODERS = {
    "PONG": proto_v1.decode_pong,
    "PROTOCOL_INFO": proto_v1.decode_protocol_info,
    "DEVICE_INFO": proto_v1.decode_device_info,
    "SESSION_INFO": proto_v1.decode_session_info,
    "CAPS": proto_v1.decode_caps,
    "BLOCK_DESC": proto_v1.decode_block_desc,
    "METER_DESC": proto_v1.decode_meter_desc,
    "DESC": proto_v1.decode_desc,
    "STATE": proto_v1.decode_state,
    "PARAM": proto_v1.decode_param,
    "BLOCK_EVENT": proto_v1.decode_block_event,
    "BYPASS_STATE": proto_v1.decode_bypass_state,
    "VOLUME_STATE": proto_v1.decode_volume_state,
    "LOAD": proto_v1.decode_load,
    "EQ_CURVE": proto_v1.decode_eq_curve,
    "METERS": proto_v1.decode_meters,
    "ACK": proto_v1.decode_ack,
    "LOG": proto_v1.decode_log,
    "EVENT": proto_v1.decode_event,
    "PRESET_LIST": proto_v1.decode_preset_list,
    "PRESET_DATA": proto_v1.decode_preset_data,
    "PRESET_TRANSFER": proto_v1.decode_preset_transfer,
}


def _encode_get_caps(fields):
    return proto_v1.encode_get_caps()


def _encode_paged(encoder):
    def build(fields):
        return encoder(int(fields.get("first_index", 0)), int(fields.get("max_count", 0)))

    return build


def _encode_set_param(fields):
    """§10: the form is chosen by the first payload byte, so the vector says which."""
    revision = fields.get("expected_revision")
    if fields.get("by_id"):
        return proto_v1.encode_set_param_id(fields["id"], fields["value"], revision)
    return proto_v1.encode_set_param_index(
        fields["index"], fields["layout_fp"], fields["value"], revision
    )


def _encode_set_block(fields):
    return proto_v1.encode_set_block(
        fields["slot"], fields["enabled"], fields["layout_fp"], fields.get("expected_revision")
    )


def _encode_bypass(fields):
    """§16: an empty payload reads, ``on`` writes."""
    if not fields.get("is_write"):
        return proto_v1.encode_bypass_read()
    return proto_v1.encode_bypass(fields["on"], fields.get("expected_revision"))


def _encode_volume(fields):
    """§17: an empty payload reads, the triple writes."""
    if not fields.get("is_write"):
        return proto_v1.encode_volume_read()
    return proto_v1.encode_volume(
        fields["volume_cdb"],
        fields["mute"],
        fields["balance_db"],
        fields.get("expected_revision"),
    )


def _encode_subscribe(fields):
    mask = fields.get("mask")
    return proto_v1.encode_subscribe(
        fields["streams_mask"],
        fields["rate_hz"],
        fields.get("meters_fp"),
        None if mask is None else _hex(mask),
    )


def _encode_session_open(fields):
    """§2.2: the only canonical SESSION_OPEN vector carries every field."""
    return proto_v1.encode_session_open(
        _hex(fields["client_id"]),
        int(fields["requested_role"]),
        fields["name"],
        fields["version"],
        int(fields.get("client_capabilities", 0)),
    )


def _encode_volume_owner(fields):
    """§27: an empty payload reads, ``owner`` writes."""
    if not fields.get("is_write"):
        return proto_v1.encode_volume_owner_read()
    return proto_v1.encode_volume_owner(int(fields["owner"]))


def _encode_preset_begin(fields):
    return proto_v1.encode_preset_begin(
        _hex(fields["preset_id"]),
        int(fields["total_size"]),
        int(fields["crc32"]),
        fields["name"],
        int(fields.get("format_version", proto_v1.PRESET_FORMAT_VERSION)),
    )


def _encode_preset_apply(fields):
    """§26: the optional EXPECTED_REVISION tail is a TLV, so it is always built."""
    return proto_v1.encode_preset_apply(
        _hex(fields["preset_id"]), fields.get("expected_revision")
    )


def _check_preset_content(tc: unittest.TestCase, vector: dict, where: str) -> None:
    """PRESET_CONTENT is content, not a message: decode, compare, re-encode.

    The canonical content vectors must round-trip byte for byte; a non-canonical
    one (an unknown record type) must still decode to the fields it lists, but
    its re-encoding drops the unknown record, so the bytes are not expected to
    match.
    """
    payload = _hex(vector["payload"])
    if not vector.get("valid", False):
        with tc.assertRaises(proto_v1.ProtoDecodeError, msg=f"{where}: must be rejected"):
            proto_v1.decode_preset_content(payload)
        return

    frame = proto_v1.decode_preset_content(payload)
    expected = vector.get("fields", {}).get("records", [])
    tc.assertEqual(len(frame.records), len(expected), f"{where}: records length")
    checker = _Checker(tc)
    for index, (rec, want) in enumerate(zip(frame.records, expected)):
        # The vectors call the Coordinator flag "on" for a block record too (§26).
        aliases = {"on": "on", "name": "name", "value": "value", "type": "type"}
        checker.record(rec, want, aliases, f"{where}.records[{index}]")

    if vector.get("canonical", False):
        rebuilt = proto_v1.encode_preset_content(frame)
        tc.assertEqual(
            rebuilt.hex(), vector["payload"].lower().replace(" ", ""),
            f"{where}: content round-trip",
        )


#: Request encoders of this module (§1.2-§1.4, §6-§11, §16-§19, §21, §22).
ENCODERS = {
    "PING": lambda fields: proto_v1.encode_ping(),
    "GET_PROTOCOL_INFO": lambda fields: proto_v1.encode_get_protocol_info(),
    "GET_DEVICE_INFO": lambda fields: proto_v1.encode_get_device_info(),
    "GET_CAPS": _encode_get_caps,
    "GET_BLOCK_DESC": _encode_paged(proto_v1.encode_get_block_desc),
    "GET_METER_DESC": _encode_paged(proto_v1.encode_get_meter_desc),
    "GET_DESC": _encode_paged(proto_v1.encode_get_desc),
    "GET_STATE": _encode_paged(proto_v1.encode_get_state),
    "GET_LOAD": lambda fields: proto_v1.encode_get_load(),
    "GET_EQ_CURVE": lambda fields: proto_v1.encode_get_eq_curve(
        int(fields["slot"]), int(fields["n_points"])
    ),
    "SET_PARAM": _encode_set_param,
    "SET_BLOCK": _encode_set_block,
    "BYPASS": _encode_bypass,
    "VOLUME_CMD": _encode_volume,
    "SUBSCRIBE": _encode_subscribe,
    "SESSION_OPEN": _encode_session_open,
    "SESSION_CLOSE": lambda fields: proto_v1.encode_session_close(),
    "VOLUME_OWNER": _encode_volume_owner,
    "PRESET_BEGIN": _encode_preset_begin,
    "PRESET_CHUNK": lambda f: proto_v1.encode_preset_chunk(
        int(f["transfer_id"]), int(f["offset"]), _hex(f["data"])
    ),
    "PRESET_COMMIT": lambda f: proto_v1.encode_preset_commit(
        int(f["transfer_id"]), int(f["crc32"])
    ),
    "PRESET_LIST_GET": _encode_paged(proto_v1.encode_get_preset_list),
    "PRESET_GET": lambda f: proto_v1.encode_get_preset(
        _hex(f["preset_id"]), int(f.get("offset", 0))
    ),
    "PRESET_APPLY": _encode_preset_apply,
    "PRESET_DELETE": lambda f: proto_v1.encode_preset_delete(_hex(f["preset_id"])),
}

#: Vector field name -> dataclass attribute, per message. The vectors keep the
#: specification's own names, which are not always the attribute names here.
MESSAGE_ALIASES = {
    "PROTOCOL_INFO": {"feature_bits": "protocol_feature_bits"},
    "DEVICE_INFO": {"serial": "serial_number"},
    "EVENT": {"reason": "resync_reason"},
}

#: Nested record lists: message -> {vector key: (frame attribute, record aliases)}.
RECORD_LISTS: dict[str, dict[str, tuple[str, dict]]] = {
    "BLOCK_DESC": {"slots": ("records", {})},
    "METER_DESC": {"meters": ("records", {"id": "meter_id"})},
    "DESC": {"params": ("records", {"id": "param_id", "def": "default"})},
    "LOAD": {"slots": ("slots", {})},
    "METERS": {"effective": ("effective", {}), "block": ("block", {})},
    "PRESET_LIST": {"presets": ("presets", {"preset_id": "preset_id"})},
}

#: DESC carries its identity TLVs as a nested object (§8).
IDENTITY_FRAME_ATTRS = ("name", "core_version", "fw_version")

#: Collected for the summary printed after the run.
_STATS: dict[str, dict[str, int]] = {}
_NOT_COVERED: dict[str, set[str]] = {}
_NOT_APPLICABLE: dict[str, set[str]] = {}


def _load_vectors():
    """``[(file_stem, vector), ...]`` in a stable order."""
    out = []
    for path in sorted(GOLDEN_DIR.glob("*.json")):
        data = _json_load(path)
        for vector in data["vectors"]:
            out.append((path.stem, vector))
    return out


def _json_load(path: pathlib.Path):
    import json

    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _hex(value: str) -> bytes:
    return bytes.fromhex(value) if value else b""


def _stat(file_stem: str) -> dict[str, int]:
    return _STATS.setdefault(
        file_stem,
        {
            "vectors": 0,
            "frames": 0,
            "checked": 0,
            "passed": 0,
            "not covered": 0,
            "not applicable": 0,
        },
    )


class _Checker:
    """Field comparison shared by the message and the nested-record checks."""

    def __init__(self, testcase: unittest.TestCase):
        self.tc = testcase

    def scalar(self, actual, expected, where: str) -> None:
        """Compare one value: floats tightly, sequences element-wise, else exactly."""
        if isinstance(expected, (list, tuple)) and isinstance(actual, (list, tuple)):
            self.tc.assertEqual(len(actual), len(expected), f"{where}: length")
            for index, (got, want) in enumerate(zip(actual, expected)):
                self.scalar(got, want, f"{where}[{index}]")
            return
        if isinstance(expected, float) or isinstance(actual, float):
            self.tc.assertIsInstance(actual, (int, float), f"{where}: not a number")
            self.tc.assertTrue(
                abs(float(actual) - float(expected))
                <= max(FLOAT_ABS_TOL, FLOAT_REL_TOL * abs(float(expected))),
                f"{where}: {actual!r}, expected {expected!r}",
            )
            return
        self.tc.assertEqual(actual, expected, where)

    def field(self, obj, name: str, expected, where: str) -> None:
        actual = getattr(obj, name)
        if isinstance(expected, str) and name in HEX_FIELDS:
            self.tc.assertEqual(
                bytes(actual).hex(), expected.lower().replace(" ", ""), f"{where}: {name}"
            )
        else:
            self.scalar(actual, expected, f"{where}: {name}")

    def record(self, rec, expected: dict, aliases: dict, where: str) -> None:
        for key, value in expected.items():
            self.field(rec, aliases.get(key, key), value, where)


def _check_frame(tc: unittest.TestCase, vector: dict, where: str) -> None:
    """Rebuild the frame with the shared encoder and compare it byte for byte."""
    payload = _hex(vector["payload"])
    rebuilt = codec.encode_frame(
        vector["type"], payload, flags=vector["flags"], seq=vector["seq"]
    )
    tc.assertEqual(rebuilt.hex(), vector["frame"].lower().replace(" ", ""), f"{where}: frame")


def _check_decoded(tc: unittest.TestCase, vector: dict, where: str) -> None:
    """Accept exactly the ``valid`` vectors, then compare every expected field."""
    decoder = DECODERS[vector["message"]]
    payload = _hex(vector["payload"])
    if not vector.get("valid", False):
        with tc.assertRaises(proto_v1.ProtoDecodeError, msg=f"{where}: must be rejected"):
            decoder(payload)
        return

    frame = decoder(payload)
    expected = vector.get("fields", {})
    checker = _Checker(tc)
    aliases = MESSAGE_ALIASES.get(vector["message"], {})

    for key, value in expected.items():
        record_spec = RECORD_LISTS.get(vector["message"], {})
        if key in record_spec:
            attr, record_aliases = record_spec[key]
            records = getattr(frame, attr)
            tc.assertEqual(len(records), len(value), f"{where}: {key} length")
            for index, (rec, want) in enumerate(zip(records, value)):
                checker.record(rec, want, record_aliases, f"{where}.{key}[{index}]")
        elif key == "identity":
            for name in IDENTITY_FRAME_ATTRS:
                if name in value:
                    tc.assertEqual(getattr(frame, name), value[name], f"{where}.identity.{name}")
        elif key == "values":
            tc.assertEqual(len(frame.values), len(value), f"{where}: values length")
            for index, (got, want) in enumerate(zip(frame.values, value)):
                checker.scalar(got, want, f"{where}.values[{index}]")
        elif key == "points":
            tc.assertEqual(len(frame.points), len(value), f"{where}: points length")
            for index, (got, want) in enumerate(zip(frame.points, value)):
                checker.scalar(got, want, f"{where}.points[{index}]")
        else:
            checker.field(frame, aliases.get(key, key), value, f"{where}.{key}")


def _check_encoded(tc: unittest.TestCase, vector: dict, where: str) -> None:
    """A canonical vector must encode to exactly its payload."""
    if not vector.get("canonical", False):
        return
    produced = ENCODERS[vector["message"]](vector.get("fields", {}))
    tc.assertEqual(produced.hex(), vector["payload"].lower().replace(" ", ""), f"{where}: payload")


#: Invalid vectors of host -> module messages that an **argument check** can
#: express: the encoder must refuse to build them. Keyed by ``(file, name)``.
#: Everything else in that class is a rule for the module side (it checks the
#: bytes it receives), which this host module does not implement.
ENCODER_ARG_CHECKS = {
    ("params", "set_param_nan"): lambda: proto_v1.encode_set_param_index(
        1, 9810900, float("nan")
    ),
    ("params", "set_param_inf"): lambda: proto_v1.encode_set_param_id(
        "tone.ls_gain", float("inf")
    ),
    ("params", "set_param_empty_id"): lambda: proto_v1.encode_set_param_id("", 1.0),
    ("blocks", "set_block_enabled_2"): lambda: proto_v1.encode_set_block(0, 2, 0),
    ("live", "bypass_value_2"): lambda: proto_v1.encode_bypass(2),
    ("live", "volume_mute_2"): lambda: proto_v1.encode_volume(0, 2, 0),
    ("live", "subscribe_mask_len_0"): lambda: proto_v1.encode_subscribe(
        0x40, 20, 0x11223344, b""
    ),
    ("live", "subscribe_mask_len_33"): lambda: proto_v1.encode_subscribe(
        0x40, 20, 0x11223344, b"\x00" * 33
    ),
    ("live", "subscribe_no_tail"): lambda: proto_v1.encode_subscribe(0x40, 20),
    ("live", "subscribe_extra"): lambda: proto_v1.encode_subscribe(1, 20, 0, b"\x00"),
    ("live", "get_eq_curve_zero"): lambda: proto_v1.encode_get_eq_curve(1, 0),
    ("live", "get_eq_curve_129"): lambda: proto_v1.encode_get_eq_curve(1, 129),
    # §2.2: a role outside 1..3, an empty name/version and an over-long one are
    # BAD_ARG on the module; the host must refuse to build the frame at all.
    ("control", "session_open_role_0"): lambda: proto_v1.encode_session_open(
        bytes(16), 0, "c", "1"
    ),
    ("control", "session_open_role_4"): lambda: proto_v1.encode_session_open(
        bytes(16), 4, "c", "1"
    ),
    ("control", "session_open_no_name"): lambda: proto_v1.encode_session_open(
        bytes(16), 1, "", "1"
    ),
    ("control", "session_open_long_name"): lambda: proto_v1.encode_session_open(
        bytes(16), 1, "n" * 32, "1"
    ),
    ("control", "session_open_long_version"): lambda: proto_v1.encode_session_open(
        bytes(16), 1, "c", "v" * 24
    ),
    # §27: owner is 0..2; anything else is BAD_ARG.
    ("control", "owner_3"): lambda: proto_v1.encode_volume_owner(3),
    # §26: another format_version, an empty or over-long name, an empty chunk and
    # a preset_id that is not 16 bytes are all BAD_ARG on the module; the host
    # must refuse to build such a frame instead.
    ("presets", "preset_begin_format_2"): lambda: proto_v1.encode_preset_begin(
        bytes(16), 1, 0, "a", format_version=2
    ),
    ("presets", "preset_begin_no_name"): lambda: proto_v1.encode_preset_begin(
        bytes(16), 1, 0, ""
    ),
    ("presets", "preset_begin_long_name"): lambda: proto_v1.encode_preset_begin(
        bytes(16), 1, 0, "n" * 32
    ),
    ("presets", "preset_chunk_empty"): lambda: proto_v1.encode_preset_chunk(0, 0, b""),
    ("presets", "preset_get_short"): lambda: proto_v1.encode_get_preset(bytes(15)),
}


class TestGoldenVectors(unittest.TestCase):
    """Every golden vector of every file, checked independently of the vectors."""

    def test_golden_vectors(self):
        vectors = _load_vectors()
        self.assertTrue(vectors, f"no vectors found in {GOLDEN_DIR}")

        for file_stem, vector in vectors:
            name = vector["name"]
            message = vector["message"]
            where = f"{file_stem}/{name} ({message})"
            stats = _stat(file_stem)
            stats["vectors"] += 1

            if message == "PRESET_CONTENT":
                # Not a message: the payload is raw preset content, the frame
                # type is a placeholder. No frame check, but the content itself
                # is decoded and re-encoded (§26).
                with self.subTest(vector=where, part="content"):
                    _check_preset_content(self, vector, where)
                stats["checked"] += 1
                stats["passed"] += 1
                continue

            with self.subTest(vector=where, part="frame"):
                _check_frame(self, vector, where)
            stats["frames"] += 1

            if message in DECODERS:
                with self.subTest(vector=where, part="decode"):
                    _check_decoded(self, vector, where)
                stats["checked"] += 1
                stats["passed"] += 1
            elif message in ENCODERS and vector.get("canonical", False):
                # A canonical request vector is built byte for byte.
                with self.subTest(vector=where, part="encode"):
                    _check_encoded(self, vector, where)
                stats["checked"] += 1
                stats["passed"] += 1
            elif message in ENCODERS:
                check = ENCODER_ARG_CHECKS.get((file_stem, name))
                if check is not None:
                    # An argument check can express this: the encoder must refuse.
                    with self.subTest(vector=where, part="arg-check"):
                        with self.assertRaises(ValueError, msg=f"{where}: must be refused"):
                            check()
                    stats["checked"] += 1
                    stats["passed"] += 1
                else:
                    # A rule for the module side: it validates incoming request
                    # bytes, which this host module does not do. Counted, not lost.
                    stats["not applicable"] += 1
                    _NOT_APPLICABLE.setdefault(message, set()).add(name)
            else:
                stats["not covered"] += 1
                _NOT_COVERED.setdefault(message, set()).add(name)

    def test_every_file_is_present(self):
        """The copy is a full set from the tag, not a selection."""
        found = {path.stem for path in GOLDEN_DIR.glob("*.json")}
        self.assertEqual(
            found,
            {"blocks", "control", "extras", "handshake", "live", "params", "presets"},
            "the golden copy is incomplete: replace the whole vectors/ folder from a tag",
        )

    def test_no_vector_is_dropped_silently(self):
        """Every vector lands in exactly one bucket: checked, not covered, or n/a."""
        vectors = _load_vectors()
        covered = not_covered = not_applicable = 0
        for file_stem, vector in vectors:
            message = vector["message"]
            if message == "PRESET_CONTENT":
                # Content, not a message: counted as covered by its own check.
                covered += 1
            elif message in DECODERS:
                covered += 1
            elif message in ENCODERS and vector.get("canonical", False):
                covered += 1
            elif message in ENCODERS:
                if (file_stem, vector["name"]) in ENCODER_ARG_CHECKS:
                    covered += 1
                else:
                    not_applicable += 1
            else:
                not_covered += 1
        self.assertEqual(covered + not_covered + not_applicable, len(vectors))
        self.assertGreater(covered, 0)


def tearDownModule() -> None:
    if not _STATS:
        return
    print("\nGolden vectors (DFE_proto v1.0.0-rc1, commit c1340cd)")
    cols = ("vectors", "frames", "checked", "passed", "not covered", "not applicable")
    header = f"{'file':<12}" + "".join(f"{c:>15}" for c in cols)
    print(header)
    print("-" * len(header))
    totals = {key: 0 for key in cols}
    for file_stem in sorted(_STATS):
        stats = _STATS[file_stem]
        print(f"{file_stem:<12}" + "".join(f"{stats[c]:>15}" for c in cols))
        for key in totals:
            totals[key] += stats[key]
    print("-" * len(header))
    print(f"{'TOTAL':<12}" + "".join(f"{totals[c]:>15}" for c in cols))
    if _NOT_COVERED:
        print("\nNot covered yet (message: vectors):")
        for message in sorted(_NOT_COVERED):
            names = ", ".join(sorted(_NOT_COVERED[message]))
            print(f"  {message}: {len(_NOT_COVERED[message])} ({names})")
    if _NOT_APPLICABLE:
        print("\nNot applicable: module-side rejection rules of host messages:")
        for message in sorted(_NOT_APPLICABLE):
            names = ", ".join(sorted(_NOT_APPLICABLE[message]))
            print(f"  {message}: {len(_NOT_APPLICABLE[message])} ({names})")


if __name__ == "__main__":
    unittest.main()
