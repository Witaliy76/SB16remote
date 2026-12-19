"""HW-FIX-3 screenshots — log collapsed, 1200×820, real demo EQ_CURVE + bridge writes."""

from __future__ import annotations

import json
import pathlib
import re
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

try:
    from PIL import Image
except ImportError:
    Image = None

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI = ROOT / "ui"

COLLAPSE_LOG = r"""
(function(){
  document.body.classList.add('hw-fix3-capture');
  var d=document.getElementById('logDrawer');
  if(d){ d.classList.add('collapsed'); d.style.display='none'; }
  var p=document.getElementById('demoPanel');
  if(p){ p.classList.add('hidden'); p.style.display='none'; }
  var dp=document.getElementById('devicePresetsPanel');
  if(dp){ dp.classList.remove('is-active'); dp.style.display='none'; }
  return {collapsed: !!(d&&d.classList.contains('collapsed'))};
})()
"""

METERS_JS = r"""
(function(active){
  if(window.__pultUi&&window.__pultUi.stopMeterPoll) window.__pultUi.stopMeterPoll();
  var bands=[];
  var gr=[-12,-8,-6,-4,-3,-2];
  for(var i=0;i<6;i++){
    var on=i<active;
    bands.push({gr_db:on?gr[i]:0,in_db:on?-10:-120,out_db:on?-14:-120,neutral:!on});
  }
  window.__pultUi.applyWidgetMeters({
    multiband:{active_bands:active,bands:bands},
    agc2:{gain_low_db:2,gain_high_db:-1,gain_s_low_db:0,gain_s_high_db:0},
    limiter:{gr_db:-4,clips_total:1}
  });
  return {ok:true,active:active};
})
"""

VERIFY_JS = r"""
(function(mode){
  var tone=document.querySelector('section[data-strip="tone"]');
  var fixed=tone&&tone.querySelector('.eq-fixed');
  if(fixed){ fixed.scrollTop=0; }
  if(tone){ tone.scrollTop=0; }
  function pval(id){
    var r=document.querySelector('.prow[data-id="'+id+'"] .pval');
    return r?r.textContent:'';
  }
  function gain(id){
    var r=document.querySelector('.prow.eq-gain-row[data-id="'+id+'"] .pval');
    return r?r.textContent:'';
  }
  var plot=tone&&tone.querySelector('.eq-plot');
  var pr=plot?plot.getBoundingClientRect():null;
  var tr=tone?tone.getBoundingClientRect():null;
  var plotVisible=!!(pr&&tr&&pr.height>50&&pr.top>=tr.top-2&&pr.bottom<=tr.bottom+2);
  var allGain={};
  ['ls','p1','p2','p3','p4','p5','p6','hs'].forEach(function(k){
    allGain[k]=gain('tone.'+k+'_gain');
  });
  return {
    lsGain:gain('tone.ls_gain'),
    p3Gain:gain('tone.p3_gain'),
    allGain:allGain,
    hpfFreq:pval('tone.hpf_freq'),
    hpfSlope:pval('tone.hpf_slope'),
    p3Freq:pval('tone.p3_freq'),
    p3Q:pval('tone.p3_q'),
    plotVisible:plotVisible,
    curveYSpread:window.__pultUi&&window.__pultUi.toneEqAcceptanceMetrics
      ?window.__pultUi.toneEqAcceptanceMetrics().curveYSpread:0,
    scrollTop:fixed?fixed.scrollTop:0,
    mode:mode
  };
})
"""

