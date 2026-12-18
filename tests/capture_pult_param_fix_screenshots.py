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
  return {
    ok: true,
    pendingClass: row.classList.contains('param-pending'),
    slider: inp ? parseFloat(inp.value) : null,
    pval: pval ? pval.textContent : '',
    hasPpend: !!row.querySelector('.ppend'),
    hasPconf: !!row.querySelector('.pconf'),
  };
})()
"""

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
            if not probe04.get("ok") or not probe04.get("pendingClass"):
                raise RuntimeError("pending row not painted: " + str(probe04))
            if probe04.get("slider") is None or float(probe04["slider"]) < 3.0:
                raise RuntimeError("slider not at pending target: " + str(probe04))
            if not probe04.get("hasPpend"):
                raise RuntimeError("pending label missing: " + str(probe04))
            cap_bmp(find_pult_window(hwnd_title), out_dir / "pult-param-fix-04-pending.bmp")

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
            if not probe04.get("ok") or float(probe04.get("slider") or 0) < 3.0:
                raise RuntimeError("pending UI not ready: " + str(probe04))
            cap_bmp(find_pult_window(title), out_dir / "pult-param-fix-04-pending.bmp")
            notes.append(f"rewrote {out_dir / 'pult-param-fix-04-pending.bmp'}")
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