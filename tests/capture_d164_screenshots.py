"""Capture D-164 before/after screenshots in demo mode (WebView2 + PrintWindow)."""

from __future__ import annotations

import pathlib
import shutil
import subprocess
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
BASE = "99588760c85b3ed9067378dac9c6a910e822cd25"

TICK = """
(function(){
  function agc(){ var el=document.querySelector("#strips .agc-meters .m-read"); return el?el.textContent:null; }
  var before = agc();
  if(window.__pultUi && window.__pultUi.applyMeters){
    window.__pultUi.applyMeters({
      out_peak_db:[-6,-8],
      widgets:{
        agc2:{gain_low_db:2.5,gain_high_db:-1,gain_s_low_db:0.5,gain_s_high_db:0.25},
        multiband:{
          active_bands:3,
          bands:[
            {gr_db:-4,in_db:-10,out_db:-14,neutral:false},
            {gr_db:-3,in_db:-9,out_db:-12,neutral:false},
            {gr_db:-2,in_db:-8,out_db:-10,neutral:false},
            {gr_db:0,in_db:-120,out_db:-120,neutral:true},
            {gr_db:0,in_db:-120,out_db:-120,neutral:true},
            {gr_db:0,in_db:-120,out_db:-120,neutral:true},
          ],
        },
        limiter:{gr_db:-5.5,clips_total:42},
      },
    });
  }
  return {before:before, after:agc()};
})()
"""


def wait_model(bridge: PultBridge) -> bool:
    for _ in range(200):
        if bridge.get_model(-1):
            return True
        time.sleep(0.05)
    return False


def capture(out: pathlib.Path, title: str) -> str:
    ok, _ = detect_webview2_runtime()
    if not ok:
        raise SystemExit("WebView2 runtime missing")

    from _capture_dpi import capture as cap_bmp, find_pult_window

    bridge = PultBridge(
        demo=True,
        demo_model_version=1,
        settings_path=temp_settings_path("d164_shot"),
    )
    result = {"agc": "", "error": None}

    def run():
        try:
            time.sleep(1.5)
            w = webview.windows[0]
            assert wait_model(bridge), "demo model never arrived"
            for _ in range(150):
                if w.evaluate_js("!!window.__pultModel"):
                    break
                time.sleep(0.1)
            time.sleep(0.8)
            result["agc"] = w.evaluate_js(TICK) or ""
            time.sleep(0.2)
            hwnd = find_pult_window(title)
            if hwnd:
                cap_bmp(hwnd, str(out))
        except Exception as exc:  # pragma: no cover
            result["error"] = repr(exc)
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
    if result["error"]:
        raise RuntimeError(result["error"])
    return str(result["agc"])


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: capture_d164_screenshots.py MEDIA_DIR")

    media = pathlib.Path(sys.argv[1])
    media.mkdir(parents=True, exist_ok=True)
    before_bmp = media / "d164-meter-display-before.bmp"
    after_bmp = media / "d164-meter-display-after.bmp"
    app = UI / "app.js"
    saved = app.read_text(encoding="utf-8")
    backup = UI / "app.js.d164-work"

    try:
        backup.write_text(saved, encoding="utf-8")
        broken = subprocess.check_output(
            ["git", "show", f"{BASE}:ui/app.js"],
            cwd=ROOT,
            encoding="utf-8",
        )
        # Test hooks only on the broken base (no renderModel fix).
        broken = broken.replace(
            "  window.__pultUi = {\n    renderModel: renderModel,\n    applyState: applyState,\n  };",
            "  window.__pultUi = {\n    renderModel: renderModel,\n    applyState: applyState,\n    applyMeters: applyMeters,\n    applyModelSummary: applyModelSummary,\n  };",
        )
        app.write_text(broken, encoding="utf-8")
        agc_before = capture(before_bmp, "D-164 before")
        app.write_text(saved, encoding="utf-8")
        agc_after = capture(after_bmp, "D-164 after")
        print("before", agc_before, before_bmp)
        print("after", agc_after, after_bmp)
    finally:
        if backup.is_file():
            app.write_text(backup.read_text(encoding="utf-8"), encoding="utf-8")
            backup.unlink()


if __name__ == "__main__":
    main()