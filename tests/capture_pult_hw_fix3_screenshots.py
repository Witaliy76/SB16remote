"""HW-FIX-3 demo screenshots (tone EQ + console + curve)."""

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

OPEN_LOG = r"""
(function(){
  var d=document.getElementById('logDrawer');
  if(d) d.classList.remove('collapsed');
  return {ok:!!d};
})()
"""

SETUP_CURVE = r"""
(function(){
  if(!window.__pultUi) return {ok:false};
  window.__pultUi.applyState({
    eq_curve:{points:[
      {x:0.05,db:3},{x:0.25,db:-6},{x:0.55,db:4},{x:0.85,db:-2}
    ]},
    eq_curve_status:'live',
    param_live:{by_id:{}}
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


def capture_one(out_png: pathlib.Path, title: str, setup_js: str = "") -> dict:
    ok, _ = detect_webview2_runtime()
    if not ok:
        raise SystemExit("WebView2 missing")

    from _capture_dpi import capture as cap_bmp, find_pult_window

    bridge = PultBridge(
        demo=True,
        demo_model_version=1,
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
            if setup_js:
                meta["setup"] = w.evaluate_js(setup_js)
            time.sleep(0.2)
            w.evaluate_js(OPEN_LOG)
            time.sleep(0.15)
            meta["geo"] = w.evaluate_js(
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
    log = {}

    JS_P3 = r"""
(function(){
  if(!window.__pultUi) return {ok:false};
  window.__pultUi.applyState({
    eq_curve:{points:[{x:0.05,db:3},{x:0.55,db:-4}]},
    eq_curve_status:'live', param_live:{by_id:{}}
  });
  window.__pultUi.selectToneEq('p3');
  return {ok:true};
})()
"""

    shots = [
        ("pult-hw-fix-3-console.png", "HW-FIX-3 console", SETUP_CURVE),
        ("pult-hw-fix-3-band-p3.png", "HW-FIX-3 P3", JS_P3),
        (
            "pult-hw-fix-3-ls.png",
            "HW-FIX-3 LS",
            "(function(){if(!window.__pultUi)return {ok:false};"
            "window.__pultUi.applyState({eq_curve:{points:[{x:0.2,db:2}]},"
            "eq_curve_status:'live',param_live:{by_id:{}}});"
            "window.__pultUi.selectToneEq('ls');return {ok:true};})()",
        ),
        (
            "pult-hw-fix-3-hpf-lpf.png",
            "HW-FIX-3 HPF",
            "(function(){if(!window.__pultUi)return {ok:false};"
            "window.__pultUi.applyState({eq_curve_status:'live',param_live:{by_id:{}}});"
            "window.__pultUi.applyAuthoritativeParams({param_live:{by_id:{"
            "'tone.hpf_on':{value:1,text:'вкл',status:'live'},"
            "'tone.lpf_on':{value:1,text:'вкл',status:'live'},"
            "'tone.hpf_freq':{value:80,text:'80 Hz',status:'live'},"
            "'tone.lpf_freq':{value:12000,text:'12000 Hz',status:'live'}"
            "}}});window.__pultUi.selectToneEq('hpf');return {ok:true};})()",
        ),
        ("pult-hw-fix-3-curve.png", "HW-FIX-3 curve", SETUP_CURVE),
    ]

    for name, title, js in shots:
        path = out / name
        log[name] = capture_one(path, title, js)
        print("wrote", path)

    (out / "pult-hw-fix-3-screenshot-meta.json").write_text(
        json.dumps(log, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()