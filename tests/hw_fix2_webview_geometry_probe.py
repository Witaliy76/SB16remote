"""Isolated WebView2 geometry probe for HW-FIX-2 (subprocess-friendly)."""

from __future__ import annotations

import json
import os
import pathlib
import sys
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import webview
from bridge import PultBridge
from pult_test_support import temp_settings_path
from test_pult_hw_fix2_multiband_gr import MB_GEOMETRY_JS
from webview2_check import detect_webview2_runtime

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI = ROOT / "ui"


def main() -> int:
    ok, _ = detect_webview2_runtime()
    if not ok:
        print("SKIP WebView2 runtime missing", file=sys.stderr)
        return 0

    result: dict = {"geo": None, "eval_error": None}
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
            time.sleep(0.4)
            result["geo"] = w.evaluate_js(MB_GEOMETRY_JS)
            w.evaluate_js(
                "window.__pultUi&&window.__pultUi.stopMeterPoll&&window.__pultUi.stopMeterPoll()"
            )
            time.sleep(0.2)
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
        settings_path=temp_settings_path("hw_fix2_probe"),
    )
    webview.create_window(
        "HW-FIX-2 probe",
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
    geo = result.get("geo")
    if not isinstance(geo, dict):
        print("BAD_GEO", geo, file=sys.stderr)
        return 1

    errs = []
    if geo.get("bar", {}).get("w", 0) < 12:
        errs.append(f"bar.w={geo.get('bar')}")
    if geo.get("bar", {}).get("h", 0) < 32:
        errs.append(f"bar.h={geo.get('bar')}")
    if geo.get("fill", 0) < 45:
        errs.append(f"fill={geo.get('fill')}")
    if geo.get("mb", {}).get("h", 0) < 48:
        errs.append(f"mb.h={geo.get('mb')}")
    if errs:
        print("ASSERT_FAIL", "; ".join(errs), file=sys.stderr)
        print("GEO_JSON", json.dumps(geo), file=sys.stdout)
        return 1

    print("OK hw-fix2 webview geometry", geo.get("bar"), geo.get("fill"), flush=True)
    print("GEO_JSON", json.dumps(geo), flush=True)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())