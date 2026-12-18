"""Real demo GUI screenshots for PULT-PARAM-FIX (no fake .perr injection)."""

from __future__ import annotations

import pathlib
import sys
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tests"))

import webview  # noqa: E402
from bridge import PultBridge  # noqa: E402
from pult_test_support import temp_settings_path  # noqa: E402
from webview2_check import detect_webview2_runtime  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI = ROOT / "ui"
MEDIA = pathlib.Path(
    r"C:\Users\plaks\AppData\Local\Cursor\AgentStores\cursor_agent_stores"
    r"\bc-48ec48ed-9930-48de-9285-8e3a21aa36ea\files\media"
)

SET_LOG_200 = r"""
(function(){
  var row = document.querySelector('.prow[data-id="tone.p1_freq"]');
  if(!row) return {ok:false, reason:'no row'};
  var inp = row.querySelector('input[type=range]');
  var ps = window.__pultUi && window.__pultUi.paramScale;
  if(!inp || !ps) return {ok:false, reason:'no slider'};
  var p = {scale:1, min:20, max:20000, step:0};
  var pos = ps.sliderPositionFromValue(200, p);
  inp.value = String(pos);
  window.__pultUi.applyAuthoritativeParams({
    param_live: { by_id: { 'tone.p1_freq': {
      value: 200, text: '200 Hz', status: 'live', error_text: ''
    }}}
  });
  row.scrollIntoView({block:'center'});
  return {
    ok: true,
    pos: parseFloat(inp.value),
    text: row.querySelector('.pval') ? row.querySelector('.pval').textContent : '',
    expectPos: 1/3
  };
})()
"""

PROBE_ADV = r"""
(function(){
  var btn = document.querySelector('#strips .adv-toggle');
  if(!btn) return {ok:false, reason:'no adv-toggle'};
  btn.click();
  return {ok:true, expanded: btn.getAttribute('aria-expanded')};
})()
"""

PROBE_LOG = r"""
(function(){
  var d = document.getElementById('logDrawer');
  if(!d) return {ok:false};
  d.classList.remove('collapsed');
  return {ok:true, collapsed: d.classList.contains('collapsed')};
})()
"""

PROBE_PENDING_ROW = r"""
(function(){
  var row = document.querySelector('.prow[data-id="tone.ls_gain"]');
  if(!row) return {ok:false, reason:'no row'};
  var inp = row.querySelector('input[type=range]');
  var pval = row.querySelector('.pval');
  var pmeta = row.querySelector('.pmeta');
  var pend = pmeta ? pmeta.querySelector('.ppend') : null;
  var pconf = pmeta ? pmeta.querySelector('.pconf') : null;
  function rect(el) {
    if(!el || !el.getBoundingClientRect) return null;
    var r = el.getBoundingClientRect();
    return {x:r.x,y:r.y,w:r.width,h:r.height};
  }
  function color(el) {
    if(!el || !window.getComputedStyle) return '';
    return window.getComputedStyle(el).color;
  }
  return {
    ok: true,
    dpr: window.devicePixelRatio || 1,
    pendingClass: row.classList.contains('param-pending'),
    slider: inp ? parseFloat(inp.value) : null,
    pval: pval ? pval.textContent : '',
    hasPmeta: !!pmeta,
    pmetaText: pmeta ? pmeta.textContent : '',
    hasPpend: !!pend,
    hasPconf: !!pconf,
    pmetaRect: rect(pmeta),
    pvalColor: color(pval ? (pval.querySelector('.pnum') || pval) : null),
    pendColor: color(pend),
  };
})()
"""


def _is_yellowish(r: int, g: int, b: int) -> bool:
    return r >= 170 and g >= 115 and b <= 150 and r >= b + 40 and g >= b


def validate_pending_probe(probe: dict) -> None:
    if not probe.get("ok") or not probe.get("pendingClass"):
        raise RuntimeError("pending row not painted: " + str(probe))
    if probe.get("slider") is None or float(probe["slider"]) < 3.0:
        raise RuntimeError("slider not at pending target: " + str(probe))
    pmeta = probe.get("pmetaText") or ""
    if "ждём запись" not in pmeta or "в модуле" not in pmeta or "0.00" not in pmeta:
        raise RuntimeError("pmeta text incomplete: " + str(probe))
    rect = probe.get("pmetaRect") or {}
    if float(rect.get("h") or 0) < 6.0:
        raise RuntimeError("pmeta row not laid out (zero height): " + str(probe))
    if not probe.get("hasPpend") or not probe.get("hasPconf"):
        raise RuntimeError("pending labels missing in pmeta: " + str(probe))


