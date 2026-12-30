"""Step 2-2: columns built from the v0.1 model, values read-only.

What is checked, and why each check is the right one:

* **label coverage** — every parameter of the demo chain has a label, and the
  test *reports* any that does not instead of silently passing. A gap is allowed
  (an unlabelled parameter still shows its id), so the assertion is "the list of
  gaps matches the expected list", not "there are no gaps";
* **model -> columns** — order (D-106), slot names from full ids, ADVANCED split,
  ENUM/BOOL rendering, and a parameter with no label keeping its id;
* **rebuild on model change** — a new epoch replaces the columns and no value
  from the old model survives;
* **v0 fallback** — no model means no `get_model` payload at all, so the page
  keeps the step-4a neutral layout;
* **read-only** — nothing in the code can build a SET_PARAM frame. That is
  checked structurally (message-type constants and the absence of any encoder),
  since "we never call it" is weaker than "it does not exist".

No test opens a COM port: the demo module is in-process.
"""

import ast
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import codec  # noqa: E402
import demo_chain  # noqa: E402
import labels  # noqa: E402
import ui_model  # noqa: E402


ROOT = pathlib.Path(__file__).resolve().parents[1]


def _model():
    """A stand-in for model_session.Model with the demo chain's own defaults."""
    import model_session as ms

    params = demo_chain.build_params()
    caps = codec.Caps(
        dsp_proto_version=1,
        layout_fp=demo_chain.layout_fingerprint(params),
        param_count=len(params),
        slot_count=len(demo_chain.CHAIN),
        feature_bits=codec.FEAT_STATE,
        max_rate_hz=48000,
        slot_bits_mask=3,
        name="DEMO",
        core_version="0.0.0",
        fw_version="0.1.1",
    )
    values = tuple(p.default for p in params)
    return ms.Model(caps=caps, params=tuple(params), values=values, epoch=1)


def _params(model):
    for col in ui_model.build_columns(model):
        for p in col["params"]:
            yield p


class TestLabelCoverage(unittest.TestCase):
    @staticmethod
    def _demo_ids():
        # Include the optional demo processors when checking the shared label table.
        adaptive = (demo_chain.MONO, demo_chain.ADAPTIVE_EQ) + demo_chain.CHAIN_NO_MONO
        return {
            p.param_id
            for chain in (demo_chain.CHAIN, adaptive, adaptive + (demo_chain.STEREO, demo_chain.BASS_PUNCH, demo_chain.PRELIMITER, demo_chain.CLIPPER))
            for p in demo_chain.build_params(chain)
        }

    def test_every_demo_parameter_has_a_label(self):
        ids = sorted(self._demo_ids())
        missing = labels.missing_labels(ids)
        # Reported, not assumed: this list is the answer to "how many are
        # unlabelled" and is empty today.
        self.assertEqual(
            missing,
            (),
            f"{len(missing)} parameters have no label: {missing}",
        )
        self.assertEqual(len(demo_chain.build_params()), 136)
        self.assertEqual(len(ids) - len(missing), 165)

    def test_no_label_points_at_a_parameter_that_does_not_exist(self):
        ids = self._demo_ids()
        extra = sorted(set(labels.PARAM_LABELS) - ids)
        self.assertEqual(extra, [], f"labels for absent ids: {extra}")

    def test_units_come_from_the_label_table(self):
        # DESC carries no unit field, so a non-empty unit must be in the table.
        model = _model()
        for p in _params(model):
            self.assertEqual(p["unit"], labels.unit_for(p["id"]))

    def test_unlabelled_parameter_still_shows_its_id(self):
        model = _model()
        # Take a real parameter and pretend its label is missing.
        target = next(p for p in model.params if p.param_id == "tone.ls_gain")
        broken = model.__class__(
            caps=model.caps,
            params=tuple(
                target if p.param_id == "tone.ls_gain" else p for p in model.params
            ),
            values=model.values,
            epoch=model.epoch,
        )
        saved = labels.PARAM_LABELS.pop("tone.ls_gain")
        try:
            entry = next(
                p for p in _params(broken) if p["id"] == "tone.ls_gain"
            )
        finally:
            labels.PARAM_LABELS["tone.ls_gain"] = saved
        self.assertEqual(entry["name"], "tone.ls_gain")
        self.assertFalse(entry["has_label"])
        self.assertTrue(entry["name"], "a name must never be empty")

    def test_slot_titles_cover_the_known_chain(self):
        for slot in labels.CHAIN_ORDER:
            self.assertTrue(labels.slot_title(slot))

    def test_unknown_slot_keeps_its_own_name(self):
        # Never invent a title for a block the pult has no design for.
        self.assertEqual(labels.slot_title("compressor3"), "compressor3")


