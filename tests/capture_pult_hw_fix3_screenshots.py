"""HW-FIX-3 screenshots — log collapsed, 1200x820, normal demo model."""

from __future__ import annotations

import json
import pathlib
import sys
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tests"))

import webview
from bridge import PultBridge
from pult_test_support import temp_settings_path
from webview2_check import detect_webview2_runtime

try:
    from PIL import Image
except ImportError:
    Image = None

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI = ROOT / "ui"

COLLAPSE_LOG = r"""
(function(){
  var d=document.getElementById('logDrawer');
  if(d) d.classList.add('collapsed');
  return {ok:!!d};
})()
"""

SETUP_BASE = r"""
(function(){
  if(!window.__pultUi) return {ok:false};
  if(window.__pultUi.stopMeterPoll) window.__pultUi.stopMeterPoll();
  window.__pultUi.applyWidgetMeters({
    multiband:{active_bands:4,bands:[
      {gr_db:-14,in_db:-10,out_db:-14,neutral:false},
      {gr_db:-10,in_db:-10,out_db:-14,neutral:false},
      {gr_db:-6,in_db:-10,out_db:-14,neutral:false},
      {gr_db:-4,in_db:-10,out_db:-14,neutral:false},
      {gr_db:0,in_db:-120,out_db:-120,neutral:true},
      {gr_db:0,in_db:-120,out_db:-120,neutral:true}
    ]},
    agc2:{gain_low_db:2,gain_high_db:-1,gain_s_low_db:0,gain_s_high_db:0},
    limiter:{gr_db:-4,clips_total:1}
  });
  window.__pultUi.applyState({
    eq_curve:{points:[
      {x:0.05,db:9},{x:0.28,db:-11},{x:0.52,db:7},{x:0.82,db:-4}
    ]},
    eq_curve_status:'live',
    param_live:{by_id:{
      'tone.ls_gain':{value:4.5,text:'4.5',status:'live',generation:1},
      'tone.p3_gain':{value:-3.0,text:'-3.0',status:'live',generation:1},
      'tone.hpf_on':{value:1,text:'вкл',status:'live',generation:1},
      'tone.lpf_on':{value:1,text:'вкл',status:'live',generation:1},
      'tone.hpf_freq':{value:80,text:'80 Hz',status:'live',generation:1},
      'tone.lpf_freq':{value:12000,text:'12000 Hz',status:'live',generation:1}
    }}
  });
  return {ok:true};
})()
"""


def wait_model(bridge: PultBridge) -> bool:
    for _ in range(200):
        if bridge.get_model(-1):
            return True
        time.sleep(0.05)
    return False


def bmp_to_png(bmp: pathlib.Path, png: pathlib.Path) -> None:
    if Image is None:
        raise SystemExit("Pillow required")
    with Image.open(bmp) as im:
        im.save(png, format="PNG")
    bmp.unlink(missing_ok=True)


def capture_one(out_png: pathlib.Path, title: str, extra_js: str = "") -> dict:
    ok, _ = detect_webview2_runtime()
    if not ok:
        raise SystemExit("WebView2 missing")

    from _capture_dpi import capture as cap_bmp, find_pult_window

    bridge = PultBridge(
        demo=True,
        demo_model_version=1,
        v1_handshake=True,
        settings_path=temp_settings_path("hw_fix3_cap"),
    )
    meta: dict = {}

    def run() -> None:
        try:
            time.sleep(1.5)
            w = webview.windows[0]
            assert wait_model(bridge), "model timeout"
            for _ in range(150):
                if w.evaluate_js("!!window.__pultModel"):
                    break
                time.sleep(0.1)
            w.evaluate_js(COLLAPSE_LOG)
            w.evaluate_js(SETUP_BASE)
            if extra_js:
                meta["extra"] = w.evaluate_js(extra_js)
            time.sleep(0.25)
            meta["accept"] = w.evaluate_js(
                "window.__pultUi&&window.__pultUi.toneEqGeometry()"
            )
            hwnd = find_pult_window(title)
            bmp = out_png.with_suffix(".bmp")
            if hwnd:
                cap_bmp(hwnd, str(bmp))
                bmp_to_png(bmp, out_png)
        finally:
            try:
                webview.windows[0].destroy()
            except Exception:
                pass

    webview.create_window(
        title,
        url=(UI / "index.html").as_uri(),
        js_api=bridge,
        width=1200,
        height=820,
    )
    bridge.start()
    webview.start(lambda: threading.Thread(target=run, daemon=True).start(), gui="edgechromium")
    bridge.close()
    return meta


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("usage: capture_pult_hw_fix3_screenshots.py OUT_DIR")

    out = pathlib.Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    log: dict = {}

    shots = [
        ("pult-hw-fix-3-console.png", "HW-FIX-3 console", ""),
        (
            "pult-hw-fix-3-band-p3.png",
            "HW-FIX-3 P3",
            "window.__pultUi.selectToneEq('p3');({ok:true})",
        ),
        (
            "pult-hw-fix-3-ls.png",
            "HW-FIX-3 LS",
            "window.__pultUi.selectToneEq('ls');({ok:true})",
        ),
        (
            "pult-hw-fix-3-hpf-lpf.png",
            "HW-FIX-3 HPF",
            "window.__pultUi.selectToneEq('hpf');({ok:true})",
        ),
        ("pult-hw-fix-3-curve.png", "HW-FIX-3 curve", ""),
    ]

    for name, title, js in shots:
        path = out / name
        wrap_js = f"(function(){{{js}}})()" if js else ""
        log[name] = capture_one(path, title, wrap_js)
        print("wrote", path)

    (out / "pult-hw-fix-3-screenshot-meta.json").write_text(
        json.dumps(log, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()