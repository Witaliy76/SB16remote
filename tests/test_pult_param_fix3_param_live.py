"""param_live overlay when model moves after confirm."""

from __future__ import annotations

import pathlib
import sys
import unittest

_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))

from bridge import PultBridge  # noqa: E402
from pult_test_support import temp_settings_path  # noqa: E402


class TestParamLiveConfirmedOverlay(unittest.TestCase):
    def test_overlay_drops_when_model_value_differs(self) -> None:
        bridge = PultBridge(
            demo=True,
            demo_model_version=1,
            settings_path=temp_settings_path("fix3_overlay"),
        )
        bridge.start()
        try:
            import time
            deadline = time.time() + 8.0
            while bridge._model is None and time.time() < deadline:
                time.sleep(0.05)
            self.assertIsNotNone(bridge._model)
            time.sleep(0.2)
            pid = "tone.hpf_on"
            with bridge._lock:
                bridge._param_write[pid] = {
                    "status": "confirmed",
                    "pending": None,
                    "generation": 3,
                    "confirmed": 1.0,
                    "error": "",
                    "error_text": "",
                }
                model = bridge._model
                idx = next(p.index for p in model.params if p.param_id == pid)
            bridge._on_param({
                "index": idx,
                "value": 0.0,
                "layout_fp": int(model.layout_fp),
                "state_revision": 1,
                "origin_session_id": 1,
            })
            live = bridge.get_state()["param_live"]["by_id"][pid]
            self.assertEqual(live.get("status"), "live")
            self.assertAlmostEqual(float(live["value"]), 0.0)
        finally:
            bridge.stop()


if __name__ == "__main__":
    unittest.main()