class TestColumns(unittest.TestCase):
    def test_chain_order_and_slot_names(self):
        cols = ui_model.build_columns(_model())
        self.assertEqual(
            [c["slot_name"] for c in cols],
            ["mono", "tone", "agc2", "multiband", "limiter", "out"],
        )
        # `out` is the pseudo-slot and must stay last (§3.2, D-106).
        self.assertEqual(cols[-1]["slot_name"], "out")

    def test_every_parameter_appears_exactly_once(self):
        model = _model()
        cols = ui_model.build_columns(model)
        seen = []
        for col in cols:
            self.assertEqual(col["param_count"], len(col["params"]))
            for p in col["params"]:
                seen.append(p["id"])
        self.assertEqual(seen, [p.param_id for p in model.params])
        self.assertEqual(len(seen), len(set(seen)))

    def test_advanced_split_matches_the_descriptors(self):
        model = _model()
        for col, source in zip(ui_model.build_columns(model), demo_chain.CHAIN):
            expected_adv = 0
            expected_all = 0
            for (pid, _t, _s, _mn, _mx, _d, _st, _u, _g, advanced, _sm, _e) in source[2]:
                full = f"{source[0]}.{pid}"
                if full.split(".", 1)[1].startswith("_"):
                    continue  # service parameters never reach the UI
                expected_all += 1
                expected_adv += 1 if advanced else 0
            self.assertEqual(col["param_count"], expected_all)
            self.assertEqual(col["advanced_count"], expected_adv)
            self.assertEqual(col["default_count"], expected_all - expected_adv)

    def test_multiband_is_mostly_advanced(self):
        # The one column where the per-column control really matters.
        cols = {c["slot_name"]: c for c in ui_model.build_columns(_model())}
        mb = cols["multiband"]
        self.assertEqual(mb["param_count"], 39)
        self.assertEqual(mb["advanced_count"], 37)
        self.assertEqual(mb["default_count"], 2)

    def test_enum_renders_the_item_text(self):
        cols = {c["slot_name"]: c for c in ui_model.build_columns(_model())}
        mode = next(p for p in cols["agc2"]["params"] if p["id"] == "agc2.mode")
        self.assertEqual(mode["type"], codec.PARAM_TYPE_ENUM)
        self.assertEqual(mode["enum"], ["linked", "ms"])
        self.assertEqual(mode["text"], "linked")

        quality = next(p for p in cols["multiband"]["params"] if p["id"] == "multiband.quality")
        self.assertEqual(quality["enum"], ["eco", "normal", "hq"])
        self.assertEqual(quality["text"], "normal")  # kQualityDef = normal

        lufs = next(p for p in cols["out"]["params"] if p["id"] == "out.lufs_mode")
        self.assertEqual(lufs["enum"], ["auto", "always", "off"])
        self.assertEqual(lufs["text"], "auto")

    def test_enum_value_out_of_range_does_not_crash(self):
        model = _model()
        params = list(model.params)
        idx = next(i for i, p in enumerate(params) if p.param_id == "agc2.mode")
        values = list(model.values)
        values[idx] = 7.0  # beyond enum_items
        broken = model.__class__(
            caps=model.caps, params=tuple(params), values=tuple(values), epoch=1
        )
        entry = next(p for p in _params(broken) if p["id"] == "agc2.mode")
        self.assertEqual(entry["text"], "7")

    def test_bool_renders_on_off(self):
        model = _model()
        params = list(model.params)
        idx = next(i for i, p in enumerate(params) if p.param_id == "out.norm_on")
        values = list(model.values)
        values[idx] = 1.0
        on = model.__class__(
            caps=model.caps, params=tuple(params), values=tuple(values), epoch=1
        )
        entry = next(p for p in _params(on) if p["id"] == "out.norm_on")
        self.assertEqual(entry["type"], codec.PARAM_TYPE_BOOL)
        self.assertEqual(entry["text"], "вкл")

        values[idx] = 0.0
        off = model.__class__(
            caps=model.caps, params=tuple(params), values=tuple(values), epoch=1
        )
        entry = next(p for p in _params(off) if p["id"] == "out.norm_on")
        self.assertEqual(entry["text"], "выкл")

    def test_missing_value_renders_as_dash_not_zero(self):
        model = _model()
        # A model whose values stop one short: the last parameter has no value.
        short = model.__class__(
            caps=model.caps, params=model.params, values=model.values[:-1], epoch=1
        )
        last_index = len(model.params) - 1
        entry = next(p for p in _params(short) if p["index"] == last_index)
        self.assertIsNone(entry["value"])
        self.assertEqual(entry["text"], "—")

    def test_numbers_use_the_step_precision(self):
        cols = {c["slot_name"]: c for c in ui_model.build_columns(_model())}
        freq = next(p for p in cols["tone"]["params"] if p["id"] == "tone.hpf_freq")
        self.assertEqual(freq["step"], 0.0)
        # No declared step and a wide range: no decimals. The value is 32 Hz.
        self.assertEqual(freq["text"], "32")

        gain = next(p for p in cols["tone"]["params"] if p["id"] == "tone.ls_gain")
        self.assertEqual(gain["step"], 0.1)
        # A 0.1 step needs exactly one decimal — "0.0", not "0.00" and not "0".
        self.assertEqual(gain["text"], "0.0")

        ratio = next(p for p in cols["multiband"]["params"] if p["id"] == "multiband.ratio_1")
        # No declared step; range 1…20 is narrow, so one decimal. "2.5" is the
        # honest rounding of the float32 default, not a fabricated "2.50".
        self.assertEqual(ratio["text"], "2.5")

        integer = next(
            p for p in cols["agc2"]["params"] if p["id"] == "agc2.capture_speed"
        )
        self.assertEqual(integer["step"], 1.0)
        self.assertEqual(integer["text"], "4")

    def test_negative_zero_is_not_shown(self):
        param = codec.ParamDesc(
            index=0, slot=0, type=codec.PARAM_TYPE_FLOAT, scale=codec.PARAM_SCALE_LIN,
            flags=0, value_size=4, min=-1.0, max=1.0, default=0.0, step=0.1,
            smooth_ms=0.0, param_id="tone.x",
        )
        self.assertEqual(ui_model.format_value(param, -0.0), "0.0")
        self.assertEqual(ui_model.format_value(param, -1e-9), "0.0")

    def test_can_write_unlocks_ordinary_params_only(self):
        from dataclasses import replace

        import proto_v1

        base = _model()
        params = []
        for param in base.params:
            if param.param_id == "tone.ls_gain":
                params.append(replace(param, flags=param.flags | proto_v1.PARAM_FLAG_READ_ONLY))
            else:
                params.append(param)
        model = replace(base, params=tuple(params))
        cols = {c["slot_name"]: c for c in ui_model.build_columns(model, can_write=True)}
        gain = next(p for p in cols["tone"]["params"] if p["id"] == "tone.ls_gain")
        other = next(p for p in cols["tone"]["params"] if p["id"] == "tone.hs_gain")
        self.assertTrue(gain["read_only"])
        self.assertFalse(other["read_only"])
        self.assertTrue(cols["limiter"]["protected"])
        self.assertTrue(cols["out"]["protected"])
        self.assertFalse(cols["tone"]["read_only"])

    def test_every_entry_is_read_only(self):
        model = _model()
        for p in _params(model):
            self.assertTrue(p["read_only"])
        for col in ui_model.build_columns(model):
            self.assertTrue(col["read_only"])

    def test_payload_is_json_ready(self):
        import json

        payload = ui_model.build_model_payload(_model())
        blob = json.dumps(payload, ensure_ascii=False)
        self.assertGreater(len(blob), 1000)
        back = json.loads(blob)
        self.assertEqual(back["param_count"], 136)
        self.assertEqual(back["read_only"], True)

    def test_expected_list_matches_the_model_for_the_demo(self):
        # For the demo chain nothing is missing, so the page draws no "нет в
        # модели" rows: expected == present, id by id.
        for col in ui_model.build_columns(_model()):
            present = [p["id"] for p in col["params"]]
            expected = [e["id"] for e in col["expected"]]
            self.assertEqual(expected, present, col["slot_name"])

    def test_missing_parameter_is_still_expected(self):
        # Drop one parameter from the model: the column must still list it as
        # expected, which is what makes the page show it neutrally.
        model = _model()
        kept = tuple(p for p in model.params if p.param_id != "limiter.hold_ms")
        values = tuple(
            v for p, v in zip(model.params, model.values) if p.param_id != "limiter.hold_ms"
        )
        trimmed = model.__class__(caps=model.caps, params=kept, values=values, epoch=1)
        cols = {c["slot_name"]: c for c in ui_model.build_columns(trimmed)}
        lim = cols["limiter"]
        self.assertNotIn("limiter.hold_ms", [p["id"] for p in lim["params"]])
        self.assertIn("limiter.hold_ms", [e["id"] for e in lim["expected"]])

    def test_unknown_slot_has_nothing_expected(self):
        # A block type the pult has no design for must not gain fabricated rows.
        self.assertEqual(ui_model._expected_for_slot("compressor3"), [])


