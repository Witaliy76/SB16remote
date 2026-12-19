"""HW-FIX-2 demo screenshots: multiband GR scales before/after and quality modes (PNG)."""

from __future__ import annotations

import json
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

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None  # type: ignore

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI = ROOT / "ui"
BASE = "51e32311c41eeb8e71d880a88d2f45df768b6e9e"

GEO_PROBE = r"""
(function(active, gr){
  function box(el){ if(!el) return {h:0,w:0};
    var r=el.getBoundingClientRect(); return {h:Math.round(r.height),w:Math.round(r.width)}; }
  if(!window.__pultUi||!window.__pultUi.applyMeters) return {ok:false};
  var bands=[];
  for(var i=0;i<6;i++){
    var on=i<active;
    bands.push({gr_db:on?gr[i]:0,in_db:on?-10:-120,out_db:on?-14:-120,neutral:!on});
  }
  window.__pultUi.applyMeters({
    out_peak_db:[-6,-8],
    widgets:{
      multiband:{active_bands:active,bands:bands},
      agc2:{gain_low_db:2.5,gain_high_db:-1,gain_s_low_db:0.5,gain_s_high_db:0.25},
      limiter:{gr_db:-5.5,clips_total:42},
    },
  });
  var mbSec=document.querySelector('section[data-strip="multiband"],section[data-strip="mb"]');
  var root=document.getElementById('mbMeters');
  var col=root&&root.querySelector('.gr-col');
  var bar=col&&col.querySelector('.seg-bar');
  var agcBar=document.querySelector('#agcMeters .bidir-bar');
  return {
    ok:true,
    meterFixed:!!(mbSec&&mbSec.querySelector('.meter-fixed')),
    mb:box(root), bar:box(bar), agcBar:box(agcBar),
    plist:box(mbSec&&mbSec.querySelector('.plist')),
    read:col&&col.querySelector('.m-read')?col.querySelector('.m-read').textContent:'',
  };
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
        raise SystemExit("Pillow required for PNG export: pip install Pillow")
    with Image.open(bmp) as im:
        im.save(png, format="PNG")
    bmp.unlink(missing_ok=True)


def capture(
    out_png: pathlib.Path,
    title: str,
    active: int,
    gr: list[float],
) -> dict:
    ok, _ = detect_webview2_runtime()
    if not ok:
        raise SystemExit("WebView2 missing")

    from _capture_dpi import capture as cap_bmp, find_pult_window

    bridge = PultBridge(
        demo=True,
        demo_model_version=1,
        settings_path=temp_settings_path("hw_fix2_cap"),
    )
    result: dict = {"geo": {}}

    def run() -> None:
        try:
            time.sleep(1.5)
            w = webview.windows[0]
            assert wait_model(bridge), "demo model timeout"
            for _ in range(150):
                if w.evaluate_js("!!window.__pultModel"):
                    break
                time.sleep(0.1)
            gr_json = json.dumps(gr)
            result["geo"] = w.evaluate_js(f"{GEO_PROBE}({active},{gr_json})")
            time.sleep(0.35)
            hwnd = find_pult_window(title)
            bmp = out_png.with_suffix(".bmp")
            if hwnd:
                cap_bmp(hwnd, str(bmp))
                bmp_to_png(bmp, out_png)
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
    return result


def git_file(rev: str, path: str) -> str:
    return subprocess.check_output(
        ["git", "show", f"{rev}:{path}"],
        cwd=ROOT,
        encoding="utf-8",
    )


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: capture_hw_fix2_mb_screenshots.py OUT_DIR")

    out_dir = pathlib.Path(sys.argv[1])
    out_dir.mkdir(parents=True, exist_ok=True)
    styles = UI / "styles.css"
    app_js = UI / "app.js"
    saved_css = styles.read_text(encoding="utf-8")
    saved_app = app_js.read_text(encoding="utf-8")
    probe_log = out_dir / "pult-hw-fix-2-multiband-geometry.json"

    shots = [
        ("pult-hw-fix-2-multiband-before.png", "before", 3, [-14.0, -10.0, -6.0, 0, 0, 0], True),
        ("pult-hw-fix-2-multiband-after-normal.png", "after-normal", 4, [-16.0, -12.0, -8.0, -4.0, 0, 0], False),
        ("pult-hw-fix-2-multiband-after-eco.png", "after-eco", 3, [-14.0, -10.0, -6.0, 0, 0, 0], False),
        ("pult-hw-fix-2-multiband-after-hq.png", "after-hq", 6, [-18.0, -14.0, -10.0, -8.0, -6.0, -4.0], False),
    ]
    records: dict = {}

    try:
        for name, tag, active, gr, use_base in shots:
            if use_base:
                styles.write_text(git_file(BASE, "ui/styles.css"), encoding="utf-8")
                app_js.write_text(git_file(BASE, "ui/app.js"), encoding="utf-8")
            else:
                styles.write_text(saved_css, encoding="utf-8")
                app_js.write_text(saved_app, encoding="utf-8")
            geo_wrap = capture(out_dir / name, f"HW-FIX-2 {tag}", active, gr)
            records[tag] = geo_wrap.get("geo") or {}
            print(name, json.dumps(records[tag], ensure_ascii=False))
    finally:
        styles.write_text(saved_css, encoding="utf-8")
        app_js.write_text(saved_app, encoding="utf-8")

    probe_log.write_text(json.dumps(records, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()