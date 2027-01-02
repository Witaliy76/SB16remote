"""End-to-end preset operations through the in-memory serial simulator only."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from bridge import PultBridge
import demo_module as dm
import preset_file as pf


class Transfer(unittest.TestCase):
    def setUp(self):
        guard = patch("serial.Serial", side_effect=AssertionError("COM forbidden"))
        guard.start()
        self.addCleanup(guard.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.b = b = PultBridge(demo=True, v1_handshake=True, demo_admin=True,
                                demo_new_cards=True, demo_adaptive_eq=True, demo_peaks="all",
                                settings_path=self.root / "settings.json")
        b.start()
        self.addCleanup(b.close)
        self.m = b._demo_module
        self.wait(lambda d: d["can_apply"])
        self.assertTrue(b.refresh_device_presets()["ok"])
        self.wait(lambda d: d["status"] == "idle" and d.get("read_at"))

    def wait(self, test):
        end = time.monotonic()+8
        while time.monotonic() < end:
            dp = self.b.get_device_presets()
            if test(dp):
                return
            time.sleep(.025)
        self.fail(str(dp))

    def items(self, single=False):
        if single:
            with patch.object(self.b, "_pick_open", return_value=pf.ROOT / "default.json"):
                pick = self.b.pick_preset_file()
        else:
            pick = self.b.list_bundled_presets()
        self.assertTrue(pick.get("ok"), pick)
        return [{"token": item["token"], "slot_id": pid.hex(),
                 "previous": self.m._preset_store.get(pid, ("",))[0]}
                for item, pid in zip(pick["items"], dm.DEMO_USER_IDS)]

    def test_roundtrip(self):
        b = self.b
        initial = self.m._values.copy()
        result = b.upload_presets(self.items(True))
        self.assertTrue(result["ok"], result)
        self.m.preset_busy = 1
        result = b.upload_presets(self.items())
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.m.preset_commits, 4)
        self.assertEqual(initial, self.m._values)
        self.assertEqual([self.m._preset_store[pid][0] for pid in dm.DEMO_USER_IDS],
                         ["Радио", "Малая колонка", "Drunken scream"])
        for pid in (dm.DEMO_USER_IDS[0], dm.DEMO_PRESET_A_ID):
            with patch.object(self.b, "_pick_save", return_value=self.root / "copy.json"):
                result = b.save_preset_file(pid.hex())
                self.assertTrue(result["ok"], result)
            self.assertEqual(pf.to_content(pf.read(self.root / "copy.json")),
                             self.m._preset_store[pid][1])

    def test_cancel(self):
        with patch.object(self.b, "_pick_open", return_value=None):
            self.assertTrue(self.b.pick_preset_file()["cancelled"])
            self.assertTrue(self.b.save_preset_file(dm.DEMO_PRESET_A_ID.hex())["cancelled"])
        self.assertFalse(self.m.preset_commits)

    def test_export_full_snapshot(self):
        """A snapshot of every parameter spans more pages than the retry limit."""
        params = {p.param_id: p.default for p in self.m._params}
        body = pf.to_content({"blocks": {}, "params": params})
        for k in range(200):
            if len(body) > 3000:
                break
            params["long.parameter_%03d" % k] = 1.0
            body = pf.to_content({"blocks": {}, "params": params})
        self.assertGreater(len(body), 3 * 496)
        pid = dm.DEMO_PRESET_A_ID
        name = self.m._preset_store[pid][0]
        self.m._preset_store[pid] = (name, body, *self.m._preset_store[pid][2:])
        with tempfile.TemporaryDirectory() as d:
            self.b._pick_save = lambda filename: Path(d) / "full.json"
            result = self.b.save_preset_file(pid.hex())
            self.assertTrue(result.get("ok"), result)
            self.assertEqual(len(pf.read(Path(d) / "full.json")["params"]), len(params))

    def test_no_response_before_commit(self):
        for phase in ("begin", "chunk"):
            with self.subTest(phase=phase), patch.object(self.m, "_handle_preset_" + phase):
                result = self.b.upload_presets(self.items(True))
                self.assertEqual(result["error"], "no_response", result)
                self.assertFalse(result["unknown"])
                self.assertEqual(result["done"], [])
                self.assertEqual(self.m.preset_commits, 0)

    def test_dirty_after_reconnect(self):
        b = self.b
        pid = dm.DEMO_USER_IDS[0].hex()
        self.assertTrue(b.upload_presets(self.items(True))["ok"])
        self.assertTrue(b.apply_device_preset(pid)["ok"])
        self.wait(lambda d: d["status"] == "idle" and self.m._active_preset.hex() == pid)
        self.wait(lambda d: d["can_apply"])
        self.assertTrue(b.refresh_device_presets()["ok"])
        self.wait(lambda d: d["status"] == "idle" and d.get("read_at"))
        self.assertFalse(self.m._preset_dirty())
        self.assertTrue(b.upload_presets(self.items()[:1])["ok"])
        b.demo_action("unplug")
        self.wait(lambda d: not d["can_apply"])
        b.demo_action("replug")
        self.wait(lambda d: d["can_apply"])
        self.assertTrue(b.refresh_device_presets()["ok"])
        self.wait(lambda d: d["status"] == "idle" and d.get("read_at"))
        dp = b.get_device_presets()
        self.assertEqual(dp["meta"]["active"], pid)
        self.assertEqual(dp["meta"]["dirty"], 1)
        self.assertIn("Радио", str(dp["items"]))
        self.assertTrue(b.apply_device_preset(pid)["ok"])
        self.wait(lambda d: not self.m._preset_dirty())

    def test_fail(self):
        self.m.preset_fail_slot = 2
        result = self.b.upload_presets(self.items())
        self.assertEqual(result["done"], [dm.DEMO_USER_IDS[0].hex()], result)
        self.assertFalse(result["unknown"])
        self.assertEqual(self.m.preset_commits, 1)

    def test_disconnect(self):
        self.assertTrue(self.b.upload_presets(self.items(True))["ok"])
        before = self.m._preset_store.copy()
        self.m.preset_disconnect_slot = 1
        result = self.b.upload_presets(self.items())
        self.assertFalse(result["ok"])
        self.assertTrue(result["unknown"])
        self.assertEqual(before, self.m._preset_store)

    def test_lost_ack(self):
        self.m.preset_drop_ack = 1
        result = self.b.upload_presets(self.items(True))
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.m.preset_commits, 1)

    def test_no_commit_reply_reads_back_without_another_write(self):
        self.m.preset_drop_ack = 3
        result = self.b.upload_presets(self.items(True))
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.m.preset_commits, 1)
        self.assertEqual(self.m.preset_drop_ack, 0)

    def test_slot_changed_after_dialog(self):
        items = self.items(True)
        self.m._preset_store[dm.DEMO_USER_IDS[0]] = self.m._preset_store[dm.DEMO_PRESET_A_ID]
        self.assertEqual(self.b.upload_presets(items)["error"], "changed")
        self.assertFalse(self.m.preset_commits)

    def test_unknown_requires_confirmation(self):
        path = self.root / "unknown.json"
        p = pf.read(pf.ROOT / "radio.json")
        p["params"]["unknown.test"] = 1
        path.write_text(json.dumps(p))
        self.b._pick_open = lambda: path
        answer = self.b.pick_preset_file()
        self.assertEqual(answer["unknown"], ["unknown.test"])
        items = [dict(token=answer["token"], slot_id=dm.DEMO_USER_IDS[0].hex())]
        self.assertEqual(self.b.upload_presets(items)["error"], "unknown")
        self.assertFalse(self.m.preset_commits)
        self.assertTrue(self.b.upload_presets(items, True)["ok"])

    def test_dialog_result(self):
        from preset_file_bridge import _dialog
        from unittest.mock import Mock
        window = Mock()
        for result in (None, (), [], "a.json", ("a.json",)):
            window.create_file_dialog.return_value = result
            self.assertEqual(_dialog(window), Path("a.json") if result else None)