class TestOutputParametersArePlaceholderReady(unittest.TestCase):
    """The Output column puts three model parameters into step-4a placeholders.

    The page does that in JS, but what it decides on lives here: the ids must be
    in the model, and they must be BOOL, otherwise a placeholder toggle could not
    stand in for them.
    """

    PLACEHOLDER_IDS = ("out.norm_on", "out.loud_on", "out.night_on")

    def test_placeholder_parameters_exist_and_are_bool(self):
        cols = {c["slot_name"]: c for c in ui_model.build_columns(_model())}
        by_id = {p["id"]: p for p in cols["out"]["params"]}
        for pid in self.PLACEHOLDER_IDS:
            self.assertIn(pid, by_id, f"{pid} is not in the model")
            self.assertEqual(
                by_id[pid]["type"], codec.PARAM_TYPE_BOOL,
                f"{pid} is not BOOL, a toggle placeholder cannot host it",
            )
            self.assertTrue(by_id[pid]["has_label"], f"{pid} has no label")

    def test_output_column_has_more_than_the_placeholders(self):
        # The list still has to carry the remaining parameters: replacing three
        # toggles must not empty the column.
        cols = {c["slot_name"]: c for c in ui_model.build_columns(_model())}
        remaining = [
            p for p in cols["out"]["params"] if p["id"] not in self.PLACEHOLDER_IDS
        ]
        self.assertEqual(len(remaining), 27)


