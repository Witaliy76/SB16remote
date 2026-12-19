"""WebView2 probe for HW-FIX-3: meter-fixed, tone EQ, HQ multiband fit."""

from __future__ import annotations

import json
import os
import pathlib
import sys
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tests"))

import webview
from bridge import PultBridge
from pult_test_support import temp_settings_path
from test_pult_hw_fix2_multiband_gr import MB_GEOMETRY_JS
from webview2_check import detect_webview2_runtime

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI = ROOT / "ui"

MB_HQ_JS = r"""
(function(){
  if(window.__pultUi&&window.__pultUi.stopMeterPoll) window.__pultUi.stopMeterPoll();
  if(!window.__pultUi||!window.__pultUi.applyWidgetMeters) return {ok:false,reason:'no applyWidgetMeters'};
  var bands=[];
  for(var i=0;i<6;i++){
    bands.push({gr_db:-18+i*2,in_db:-10,out_db:-14,neutral:false});
  }
  window.__pultUi.applyWidgetMeters({
    multiband:{active_bands:6,bands:bands},
    agc2:{gain_low_db:0,gain_high_db:0,gain_s_low_db:0,gain_s_high_db:0},
    limiter:{gr_db:-6,clips_total:0}
  });
  var mb=document.getElementById('mbMeters');
  var last=mb&&mb.querySelector('.gr-col:last-child .m-read');
  return {
    ok:true,
    six:mb&&mb.classList.contains('mb-six-bands'),
    sw:mb?mb.scrollWidth:0,
    cw:mb?mb.clientWidth:0,
    lastColGrRead:last?last.textContent.trim():'',
  };
})()
"""

TONE_EQ_JS = r"""
(function(){
  function box(el){ if(!el) return {h:0,w:0};
    var r=el.getBoundingClientRect(); return {h:r.height,w:r.width}; }
  var tone=document.querySelector('section[data-strip="tone"]');
  var geo=window.__pultUi&&window.__pultUi.toneEqGeometry
    ? window.__pultUi.toneEqGeometry() : null;
  var plot=tone&&tone.querySelector('.eq-plot');
  var y=tone&&tone.querySelector('.eq-y');
  var x=tone&&tone.querySelector('.eq-x');
  var mb=document.getElementById('mbMeters');
  var last=mb&&mb.querySelector('.gr-col:last-child .m-read');
  return {
    tone: !!tone,
    geo: geo,
    plot: box(plot),
    y: box(y),
    x: box(x),
    gainCols: tone?tone.querySelectorAll('.eq-f-col').length:0,
    mbScroll: mb?{sw:mb.scrollWidth,cw:mb.clientWidth}:null,
    lastColGrRead: last?last.textContent.trim():'',
  };
})()
"""


def main() -> int:
    ok, _ = detect_webview2_runtime()
    if not ok:
        print("SKIP WebView2 runtime missing", file=sys.stderr)
        return 0

    result: dict = {"mb": None, "tone": None, "eval_error": None}
    done = threading.Event()

    def run() -> None:
        w = None
        try:
            time.sleep(1.5)
            w = webview.windows[0]
            for _ in range(150):
                if w.evaluate_js("!!window.__pultModel"):
                    break
                time.sleep(0.1)
            time.sleep(0.5)
            result["mb"] = w.evaluate_js(MB_GEOMETRY_JS)
            result["mb_hq"] = w.evaluate_js(MB_HQ_JS)
            w.evaluate_js(
                "window.__pultUi&&window.__pultUi.applyState&&"
                "window.__pultUi.applyState({eq_curve:{points:["
                "{x:0.1,db:2},{x:0.35,db:-4},{x:0.7,db:5},{x:0.9,db:0}]},"
                "eq_curve_status:'live',param_live:{by_id:{}}})"
            )
            result["tone"] = w.evaluate_js(TONE_EQ_JS)
            w.evaluate_js(
                "window.__pultUi&&window.__pultUi.stopMeterPoll&&window.__pultUi.stopMeterPoll()"
            )
            time.sleep(0.15)
        except Exception as exc:
            result["eval_error"] = repr(exc)
        finally:
            if w is not None:
                try:
                    w.destroy()
                except Exception as exc2:
                    if result.get("eval_error") is None:
                        result["eval_error"] = repr(exc2)
            done.set()

    bridge = PultBridge(
        demo=True,
        demo_model_version=1,
        settings_path=temp_settings_path("hw_fix3_probe"),
    )
    webview.create_window(
        "HW-FIX-3 probe",
        url=(UI / "index.html").as_uri(),
        js_api=bridge,
        width=1200,
        height=820,
    )
    bridge.start()
    webview.start(lambda: threading.Thread(target=run, daemon=True).start(), gui="edgechromium")
    if not done.wait(60):
        print("TIMEOUT webview worker", file=sys.stderr)
        return 1
    bridge.close()

    if result.get("eval_error"):
        print("EVAL_ERROR", result["eval_error"], file=sys.stderr)
        return 1

    mb = result.get("mb") or {}
    tone = result.get("tone") or {}
    mb_hq = result.get("mb_hq") or {}
    errs = []
    if not mb.get("meterFixed"):
        errs.append("meterFixed=false")
    if mb.get("bar", {}).get("w", 0) < 12:
        errs.append(f"bar.w={mb.get('bar')}")
    if not tone.get("tone"):
        errs.append("no tone section")
    if (tone.get("gainCols") or 0) < 8:
        errs.append(f"gainCols={tone.get('gainCols')}")
    plot = tone.get("plot") or {}
    if plot.get("h", 0) < 36:
        errs.append(f"plot.h={plot}")
    geo = tone.get("geo") or {}
    if not geo.get("eqFixed"):
        errs.append("eqFixed=false")
    if not mb_hq.get("six"):
        errs.append("mb-six-bands missing")
    if mb_hq.get("six") and mb_hq.get("sw", 0) > mb_hq.get("cw", 0) + 2:
        errs.append(f"mb horizontal scroll sw={mb_hq.get('sw')} cw={mb_hq.get('cw')}")
    if errs:
        print("ASSERT_FAIL", "; ".join(errs), file=sys.stderr)
        print("PROBE_JSON", json.dumps({"mb": mb, "tone": tone, "mb_hq": mb_hq}), file=sys.stdout)
        return 1

    print("OK hw-fix3 webview probe", flush=True)
    print("PROBE_JSON", json.dumps({"mb": mb, "tone": tone, "mb_hq": mb_hq}), flush=True)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())