"""HW-FIX-2 demo screenshots: multiband GR scales before/after and quality modes."""

from __future__ import annotations

import pathlib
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
BASE = "51e32311c41eeb8e71d880a88d2f45df768b6e9e"


def meters_js(active: int, gr: list[float]) -> str:
    bands = []
    for i in range(6):
        on = i < active
        g = gr[i] if on else 0.0
        bands.append(
            f"{{gr_db:{g},in_db:{-10.0 if on else -120},"
            f"out_db:{-14.0 if on else -120},neutral:{str(not on).lower()}}}"
        )
    grs = ",".join(bands)
    return f"""
(function(){{
  if(!window.__pultUi||!window.__pultUi.applyMeters) return {{ok:false}};
  window.__pultUi.applyMeters({{
    out_peak_db:[-6,-8],
    widgets:{{
      multiband:{{active_bands:{active},bands:[{grs}]}},
      agc2:{{gain_low_db:2.5,gain_high_db:-1,gain_s_low_db:0.5,gain_s_high_db:0.25}},
      limiter:{{gr_db:-5.5,clips_total:42}},
    }},
  }});
  return {{ok:true}};
}})()
"""


def wait_model(bridge: PultBridge) -> bool:
    for _ in range(200):
        if bridge.get_model(-1):
            return True
        time.sleep(0.05)
    return False


def capture(out: pathlib.Path, title: str, active: int, gr: list[float]) -> None:
    ok, _ = detect_webview2_runtime()
    if not ok:
        raise SystemExit("WebView2 missing")

    from _capture_dpi import capture as cap_bmp, find_pult_window

    bridge = PultBridge(
        demo=True,
        demo_model_version=1,
        settings_path=temp_settings_path("hw_fix2_cap"),
    )

    def run() -> None:
        try:
            time.sleep(1.5)
            w = webview.windows[0]
            assert wait_model(bridge), "demo model timeout"
            for _ in range(150):
                if w.evaluate_js("!!window.__pultModel"):
                    break
                time.sleep(0.1)
            w.evaluate_js(meters_js(active, gr))
            time.sleep(0.35)
            hwnd = find_pult_window(title)
            if hwnd:
                cap_bmp(hwnd, str(out))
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


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: capture_hw_fix2_mb_screenshots.py OUT_DIR")

    out_dir = pathlib.Path(sys.argv[1])
    out_dir.mkdir(parents=True, exist_ok=True)
    styles = UI / "styles.css"
    saved = styles.read_text(encoding="utf-8")

    def shot(name: str, active: int, gr: list[float]) -> pathlib.Path:
        p = out_dir / name
        capture(p, f"HW-FIX-2 {name}", active, gr)
        return p

    try:
        base_css = subprocess.check_output(
            ["git", "show", f"{BASE}:ui/styles.css"],
            cwd=ROOT,
            encoding="utf-8",
        )
        styles.write_text(base_css, encoding="utf-8")
        shot(
            "pult-hw-fix-2-multiband-before.bmp",
            3,
            [-14.0, -10.0, -6.0, 0, 0, 0],
        )
        styles.write_text(saved, encoding="utf-8")
        shot(
            "pult-hw-fix-2-multiband-after-normal.bmp",
            4,
            [-16.0, -12.0, -8.0, -4.0, 0, 0],
        )
        shot(
            "pult-hw-fix-2-multiband-after-eco.bmp",
            3,
            [-14.0, -10.0, -6.0, 0, 0, 0],
        )
        shot(
            "pult-hw-fix-2-multiband-after-hq.bmp",
            6,
            [-18.0, -14.0, -10.0, -8.0, -6.0, -4.0],
        )
    finally:
        styles.write_text(saved, encoding="utf-8")


if __name__ == "__main__":
    main()