class TestUnknownBlock(unittest.TestCase):
    def test_new_block_type_becomes_a_generic_column(self):
        # A slot the pult has no design for must still be shown, in model order,
        # after the known chain.
        model = _model()
        extra = codec.ParamDesc(
            index=len(model.params),
            slot=len(demo_chain.CHAIN),
            type=codec.PARAM_TYPE_FLOAT,
            scale=codec.PARAM_SCALE_LIN,
            flags=codec.PARAM_FLAG_ADVANCED,
            value_size=4,
            min=0.0,
            max=10.0,
            default=2.5,
            step=0.5,
            smooth_ms=0.0,
            param_id="compressor3.ratio",
        )
        extended = model.__class__(
            caps=model.caps,
            params=model.params + (extra,),
            values=model.values + (2.5,),
            epoch=2,
        )
        cols = ui_model.build_columns(extended)
        self.assertEqual([c["slot_name"] for c in cols][-1], "compressor3")
        generic = cols[-1]
        self.assertFalse(generic["known"])
        self.assertEqual(generic["title"], "compressor3")
        self.assertEqual(generic["param_count"], 1)
        # Unlabelled on purpose: the id is the name, and the value is still there
        # with the precision its 0.5 step justifies.
        self.assertEqual(generic["params"][0]["name"], "compressor3.ratio")
        self.assertEqual(generic["params"][0]["text"], "2.5")
        # The known chain keeps its order ahead of it.
        self.assertEqual(
            [c["slot_name"] for c in cols][:6],
            ["mono", "tone", "agc2", "multiband", "limiter", "out"],
        )


