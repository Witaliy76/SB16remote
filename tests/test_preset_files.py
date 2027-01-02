import json
from types import SimpleNamespace
import unittest

import demo_module
import preset_file as pf
import presets
import proto_v1 as proto


class Files(unittest.TestCase):
    def setUp(self):
        mod = demo_module.FakeModule(adaptive_eq=True, new_cards=True, peaks="all")
        self.model = SimpleNamespace(params=mod._params)
        self.p = pf.read(pf.ROOT / "radio.json")

    def test_names_fit_wire(self):
        for stem in (*pf.SET, "default", "gentle"):
            name = json.loads((pf.ROOT / (stem+".json")).read_bytes())["name"]
            self.assertIn(len(name.encode("utf-8")), range(1, 32), name)

    def test_roundtrip(self):
        files = list(pf.ROOT.glob("*.json"))
        self.assertEqual(len(files), 5)
        for f in files:
            p = pf.read(f)
            data, unknown, skipped = pf.check(p, self.model)
            self.assertFalse(unknown or skipped)
            b = pf.to_content(data)
            summary = presets.summarize_content(proto.decode_preset_content(b))
            copy = pf.from_summary(p["name"], summary, "0.5.0")
            self.assertEqual(pf.to_content(copy), b)
            self.assertEqual(p["params"], json.loads(f.read_bytes())["params"])
        self.assertEqual(pf.read(pf.ROOT / "small_speaker.json")["name"], "Малая колонка")
        self.assertEqual(pf.read(pf.ROOT / "default.json")["name"], "Витрина")

    def test_checks_and_coordinator(self):
        self.p.update(checks=["agc2.amount"], coordinator_on=0)
        b = pf.to_content(self.p)
        summary = presets.summarize_content(proto.decode_preset_content(b))
        self.assertEqual(pf.to_content(pf.from_summary("a", summary, "")), b)

    def test_invalid(self):
        for raw in [b"?", b"[]" , b" " * (pf.FILE_LIMIT+1)]:
            with self.assertRaises(ValueError):
                pf.load(raw)
        for patch in [dict(format="x"), dict(version=True), dict(name="я"*16),
                      dict(blocks={"a": True}), dict(blocks={"clipper":1,"prelimiter":1}),
                      *(dict(params={"x": v}) for v in (float("nan"),float("inf"), True))]:
            with self.assertRaises(ValueError):
                pf.load(json.dumps({**self.p, **patch}).encode())

    def test_validation(self):
        p = pf.load(json.dumps(self.p).encode("utf-8-sig"))
        p["params"].update({"out.night_on": 1, "x.a": 1})
        clean, unknown, skipped = pf.check(p, self.model)
        self.assertEqual(unknown, ["x.a"])
        self.assertEqual(skipped, ["out.night_on"])
        self.assertEqual(clean["params"], self.p["params"])
        with self.assertRaises(ValueError):
            pf.check(p, self.model, limit=1)
        p["params"]["agc2.amount"] = 101
        with self.assertRaisesRegex(ValueError, "agc2.amount"):
            pf.check(p, self.model)

    def test_distribution_files(self):
        from tools.package_studio import preset_files, PRESET_FILES
        import io
        import zipfile
        data = {"ui\\factory_presets\\" + name: (pf.ROOT / name).read_bytes()
                for name in PRESET_FILES}
        archive = SimpleNamespace(toc=data, extract=data.__getitem__)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for path, body in preset_files(archive).items():
                z.writestr(path, body)
        with zipfile.ZipFile(buf) as z:
            self.assertEqual(len(z.namelist()), 5)
            for name in PRESET_FILES:
                self.assertEqual(z.read("SB16-presets/"+name), (pf.ROOT/name).read_bytes())
        key = next(iter(data))
        data[key] = b"changed"
        with self.assertRaises(ValueError):
            preset_files(archive)
        del data[key]
        with self.assertRaises(ValueError):
            preset_files(archive)