def inspect_pending_bmp(bmp_path: pathlib.Path, probe: dict | None = None) -> dict:
    """Sanity-check saved BMP for visible pending styling (yellow + pmeta region)."""
    try:
        from PIL import Image
    except ImportError:
        return {"ok": True, "skipped": "PIL missing"}

    im = Image.open(bmp_path).convert("RGB")
    w, h = im.size
    yellow = 0
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            if _is_yellowish(*im.getpixel((x, y))):
                yellow += 1
    out: dict = {"ok": yellow >= 25, "yellow_samples": yellow, "size": (w, h)}
    if not out["ok"]:
        raise RuntimeError("BMP has too few yellow pixels for pending style: " + str(out))

    if probe and probe.get("pmetaRect"):
        r = probe["pmetaRect"]
        dpr = float(probe.get("dpr") or 1)
        y0 = max(0, int(r["y"] * dpr) - 2)
        y1 = min(h, int((r["y"] + r["h"]) * dpr) + 4)
        if y1 > y0:
            strip = im.crop((0, y0, w, y1))
            px = list(strip.getdata())
            yel = sum(1 for p in px if _is_yellowish(*p))
            dark = sum(1 for p in px if sum(p) < 220 and sum(p) > 40)
            out["pmeta_strip"] = {
                "y0": y0,
                "y1": y1,
                "yellow_pixels": yel,
                "ink_pixels": dark,
            }
            if yel < 8 or dark < 40:
                raise RuntimeError(
                    "BMP pmeta strip lacks pending yellow + ink (text): " + str(out)
                )
    return out

def sync_state_js(st: dict) -> str:
    payload = __import__("json").dumps(st)
    return (
        "(function(){var st=" + payload + ";"
        "if(window.__pultUi&&window.__pultUi.applyState)window.__pultUi.applyState(st);"
        "return true;})()"
    )


def wait_model(bridge: PultBridge) -> bool:
    for _ in range(200):
        if bridge.get_model(-1):
            return True
        time.sleep(0.05)
    return False


def push_param_live(bridge: PultBridge, param_id: str, entry: dict) -> None:
    with bridge._lock:
        bridge._param_write[str(param_id)] = dict(entry)


def run_session(out_dir: pathlib.Path) -> list[str]:
    ok, _ = detect_webview2_runtime()
    if not ok:
        return ["WebView2 runtime missing — screenshots skipped"]

    from _capture_dpi import capture as cap_bmp, find_pult_window

    out_dir.mkdir(parents=True, exist_ok=True)
    bridge = PultBridge(
        demo=True,
        demo_model_version=1,
        settings_path=temp_settings_path("paramfix_shot2"),
    )
    notes: list[str] = []
    meta: dict = {}

    def runner() -> None:
        hwnd_title = "SB16 PULT demo"
        try:
            time.sleep(1.5)
            w = webview.windows[0]
            assert wait_model(bridge), "demo model timeout"
            for _ in range(150):
                if w.evaluate_js("!!window.__pultModel"):
                    break
                time.sleep(0.1)
            time.sleep(0.6)

            meters = bridge.get_meters()
            if meters:
                w.evaluate_js(
                    "window.__pultUi.applyMeters(" + __import__("json").dumps(meters) + ")"
                )
            time.sleep(0.35)
            cap_bmp(find_pult_window(hwnd_title), out_dir / "pult-param-fix-01-overview.bmp")
            meta["01"] = {"meters": bool(meters)}

            adv = w.evaluate_js(PROBE_ADV) or {}
            time.sleep(0.4)
            cap_bmp(find_pult_window(hwnd_title), out_dir / "pult-param-fix-02-tone-eq-expanded.bmp")
            meta["02"] = adv

            log200 = w.evaluate_js(SET_LOG_200) or {}
            time.sleep(0.35)
            cap_bmp(find_pult_window(hwnd_title), out_dir / "pult-param-fix-03-log-freq.bmp")
            meta["03"] = log200

            push_param_live(bridge, "tone.ls_gain", {
                "status": "pending",
                "pending": 6.0,
                "error": "",
                "error_text": "",
            })
            st = bridge.get_state()
            w.evaluate_js(sync_state_js(st))
            w.evaluate_js(
                "var r=document.querySelector('.prow[data-id=\"tone.ls_gain\"]');"
                "if(r) r.scrollIntoView({block:'center'});"
            )
            time.sleep(0.35)
            probe04 = w.evaluate_js(PROBE_PENDING_ROW) or {}
            meta["04"] = {
                "source": "bridge._param_write pending → get_state → applyState",
                "live": (st.get("param_live") or {}).get("by_id", {}).get("tone.ls_gain"),
                "probe": probe04,
            }
            validate_pending_probe(probe04)
            bmp04 = out_dir / "pult-param-fix-04-pending.bmp"
            cap_bmp(find_pult_window(hwnd_title), bmp04)
            meta["04"]["bmp"] = inspect_pending_bmp(bmp04, probe04)

            push_param_live(bridge, "tone.ls_gain", {
                "status": "rejected",
                "pending": None,
                "error": "offline",
                "error_text": "нет связи",
            })
            st2 = bridge.get_state()
            w.evaluate_js(sync_state_js(st2))
            w.evaluate_js(
                "var r=document.querySelector('.prow[data-id=\"tone.ls_gain\"]');"
                "if(r) r.scrollIntoView({block:'center'});"
            )
            time.sleep(0.3)
            cap_bmp(find_pult_window(hwnd_title), out_dir / "pult-param-fix-05-refusal.bmp")
            meta["05"] = {
                "source": "bridge._param_write rejected",
                "live": (st2.get("param_live") or {}).get("by_id", {}).get("tone.ls_gain"),
            }

            logd = w.evaluate_js(PROBE_LOG) or {}
            time.sleep(0.35)
            cap_bmp(find_pult_window(hwnd_title), out_dir / "pult-param-fix-06-log-panel.bmp")
            meta["06"] = logd

            notes.append(f"screenshots in {out_dir}")
            notes.append("meta: " + str(meta))
        except Exception as exc:  # pragma: no cover
            notes.append(f"capture failed: {exc}")
        finally:
            try:
                webview.windows[0].destroy()
            except Exception:
                pass

    webview.create_window(
        "SB16 PULT demo",
        url=(UI / "index.html").as_uri(),
        js_api=bridge,
        width=1280,
        height=900,
    )
    bridge.start()
    webview.start(lambda: threading.Thread(target=runner, daemon=True).start(), gui="edgechromium")
    bridge.close()
    return notes


