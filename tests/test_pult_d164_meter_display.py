"""D-164: widget meters must update visible DOM after renderModel / reconnect."""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import threading
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tests"))

try:
    import webview
except ImportError:  # pragma: no cover
    webview = None  # type: ignore

from bridge import PultBridge  # noqa: E402
from pult_test_support import temp_settings_path  # noqa: E402
from webview2_check import detect_webview2_runtime  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI = ROOT / "ui"

METER_TICK_PROBE = """
(function(){
  function conn(id){
    var el=document.getElementById(id);
    if(!el) return false;
    var p=el;
    while(p){ if(p.id==='strips') return true; p=p.parentElement; }
    return false;
  }
  function agc(){ var el=document.querySelector("#strips .agc-meters .m-read"); return el?el.textContent:''; }
  function mb(){ var el=document.querySelector("#strips .mb-meters .gr-col .m-read"); return el?el.textContent:''; }
  function lim(){ var el=document.querySelector("#strips .lim-readout"); return el?el.textContent:''; }
  var before = { agc: agc(), mb: mb(), lim: lim() };
  window.__pultUi.applyMeters({
    out_peak_db:[-6,-8],
    widgets:{
      agc2:{gain_low_db:2.5,gain_high_db:-1,gain_s_low_db:0.5,gain_s_high_db:0.25},
      multiband:{
        active_bands:3,
        bands:[
          {gr_db:-4,in_db:-10,out_db:-14,neutral:false},
          {gr_db:-3,in_db:-9,out_db:-12,neutral:false},
          {gr_db:-2,in_db:-8,out_db:-10,neutral:false},
          {gr_db:0,in_db:-120,out_db:-120,neutral:true},
          {gr_db:0,in_db:-120,out_db:-120,neutral:true},
          {gr_db:0,in_db:-120,out_db:-120,neutral:true},
        ],
      },
      limiter:{gr_db:-5.5,clips_total:42},
    },
  });
  var after = { agc: agc(), mb: mb(), lim: lim() };
  window.__pultUi.applyMeters(null);
  var cleared = { agc: agc(), mb: mb(), lim: lim() };
  return {
    before: before,
    after: after,
    cleared: cleared,
    connected: { agc: conn('agcMeters'), mb: conn('mbMeters'), lim: conn('limReadout') },
    stubs: document.querySelectorAll('#strips .strip-model label.hslider:not(.bal-row)').length,
    model: window.__pultModel||null,
  };
})()
"""


class TestMeterDisplayDom(unittest.TestCase):
    def test_real_app_keeps_widget_meters_on_live_nodes(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required for the DOM regression")
        script = pathlib.Path(__file__).with_name("pult_d164_meter_display_dom.js")
        proc = subprocess.run(
            [node, str(script)],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            (proc.stdout or "") + (proc.stderr or ""),
        )
        self.assertIn("OK d164 meter display dom", proc.stdout)


@unittest.skipUnless(webview is not None, "pywebview not installed")
class TestMeterDisplayDemoWebview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ok, _ = detect_webview2_runtime()
        if not ok:
            raise unittest.SkipTest("WebView2 Runtime missing")

    def _wait_model(self, bridge: PultBridge) -> bool:
        for _ in range(200):
            if bridge.get_model(-1):
                return True
            time.sleep(0.05)
        return False

    def _wait_rendered(self, js) -> bool:
        for _ in range(150):
            if js("!!window.__pultModel"):
                return True
            time.sleep(0.1)
        return False

    def test_demo_mode_visible_meters_update(self) -> None:
        bridge = PultBridge(
            demo=True,
            demo_model_version=1,
            settings_path=temp_settings_path("d164_meters"),
        )
        results: dict = {"error": None, "probe": None}

        def run_checks():
            try:
                self.assertTrue(self._wait_model(bridge), "demo model did not arrive")
                w = webview.windows[0]
                js = w.evaluate_js
                self.assertTrue(self._wait_rendered(js), "renderModel never ran")
                probe = js(METER_TICK_PROBE)
                results["probe"] = probe
                self.assertTrue(all(probe["connected"].values()), probe)
                self.assertIn("+2.5", probe["after"]["agc"])
                self.assertNotEqual(probe["before"]["agc"], probe["after"]["agc"])
                self.assertIn("-4.0", probe["after"]["mb"])
                self.assertIn("-5.5", probe["after"]["lim"])
                self.assertIn("—", probe["cleared"]["mb"])
                self.assertIn("—", probe["cleared"]["agc"])
                self.assertEqual(probe["stubs"], 0)
            except Exception as exc:  # pragma: no cover
                results["error"] = repr(exc)
            finally:
                try:
                    webview.windows[0].destroy()
                except Exception:
                    pass

        def on_start():
            threading.Thread(target=run_checks, daemon=True).start()

        webview.create_window(
            "D-164 meters",
            url=(UI / "index.html").as_uri(),
            js_api=bridge,
            width=1100,
            height=800,
        )
        bridge.start()
        webview.start(on_start, gui="edgechromium")
        bridge.close()
        self.assertIsNone(results.get("error"), results)


if __name__ == "__main__":
    unittest.main()