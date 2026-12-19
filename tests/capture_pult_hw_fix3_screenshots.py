"""HW-FIX-3 screenshots — log collapsed, 1200×820, real demo EQ_CURVE + bridge writes."""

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
from pult_hw_fix3_demo_tone import prime_tone_demo, wait_can_write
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
  if(d){ d.classList.add('collapsed'); d.style.display='none'; }
  var p=document.getElementById('demoPanel');
  if(p) p.classList.add('hidden');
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

METRICS_JS = r"""
(function(){
  var ui=window.__pultUi;
  if(!ui||!ui.toneEqGeometry) return {ok:false,reason:'no hooks'};
  var g=ui.toneEqGeometry();
  var a=g&&g.acceptance;
  var ls=document.querySelector('.prow.eq-gain-row[data-id="tone.ls_gain"] .pval');
  return {
    ok:true,
    geo:g,
    acceptance:a,
    lsGainText:ls?ls.textContent:'',
    fail:[
      !g||g.plot.h<100?'plot_short':null,
      a&&a.plotOverlapsX?'x_overlap':null,
      a&&a.plotOverlapsBtns?'btn_overlap':null,
      a&&a.curveYSpread<6?'flat_curve':null,
      a&&!a.gainValReadable?'gain_unreadable':null,
      a&&a.detailClipped?'detail_clipped':null,
    ].filter(Boolean)
  };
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
        ("pult-hw-fix-3-console.png", "HW-FIX-3 console", None, 4),
        ("pult-hw-fix-3-band-p3.png", "HW-FIX-3 P3", "p3", 4),
        ("pult-hw-fix-3-ls.png", "HW-FIX-3 LS", "ls", 4),
        ("pult-hw-fix-3-hpf-lpf.png", "HW-FIX-3 HPF", "hpf", 4),
        ("pult-hw-fix-3-curve.png", "HW-FIX-3 curve", "p3", 4),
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
            for pid, val in [("tone.hpf_freq", 80.0), ("tone.lpf_freq", 12000.0)]:
                log["bridge_steps"].append((pid, bridge.set_param(pid, val)))
                time.sleep(0.1)
            time.sleep(0.35)
            w.evaluate_js(f"{METERS_JS}(4)")

            win_title = "HW-FIX-3 capture"
            hwnd = find_pult_window(win_title)
            if not hwnd:
                hwnd = find_pult_window("HW-FIX-3")

            for name, _title, sel, active in shots:
                if sel:
                    w.evaluate_js(f"window.__pultUi.selectToneEq({json.dumps(sel)})")
                    w.evaluate_js(
                        "(function(){var h=document.querySelector("
                        "'section[data-strip=\"tone\"] .eq-fixed');"
                        "if(h)h.scrollTop=h.scrollHeight;return !!h;})()"
                    )
                time.sleep(0.25)
                w.evaluate_js(f"{METERS_JS}({active})")
                time.sleep(0.15)
                meta = w.evaluate_js(METRICS_JS)
                log["shots"][name] = meta
                if not meta or meta.get("fail"):
                    error.append(f"{name}: {meta}")
                bar_chk = w.evaluate_js(
                    "(function(){var mb=document.getElementById('mbMeters');"
                    "if(!mb)return {ok:false};"
                    "var bar=mb.querySelector('.gr-col:not(.neutral) .seg-bar');"
                    "var r=bar?bar.getBoundingClientRect():{width:0};"
                    "return {ok:true,sw:mb.scrollWidth,cw:mb.clientWidth,w:r.width,six:mb.classList.contains('mb-six-bands')};})()"
                )
                log["shots"][name]["mb"] = bar_chk
                if bar_chk and (bar_chk.get("sw", 0) > bar_chk.get("cw", 0) + 1):
                    error.append(f"{name}: mb scroll")
                path = out / name
                bmp = path.with_suffix(".bmp")
                if hwnd:
                    cap_bmp(hwnd, str(bmp))
                    bmp_to_png(bmp, path)
                    print("wrote", path)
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