SHOT_SETUP_JS = r"""
(function(sel, curveOnly, consoleFit){
  var tone=document.querySelector('section[data-strip="tone"]');
  if(!tone) return {ok:false};
  tone.classList.remove('shot-eq-curve','shot-console','shot-hpf');
  if(curveOnly) tone.classList.add('shot-eq-curve');
  if(consoleFit) tone.classList.add('shot-console');
  if(sel==='hpf') tone.classList.add('shot-hpf');
  var fixed=tone.querySelector('.eq-fixed');
  if(fixed) fixed.scrollTop=0;
  tone.scrollTop=0;
  if(sel&&window.__pultUi.selectToneEq) window.__pultUi.selectToneEq(sel);
  if(sel&&!curveOnly && fixed){
    /* keep graph at top; detail below may extend column */
    fixed.scrollTop=0;
  }
  return {ok:true,sel:sel,curveOnly:!!curveOnly,consoleFit:!!consoleFit};
})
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


def _num_in_text(text: str, value: float) -> bool:
    if not text or "—" in text or text.strip() == "":
        return False
    if abs(value - round(value)) < 0.01:
        if str(int(round(value))) in text:
            return True
    return str(value) in text or f"{value:.1f}" in text or f"{value:.2f}" in text


def verify_shot(name: str, v: dict | None) -> list[str]:
    errs: list[str] = []
    if not v:
        return [f"{name}: no_verify"]
    if not v.get("plotVisible"):
        errs.append(f"{name}: plot_not_visible")
    if v.get("curveYSpread", 0) < 6:
        errs.append(f"{name}: flat_curve")
    if not _num_in_text(v.get("lsGain", ""), 6.0):
        errs.append(f"{name}: ls_gain={v.get('lsGain')}")
    if name in ("pult-hw-fix-3-band-p3.png", "pult-hw-fix-3-curve.png"):
        if not _num_in_text(v.get("p3Gain", ""), -5.0):
            errs.append(f"{name}: p3_gain={v.get('p3Gain')}")
    if name == "pult-hw-fix-3-hpf-lpf.png":
        if "80" not in (v.get("hpfFreq") or ""):
            errs.append(f"{name}: hpf_freq={v.get('hpfFreq')}")
        if "—" in (v.get("hpfSlope") or "") and not v.get("hpfSlope"):
            pass
    if v.get("scrollTop", 0) > 2:
        errs.append(f"{name}: scrolled={v.get('scrollTop')}")
    if name == "pult-hw-fix-3-console.png":
        ag = v.get("allGain") or {}
        for k, txt in ag.items():
            if not txt or "—" in str(txt):
                errs.append(f"{name}: gain_{k}={txt!r}")
        if not _num_in_text(v.get("p3Freq", ""), 600.0) and "600" not in (v.get("p3Freq") or ""):
            errs.append(f"{name}: p3_freq={v.get('p3Freq')}")
    return errs


def capture_all(out: pathlib.Path) -> dict:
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
    log: dict = {"bridge_steps": [], "shots": {}}
    done = threading.Event()
    error: list[str] = []

    shots = [
        ("pult-hw-fix-3-console.png", "console", "p3", 4, False, True),
        ("pult-hw-fix-3-band-p3.png", "p3", "p3", 4, False, False),
        ("pult-hw-fix-3-ls.png", "ls", "ls", 4, False, False),
        ("pult-hw-fix-3-hpf-lpf.png", "hpf", "hpf", 4, False, False),
        ("pult-hw-fix-3-curve.png", "curve", None, 4, True, False),
    ]

    def run() -> None:
        w = None
        try:
            time.sleep(1.5)
            w = webview.windows[0]
            assert wait_model(bridge), "model timeout"
            for _ in range(150):
                if w.evaluate_js("!!window.__pultModel"):
                    break
                time.sleep(0.1)
            assert wait_can_write(bridge), "demo write link timeout"
            w.evaluate_js(COLLAPSE_LOG)
            log["bridge_steps"] = prime_tone_demo(bridge)
            sync_ui_from_bridge(bridge, w)
            time.sleep(0.35)
            w.evaluate_js(f"{METERS_JS}(4)")

            hwnd = find_pult_window("HW-FIX-3 capture")

            for name, _tag, sel, active, curve_only, console_fit in shots:
                w.evaluate_js(
                    f"{SHOT_SETUP_JS}({json.dumps(sel)},"
                    f"{'true' if curve_only else 'false'},"
                    f"{'true' if console_fit else 'false'})"
                )
                sync_ui_from_bridge(bridge, w)
                time.sleep(0.2)
                w.evaluate_js(f"{METERS_JS}({active})")
                time.sleep(0.15)
                verify = w.evaluate_js(f"{VERIFY_JS}({json.dumps(_tag)})")
                log["shots"][name] = {"verify": verify}
                error.extend(verify_shot(name, verify))
                path = out / name
                bmp = path.with_suffix(".bmp")
                if hwnd:
                    cap_bmp(hwnd, str(bmp))
                    bmp_to_png(bmp, path)
                    print("wrote", path)
                w.evaluate_js(
                    "(function(){var t=document.querySelector('section[data-strip=\"tone\"]');"
                    "if(t){t.classList.remove('shot-eq-curve','shot-console','shot-hpf');}"
                    "return true;})()"
                )
        except Exception as exc:
            error.append(repr(exc))
        finally:
            if error:
                log["errors"] = error
            try:
                if w is not None:
                    w.destroy()
            except Exception:
                pass
            done.set()

    webview.create_window(
        "HW-FIX-3 capture",
        url=(UI / "index.html").as_uri(),
        js_api=bridge,
        width=1200,
        height=820,
    )
    bridge.start()
    webview.start(lambda: threading.Thread(target=run, daemon=True).start(), gui="edgechromium")
    done.wait(180)
    bridge.close()
    if error:
        raise SystemExit("capture failed: " + "; ".join(error))
    return log


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("usage: capture_pult_hw_fix3_screenshots.py OUT_DIR")

    out = pathlib.Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    log = capture_all(out)
    (out / "pult-hw-fix-3-screenshot-meta.json").write_text(
        json.dumps(log, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()