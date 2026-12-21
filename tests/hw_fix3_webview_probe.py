"""WebView2 acceptance probe for HW-FIX-3 (tone EQ + multiband + layout gates)."""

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
from pult_hw_fix3_demo_tone import prime_tone_demo, sync_ui_from_bridge, wait_can_write
from pult_test_support import temp_settings_path
from webview2_check import detect_webview2_runtime

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI = pathlib.Path(os.environ.get("PULT_REPO_ROOT", str(ROOT))) / "ui"

COLLAPSE_LOG = r"""
(function(){
  var d=document.getElementById('logDrawer');
  if(d) d.classList.add('collapsed');
  var p=document.getElementById('demoPanel');
  if(p) p.classList.add('hidden');
  return {collapsed: !!(d&&d.classList.contains('collapsed'))};
})()
"""

MB_MODE_JS = r"""
(function(active){
  if(window.__pultUi&&window.__pultUi.stopMeterPoll) window.__pultUi.stopMeterPoll();
  if(!window.__pultUi||!window.__pultUi.applyWidgetMeters) return {ok:false};
  var bands=[];
  var gr=[-12,-8,-6,-4,-3,-2];
  for(var i=0;i<6;i++){
    var on=i<active;
    bands.push({gr_db:on?gr[i]:0,in_db:on?-10:-120,out_db:on?-14:-120,neutral:!on});
  }
  window.__pultUi.applyWidgetMeters({
    multiband:{active_bands:active,bands:bands},
    agc2:{gain_low_db:1,gain_high_db:0,gain_s_low_db:0,gain_s_high_db:0},
    limiter:{gr_db:-3,clips_total:0}
  });
  var mb=document.getElementById('mbMeters');
  var bar=mb&&mb.querySelector('.gr-col:not(.neutral) .seg-bar')||mb&&mb.querySelector('.seg-bar');
  function box(el){ if(!el) return {h:0,w:0};
    var r=el.getBoundingClientRect(); return {h:r.height,w:r.width}; }
  return {
    ok:true, active:active,
    six:mb&&mb.classList.contains('mb-six-bands'),
    sw:mb?mb.scrollWidth:0, cw:mb?mb.clientWidth:0,
    mb:box(mb),
    bar:box(bar),
    plist:box(document.querySelector('section[data-strip="multiband"] .plist')),
    meterFixed:!!document.querySelector('section[data-strip="multiband"] .meter-fixed'),
  };
})
"""

# Layout/geometry only in JS; EQ_CURVE must already be live from bridge.set_param (see run()).
ACCEPT_JS = r"""
(function(minPlotH){
  minPlotH=minPlotH||100;
  var ui=window.__pultUi;
  if(!ui||!ui.toneEqGeometry) return {ok:false,reason:'no hooks'};
  if(ui.selectToneEq) ui.selectToneEq('p3');
  var g=ui.toneEqGeometry();
  var a=g&&g.acceptance;
  return {
    ok:true,
    geo:g,
    acceptance:a,
    injected_curve:false,
    fail:[
      !g||g.plot.h<minPlotH?'plot_short':null,
      a&&a.plotOverlapsX?'x_overlap':null,
      a&&a.plotOverlapsBtns?'btn_overlap':null,
      a&&a.curveYSpread<6?'flat_curve':null,
      a&&!a.gainValReadable?'gain_val_unreadable':null,
      a&&a.detailClipped?'detail_clipped':null,
      a&&a.mbScroll&&a.mbScroll.sw>a.mbScroll.cw+1?'mb_scroll':null,
    ].filter(Boolean)
  };
})
"""


def main() -> int:
    ok, _ = detect_webview2_runtime()
    if not ok:
        print("SKIP WebView2 runtime missing", file=sys.stderr)
        return 0

    result: dict = {"eval_error": None, "bridge_eq": None}
    done = threading.Event()
    bridge_holder: dict = {}

    def run() -> None:
        w = None
        b = bridge_holder["b"]
        try:
            time.sleep(1.5)
            w = webview.windows[0]
            for _ in range(150):
                if w.evaluate_js("!!window.__pultModel"):
                    break
                time.sleep(0.1)
            time.sleep(0.4)
            w.evaluate_js(COLLAPSE_LOG)
            if w.evaluate_js(
                "window.__pultUi&&window.__pultUi.stopMeterPoll&&window.__pultUi.stopMeterPoll()"
            ):
                pass
            assert wait_can_write(b), "demo write link"
            result["bridge_tone"] = prime_tone_demo(b)
            sync_ui_from_bridge(b, w)
            time.sleep(0.35)
            result["bridge_eq"] = b.get_state().get("eq_curve")
            result["mb_eco"] = w.evaluate_js(f"{MB_MODE_JS}(3)")
            result["mb_normal"] = w.evaluate_js(f"{MB_MODE_JS}(4)")
            result["mb_hq"] = w.evaluate_js(f"{MB_MODE_JS}(6)")
            # The dashboard shows only the curve. Inspect the faders in the editor.
            w.evaluate_js("document.querySelector('[data-strip=tone] .sg-open').click()")
            assert w.evaluate_js("!!document.querySelector('[data-strip=tone].sg-editor')")
            result["accept"] = w.evaluate_js(f"{ACCEPT_JS}(88)")
            time.sleep(0.1)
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
        v1_handshake=True,
        settings_path=temp_settings_path("hw_fix3_probe"),
    )
    bridge_holder["b"] = bridge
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

    errs: list[str] = []

    def chk_mb(tag: str, data: dict | None) -> None:
        if not isinstance(data, dict) or not data.get("ok"):
            errs.append(f"{tag}_bad")
            return
        active = int(data.get("active") or 0)
        if not data.get("meterFixed"):
            errs.append(f"{tag}_meterFixed")
        min_bar = 11.5 if active >= 6 else 11.0
        if data.get("bar", {}).get("w", 0) < min_bar:
            errs.append(f"{tag}_bar.w={data.get('bar')}")
        if data.get("plist", {}).get("h", 0) > 100:
            errs.append(f"{tag}_plist.h={data.get('plist')}")
        if data.get("mb", {}).get("h", 0) < 88:
            errs.append(f"{tag}_mb.h={data.get('mb')}")
        if int(data.get("sw", 0)) > int(data.get("cw", 0)) + 1:
            errs.append(f"{tag}_scroll sw={data.get('sw')} cw={data.get('cw')}")
        if active >= 6 and not data.get("six"):
            errs.append(f"{tag}_no_mb_six_bands")
        if active < 6 and data.get("six"):
            errs.append(f"{tag}_compact_unexpected")

    chk_mb("eco", result.get("mb_eco"))
    chk_mb("normal", result.get("mb_normal"))
    chk_mb("hq", result.get("mb_hq"))

    acc = result.get("accept") or {}
    if not acc.get("ok"):
        errs.append("acceptance_missing")
    else:
        for code in acc.get("fail") or []:
            errs.append(str(code))

    if errs:
        print("ASSERT_FAIL", "; ".join(errs), file=sys.stderr)
        print("PROBE_JSON", json.dumps(result), file=sys.stdout)
        return 1

    print("OK hw-fix3 webview probe", flush=True)
    print("PROBE_JSON", json.dumps(result), flush=True)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())