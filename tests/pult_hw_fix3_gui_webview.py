"""HW-FIX-3 packet item 8: demo WebView2 + bridge set_param (authorized demo)."""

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
from webview2_check import detect_webview2_runtime


class _GuiBridge(PultBridge):
    """Demo bridge with one injectable reject path for packet item 8 (test-only)."""

    def set_param(self, param_id, value):  # type: ignore[override]
        try:
            if str(param_id) == "tone.ls_gain" and float(value) == 99.0:
                with self._lock:
                    self._reject_param_write_unlocked("tone.ls_gain", "rejected")
                return {"ok": False, "reason": "rejected", "id": "tone.ls_gain"}
        except (TypeError, ValueError):
            pass
        return super().set_param(param_id, value)

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI = ROOT / "ui"

CHECK_DOM = r"""
(function(){
  var ui=window.__pultUi;
  if(!ui) return {ok:false};
  var g=document.querySelector('.prow.eq-gain-row[data-id="tone.ls_gain"] .pval');
  var m=ui.toneEqAcceptanceMetrics?ui.toneEqAcceptanceMetrics():null;
  var spread=m&&m.curveYSpread!=null?m.curveYSpread:0;
  return {
    ok:true,
    gainText:g?g.textContent:'',
    curveSpread:spread,
    hpf:!!document.querySelector('.prow[data-id="tone.hpf_on"] .pchip')
  };
})()
"""


def main() -> int:
    ok, _ = detect_webview2_runtime()
    if not ok:
        print("SKIP WebView2 runtime missing", file=sys.stderr)
        return 0

    bridge_holder: dict = {"b": None}
    result: dict = {}
    done = threading.Event()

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
            st = b.get_state()
            link = st.get("link") or {}
            if not link.get("can_write"):
                for _ in range(80):
                    time.sleep(0.1)
                    st = b.get_state()
                    if (st.get("link") or {}).get("can_write"):
                        break
            steps = []
            r1 = b.set_param("tone.ls_gain", 2.5)
            steps.append(("set_gain", r1))
            w.evaluate_js("window.__pultUi.selectToneEq('p3')")
            r2 = b.set_param("tone.p3_freq", 420.0)
            steps.append(("set_freq", r2))
            r3 = b.set_param("tone.hpf_on", 0)
            steps.append(("bool_hpf", r3))
            r4 = b.set_param("tone.ls_gain", 99.0)
            steps.append(("reject_gain", r4))
            for _ in range(40):
                b.set_param("tone.p3_gain", 4.0 + (_ % 3))
                time.sleep(0.05)
            spread = 0.0
            for _ in range(50):
                time.sleep(0.08)
                m = w.evaluate_js(
                    "(function(){var u=window.__pultUi;"
                    "return u&&u.toneEqAcceptanceMetrics?u.toneEqAcceptanceMetrics():null;})()"
                )
                if m and float(m.get("curveYSpread") or 0) >= 6:
                    spread = float(m["curveYSpread"])
                    break
            steps.append(("curve_spread", spread))
            b.demo_action("unplug")
            time.sleep(0.2)
            b.demo_action("replug")
            for _ in range(100):
                time.sleep(0.1)
                ready = w.evaluate_js(
                    "!!window.__pultModel&&!!document.querySelector("
                    "'section[data-strip=\"tone\"] .eq-fixed')"
                )
                if ready:
                    break
            time.sleep(0.4)
            dom = w.evaluate_js(CHECK_DOM)
            result["steps"] = steps
            result["dom"] = dom
            result["ok"] = bool(dom and dom.get("ok"))
            if spread < 6 or (dom and dom.get("curveSpread", 0) < 6):
                result["ok"] = False
            if not r1.get("ok") or not r2.get("ok") or not r3.get("ok"):
                result["ok"] = False
            if r4.get("ok"):
                result["ok"] = False
            keep = w.evaluate_js(
                '!!document.querySelector(\'section[data-strip="tone"] .eq-fixed\')'
            )
            if not keep:
                result["ok"] = False
        except Exception as exc:
            result["error"] = repr(exc)
            result["ok"] = False
        finally:
            if w is not None:
                try:
                    w.destroy()
                except Exception:
                    pass
            done.set()

    bridge = _GuiBridge(
        demo=True,
        demo_model_version=1,
        v1_handshake=True,
        settings_path=temp_settings_path("hw_fix3_gui"),
    )
    bridge_holder["b"] = bridge
    webview.create_window("HW-FIX-3 gui", url=(UI / "index.html").as_uri(), js_api=bridge, width=1200, height=820)
    bridge.start()
    webview.start(lambda: threading.Thread(target=run, daemon=True).start(), gui="edgechromium")
    done.wait(120)
    bridge.close()

    if result.get("ok"):
        print("OK hw-fix3 gui webview", json.dumps(result, ensure_ascii=False))
        os._exit(0)
    print("FAIL", json.dumps(result, ensure_ascii=False), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())