def run_pending_only(out_dir: pathlib.Path) -> list[str]:
    """Recapture scene 04 only (reuse existing 01–03,05–06 unless run full session)."""
    ok, _ = detect_webview2_runtime()
    if not ok:
        return ["WebView2 runtime missing"]
    from _capture_dpi import capture as cap_bmp, find_pult_window

    out_dir.mkdir(parents=True, exist_ok=True)
    bridge = PultBridge(
        demo=True,
        demo_model_version=1,
        settings_path=temp_settings_path("paramfix_pending"),
    )
    notes: list[str] = []
    title = "SB16 PULT demo"

    def runner() -> None:
        try:
            time.sleep(1.5)
            w = webview.windows[0]
            assert wait_model(bridge), "demo model timeout"
            for _ in range(150):
                if w.evaluate_js("!!window.__pultModel"):
                    break
                time.sleep(0.1)
            push_param_live(bridge, "tone.ls_gain", {
                "status": "pending",
                "pending": 6.0,
                "error": "",
                "error_text": "",
            })
            st = bridge.get_state()
            w.evaluate_js(sync_state_js(st))
            w.evaluate_js(
                "var r=document.querySelector('.prow[data-id=\"tone.ls_gain\"]');"
                "if(r) r.scrollIntoView({block:'center'});"
            )
            time.sleep(0.4)
            probe04 = w.evaluate_js(PROBE_PENDING_ROW) or {}
            notes.append("probe04: " + str(probe04))
            validate_pending_probe(probe04)
            bmp04 = out_dir / "pult-param-fix-04-pending.bmp"
            cap_bmp(find_pult_window(title), bmp04)
            bmp_meta = inspect_pending_bmp(bmp04, probe04)
            notes.append("bmp inspect: " + str(bmp_meta))
            notes.append(f"rewrote {bmp04}")
        finally:
            try:
                webview.windows[0].destroy()
            except Exception:
                pass

    webview.create_window(title, url=(UI / "index.html").as_uri(), js_api=bridge, width=1280, height=900)
    bridge.start()
    webview.start(lambda: threading.Thread(target=runner, daemon=True).start(), gui="edgechromium")
    bridge.close()
    return notes


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--pending-only":
        for line in run_pending_only(MEDIA):
            print(line)
    else:
        for line in run_session(MEDIA):
            print(line)