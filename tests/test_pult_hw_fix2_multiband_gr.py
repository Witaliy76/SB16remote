"""HW-FIX-2: multiband GR vertical scale visibility and fill telemetry."""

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

MB_GEOMETRY_JS = r"""
(function(){
  function box(el){ if(!el) return {h:0,w:0};
    var r=el.getBoundingClientRect(); return {h:r.height,w:r.width}; }
  function fillPct(bar){
    if(!bar) return 0;
    var raw=bar.style.getPropertyValue('--fill')||'';
    var m=/^([\d.]+)%$/.exec(raw.trim());
    return m?Number(m[1]):0;
  }
  function widgets(active, gr){
    var bands=[];
    for(var i=0;i<6;i++){
      var on=i<active;
      bands.push({gr_db:on?gr[i]:0,in_db:on?-10:-120,out_db:on?-14:-120,neutral:!on});
    }
    return {multiband:{active_bands:active,bands:bands},
      agc2:{gain_low_db:1,gain_high_db:0,gain_s_low_db:0,gain_s_high_db:0},
      limiter:{gr_db:-2,clips_total:0}};
  }
  window.__pultUi.applyMeters({out_peak_db:[-6,-8],widgets:widgets(3,[-12,-6,-3,0,0,0])});
  var mbSec=document.querySelector('section[data-strip="multiband"],section[data-strip="mb"]');
  var root=document.getElementById('mbMeters');
  var col=root&&root.querySelector('.gr-col');
  var scale=col&&col.querySelector('.m-scale');
  var bar=col&&col.querySelector('.seg-bar');
  var agcRoot=document.getElementById('agcMeters');
  var agcBar=agcRoot&&agcRoot.querySelector('.bidir-bar');
  var meterFixed=document.getElementById('mbMeters');
  meterFixed=meterFixed&&meterFixed.closest('.meter-fixed');
  return {
    meterFixed:!!meterFixed,
    mb: box(root),
    scale: box(scale),
    body: box(col&&col.querySelector('.gr-body')),
    bar: box(bar),
    plist: box(mbSec&&mbSec.querySelector('.plist')),
    fill: fillPct(bar),
    agcBar: box(agcBar),
    agc: document.querySelector('#strips .agc-meters .m-read').textContent,
    lim: document.querySelector('#strips .lim-readout').textContent,
  };
})()
"""


class TestHwFix2MultibandGrDom(unittest.TestCase):
    def test_geometry_and_fill_node(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node)
        script = pathlib.Path(__file__).with_name("pult_hw_fix2_multiband_gr_geometry.js")
        proc = subprocess.run(
            [node, str(script)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)
        self.assertIn("OK hw-fix2 multiband gr geometry", proc.stdout)

    def test_d164_meters_still_pass(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node)
        script = pathlib.Path(__file__).with_name("pult_d164_meter_display_dom.js")
        proc = subprocess.run(
            [node, str(script)],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        self.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)


@unittest.skipUnless(webview is not None, "pywebview not installed")
class TestHwFix2MultibandGrWebview(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ok, _ = detect_webview2_runtime()
        if not ok:
            raise unittest.SkipTest("WebView2 Runtime missing")

    def test_layout_heights_in_demo(self) -> None:
        result: dict = {}

        def run() -> None:
            try:
                time.sleep(1.5)
                w = webview.windows[0]
                for _ in range(150):
                    if w.evaluate_js("!!window.__pultModel"):
                        break
                    time.sleep(0.1)
                time.sleep(0.4)
                result["geo"] = w.evaluate_js(MB_GEOMETRY_JS)
            finally:
                try:
                    webview.windows[0].destroy()
                except Exception:
                    pass

        bridge = PultBridge(
            demo=True,
            demo_model_version=1,
            settings_path=temp_settings_path("hw_fix2_mb"),
        )
        webview.create_window(
            "HW-FIX-2 mb",
            url=(UI / "index.html").as_uri(),
            js_api=bridge,
            width=1200,
            height=820,
        )
        bridge.start()
        webview.start(lambda: threading.Thread(target=run, daemon=True).start(), gui="edgechromium")
        bridge.close()
        geo = result.get("geo") or {}
        self.assertGreaterEqual(geo.get("mb", {}).get("h", 0), 48, geo)
        self.assertGreaterEqual(geo.get("bar", {}).get("w", 0), 12, geo)
        self.assertGreaterEqual(geo.get("bar", {}).get("h", 0), 32, geo)
        self.assertGreaterEqual(geo.get("scale", {}).get("h", 0), 36, geo)
        self.assertGreaterEqual(geo.get("body", {}).get("h", 0), 40, geo)
        self.assertGreaterEqual(geo.get("fill", 0), 45, geo)
        self.assertGreaterEqual(geo.get("agcBar", {}).get("h", 0), 28, geo)
        self.assertIn("1.0", str(geo.get("agc", "")), geo)
        self.assertIn("-2.0", str(geo.get("lim", "")), geo)


if __name__ == "__main__":
    unittest.main()