class TestNoWrites(unittest.TestCase):
    """Nothing in this step may build a SET_PARAM frame."""

    def test_set_param_is_defined_but_never_used(self):
        sources = [
            ROOT / "bridge.py",
            ROOT / "ui_model.py",
            ROOT / "labels.py",
            ROOT / "model_session.py",
            ROOT / "transport.py",
            ROOT / "ui" / "app.js",
        ]
        for path in sources:
            text = path.read_text(encoding="utf-8")
            # MSG_DSP_SET_PARAM exists in codec as a constant; no other module may
            # even mention it, and codec has no encoder for it.
            if path.name != "codec.py":
                self.assertNotIn(
                    "MSG_DSP_SET_PARAM", text, f"{path.name} mentions SET_PARAM"
                )
            self.assertNotIn("pack_set_param", text, f"{path.name} packs SET_PARAM")

    def test_codec_has_no_set_param_encoder(self):
        names = [n for n in dir(codec) if "set_param" in n.lower()]
        # The constant is allowed; an encoder is not.
        self.assertEqual(
            [n for n in names if not n.startswith("MSG_")], [],
            f"codec exposes a SET_PARAM helper: {names}",
        )

    def test_bridge_public_api_writes_only_through_set_param(self):
        import bridge

        api = [n for n in dir(bridge.PultBridge) if not n.startswith("_")]
        self.assertIn("set_param", api)
        for name in api:
            lowered = name.lower()
            self.assertNotIn("write_param", lowered)
            self.assertNotIn("set_value", lowered)

    def test_model_session_sends_only_get_requests(self):
        import model_session as ms

        sent = {msg for msg, _name in ms._PHASE_REQUEST.values()}
        self.assertEqual(
            sent,
            {codec.MSG_DSP_GET_CAPS, codec.MSG_DSP_GET_DESC, codec.MSG_DSP_GET_STATE},
        )
        tree = ast.parse((ROOT / "model_session.py").read_text(encoding="utf-8"))
        called = {
            node.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        self.assertFalse([n for n in called if "set_param" in n.lower()])


class TestBridgeModel(unittest.TestCase):
    """get_model(): the full model crosses the bridge once per epoch."""

    def _bridge(self, model_version=1):
        import tempfile
        from bridge import PultBridge
        from pult_test_support import temp_settings_path

        b = PultBridge(
            demo=True,
            demo_model_version=model_version,
            settings_path=temp_settings_path("model_ui"),
        )
        b.start()
        return b

    def test_model_is_fetched_once_per_epoch(self):
        import time

        b = self._bridge(1)
        try:
            first = None
            for _ in range(200):
                first = b.get_model(-1)
                if first:
                    break
                time.sleep(0.05)
            self.assertIsNotNone(first)
            self.assertTrue(first["changed"])
            self.assertEqual(first["param_count"], 136)
            self.assertEqual(len(first["columns"]), 6)
            # Same epoch again: no payload, just "nothing new".
            again = b.get_model(first["epoch"])
            self.assertEqual(again, {"epoch": first["epoch"], "changed": False})
        finally:
            b.close()

    def test_get_state_carries_only_a_summary(self):
        import json
        import time

        b = self._bridge(1)
        try:
            for _ in range(200):
                if b.get_state().get("model"):
                    break
                time.sleep(0.05)
            st = b.get_state()
            self.assertIn("model", st)
            summary = st["model"]
            # Small: no columns, no parameter list — that is the whole point.
            self.assertNotIn("columns", [k for k in summary if k == "columns" and
                                         summary[k] not in (0, 6)])
            self.assertLess(len(json.dumps(summary)), 600)
            self.assertEqual(summary["param_count"], 136)
        finally:
            b.close()

    def test_no_model_on_v0(self):
        import time

        b = self._bridge(0)
        try:
            time.sleep(1.0)
            self.assertIsNone(b.get_model(-1))
            self.assertIsNone(b.get_state()["model"])
        finally:
            b.close()

    def test_model_line_reaches_the_log_drawer(self):
        import time

        b = self._bridge(1)
        try:
            for _ in range(200):
                if b.get_state().get("model"):
                    break
                time.sleep(0.05)
            texts = [line["text"] for line in b.get_logs(0)["lines"]]
            model_lines = [t for t in texts if "layout_fp" in t]
            self.assertEqual(len(model_lines), 1, model_lines)
            self.assertIn("protocol v1 model: 136 parameters", model_lines[0])
            self.assertIn("0x4AA5483D", model_lines[0])
        finally:
            b.close()

    def test_booted_rebuilds_with_a_new_epoch(self):
        import time

        b = self._bridge(1)
        try:
            first = None
            for _ in range(200):
                first = b.get_model(-1)
                if first:
                    break
                time.sleep(0.05)
            self.assertIsNotNone(first)
            epoch0 = first["epoch"]

            # Reboot the demo module: BOOTED drops the model and a new read runs.
            b.demo_action("reboot", None)
            model_after = None
            for _ in range(300):
                st = b.get_state()
                if st.get("model") and st["model"]["epoch"] != epoch0:
                    model_after = b.get_model(epoch0)
                    if model_after and model_after.get("changed"):
                        break
                time.sleep(0.05)
            self.assertIsNotNone(model_after)
            self.assertTrue(model_after["changed"])
            self.assertNotEqual(model_after["epoch"], epoch0)
            self.assertEqual(model_after["param_count"], 136)
        finally:
            b.close()


if __name__ == "__main__":
    unittest.main()
