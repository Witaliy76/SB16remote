"""The demo module has Mono by default, and can still play firmware 0.1.1."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import demo_chain  # noqa: E402
import demo_module as dm  # noqa: E402
import demo_signal  # noqa: E402
from bridge import PultBridge  # noqa: E402
from pult_test_support import temp_settings_path  # noqa: E402
from test_link_e2e import wait_until  # noqa: E402

MONO_IDS = {"mono.corr", "mono.loss_db", "mono.flipped"}


def bridge_for(name: str, **kwargs) -> PultBridge:
    return PultBridge(demo=True, v1_handshake=True, volume_on_subscribe=True,
                      settings_path=temp_settings_path(name), **kwargs)


class TestDemoChain(unittest.TestCase):
    def test_default_has_mono_first(self):
        mod = dm.FakeModule()
        self.assertEqual(mod._params[0].param_id, "mono.mode")
        self.assertEqual(mod._params[1].param_id, "mono.polarity")
        # The block marks polarity as an advanced setting (mono.cpp kParams).
        self.assertFalse(mod._params[0].is_advanced)
        self.assertTrue(mod._params[1].is_advanced)
        self.assertEqual({r.meter_id for r in mod._meter_records if r.slot == 0}, MONO_IDS)

    def test_old_firmware_has_no_trace_of_mono(self):
        mod = dm.FakeModule(mono=False)
        self.assertEqual(len(mod._params), 134)
        self.assertEqual(mod.layout_fp, 0xC3256D13)
        self.assertEqual(mod._model_caps().fw_version, demo_chain.FW_VERSION_NO_MONO)
        self.assertFalse([p for p in mod._params if p.param_id.startswith("mono.")])
        self.assertFalse([r for r in mod._meter_records if r.meter_id.startswith("mono.")])
        self.assertEqual({r.slot for r in mod._meter_records}, {1, 2, 3, 4})


class TestThroughBridge(unittest.TestCase):
    def test_mono_readings_reach_the_ui(self):
        b = bridge_for("demo_mono_on")
        b.start()
        try:
            def mono():
                return ((b.get_meters() or {}).get("widgets") or {}).get("mono") or {}

            self.assertTrue(wait_until(
                lambda: set(mono()) == MONO_IDS
                and all(v is not None for v in mono().values()), timeout_s=8.0), mono())
            self.assertEqual(b.get_state()["model"]["param_count"], 136)
            # The header shows the PONG version, not the CAPS one: both must agree.
            self.assertEqual(b.get_state()["firmware"], demo_chain.FW_VERSION)
        finally:
            b.close()

    def test_old_firmware_still_works(self):
        b = bridge_for("demo_mono_off", demo_mono=False)
        b.start()
        try:
            self.assertTrue(wait_until(
                lambda: ((b.get_meters() or {}).get("widgets") or {}), timeout_s=8.0))
            self.assertNotIn("mono", b.get_meters()["widgets"])
            self.assertEqual(b.get_state()["model"]["param_count"], 134)
            self.assertEqual(b.get_state()["firmware"], demo_chain.FW_VERSION_NO_MONO)
            self.assertEqual(b.get_state()["model"]["layout_fp"], 0xC3256D13)
        finally:
            b.close()


class TestSignal(unittest.TestCase):
    """The rules of blocks/mono/mono.cpp that the pult shows."""

    def test_silence_and_one_channel(self):
        for ll, rr, corr, loss in ((0, 0, 1, 0), (1, 0, 0, -3.0103), (0, 1, 0, -3.0103)):
            v = demo_signal.InputDemo().measure(ll, rr, 0, 0.1, 1, 1)
            self.assertEqual(v["mono.corr"], corr)
            self.assertAlmostEqual(v["mono.loss_db"], loss, 4)

    def test_averaging_time(self):
        s = demo_signal.InputDemo()
        s.measure(1, 1, 1, 0.5, 1, 1)
        self.assertAlmostEqual(s.energy[0], 1 - math.exp(-1))

    def test_auto_flip_acts_only_in_mono(self):
        s = demo_signal.InputDemo()
        for _ in range(29):
            self.assertFalse(s.measure(1, 1, -1, 0.1, 1, 1)["mono.flipped"])
        for _ in range(3):
            s.measure(1, 1, -1, 0.1, 1, 1)
        for mode in range(4):
            for polarity in range(3):
                v = s.measure(1, 1, -1, 0.1, mode, polarity)
                self.assertEqual(v["mono.flipped"],
                                 polarity == 2 or (polarity == 1 and mode == 1))


if __name__ == "__main__":
    unittest.main()
