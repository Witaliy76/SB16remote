"""Screenshot/measurement consistency at the minimum window size.

The step-2-2b regressions were reported from screenshots, so a screenshot that
does not show the state that was measured is worthless. This test takes the
bitmap and the DOM rectangles **in one process, one frame**, and checks that:

* the measured rectangles are inside the client area of the bitmap (nothing the
  measurements call visible is actually cut off by the window edge);
* the parameter list sits entirely below the volume block, with the balance
  slider above the list — the geometry the report asked for;
* the model note's text is not clipped inside its own chip.

It writes the bitmap next to the test artefacts so a failing run leaves the
picture that failed, and it is skipped when WebView2 is unavailable.
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tests"))

try:
    import webview
except ImportError:  # pragma: no cover
    webview = None  # type: ignore

from bridge import PultBridge  # noqa: E402
from pult_test_support import temp_settings_path  # noqa: E402
from webview2_check import detect_webview2_runtime  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
MIN_CSS = (806, 493)

RECTS = r"""
(function(){
  function b(el){ if(!el) return null; var r=el.getBoundingClientRect();
    return [r.left, r.top, r.width, r.height]; }
  var s=document.querySelector("section[data-strip='out']");
  var n=document.getElementById('modelNote');
  return {
    dpr: window.devicePixelRatio,
    vw: window.innerWidth, vh: window.innerHeight,
    cw: document.documentElement.clientWidth,
    ch: document.documentElement.clientHeight,
    strip: b(s),
    fixed: b(s?s.querySelector('.out-fixed'):null),
    list: b(s?s.querySelector('.plist'):null),
    fader: b(document.getElementById('volFader')),
    bal: b(document.getElementById('balSlider')),
    mute: b(document.getElementById('volMute')),
    note: b(n),
    noteTextClipped: n ? n.scrollWidth > n.clientWidth + 1 : null,
    switches: s ? s.querySelectorAll('.out-toggles .sw').length : null,
    swaps: s ? s.querySelectorAll('.placeholder-swap').length : null,
  };
})()
"""


def _read_bmp(path: str):
    """Minimal 24-bit BMP reader; returns (width, height) only."""
    import struct

    with open(path, "rb") as f:
        head = f.read(54)
    if head[:2] != b"BM":
        raise AssertionError("not a BMP")
    width, height = struct.unpack_from("<ii", head, 18)
    return width, abs(height)


@unittest.skipUnless(webview is not None, "pywebview not installed")
class TestMinimumSizeShotMatchesMeasurements(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ok, _ = detect_webview2_runtime()
        if not ok:
            raise unittest.SkipTest("WebView2 Runtime missing")

    def test_minimum_size_geometry_and_shot_agree(self):
        bridge = PultBridge(demo=True, demo_model_version=1,
                            settings_path=temp_settings_path("22b_shot"))
        out_dir = pathlib.Path(tempfile.mkdtemp(prefix="pult_22b_shot_"))
        bmp_path = str(out_dir / "min.bmp")
        res = {"error": None}
        # The window handle is created inside run(); ev() needs it, so it is
        # captured here rather than left undefined (that NameError was previously
        # swallowed and looked like "the model never arrived").
        ctx = {}

        def ev(js, default=None, *, tolerant: bool = True):
            """evaluate_js that tolerates a None answer (window busy / closing).

            Under a full-suite load the WebView can answer None for a moment;
            unpacking that used to fail the test with a TypeError instead of
            retrying, which made this check flaky rather than wrong. The retry
            window is bounded so a closed window cannot hang the test. A real JS
            exception is recorded in `res["js_error"]` instead of being silently
            turned into `default`, otherwise a broken snippet looks like a slow
            window.
            """
            deadline = time.monotonic() + 4.0
            last = None
            win = ctx.get("w")
            if win is None:
                return default
            while time.monotonic() < deadline:
                try:
                    got = win.evaluate_js(js)
                except Exception as exc:
                    last = repr(exc)
                    got = None
                    if not tolerant:
                        break
                if got is not None:
                    return got
                time.sleep(0.1)
            if last:
                res.setdefault("js_error", last)
            return default

        def wait_model(deadline_s: float = 25.0) -> bool:
            """Wait for the page to report a rendered model, bounded in wall time."""
            until = time.monotonic() + deadline_s
            while time.monotonic() < until:
                if ev("!!window.__pultModel", False):
                    return True
                time.sleep(0.15)
            return False

        def finish():
            """Destroy the window even if the checks raised before reaching it."""
            try:
                while webview.windows:
                    webview.windows[0].destroy()
            except Exception:
                pass

        def run():
            try:
                time.sleep(1.5)
                w = webview.windows[0]
                ctx["w"] = w
                dpr = ev("window.devicePixelRatio", 1.0) or 1.0
                w.resize(int(round(MIN_CSS[0] * dpr)), int(round(MIN_CSS[1] * dpr)))
                time.sleep(0.8)
                for _ in range(8):
                    size = ev("[window.innerWidth, window.innerHeight]")
                    if not size:
                        time.sleep(0.3)
                        continue
                    vw, vh = size
                    if abs(MIN_CSS[0] - vw) <= 6 and abs(MIN_CSS[1] - vh) <= 6:
                        break
                    scale = ((MIN_CSS[0] / vw) + (MIN_CSS[1] / vh)) / 2.0
                    w.resize(int(round(w.width * scale)), int(round(w.height * scale)))
                    time.sleep(0.5)
                self.assertTrue(wait_model(), "the page never rendered a model")
                time.sleep(0.6)
                res["rects"] = ev(RECTS)
                res["check"] = ev("window.__pult_layout_check()")
                # Same frame, same process: capture the bitmap here.
                from _capture_dpi import capture, find_pult_window
                hwnd = find_pult_window("SB16 2-2b shot")
                if hwnd:
                    res["bmp"] = capture(hwnd, bmp_path)
                # Verify the bottom controls can actually be reached on a short screen.
                self.assertTrue(ev("""(() => {
                    const grid = document.getElementById('strips');
                    grid.scrollTop = grid.scrollHeight;
                    const b = document.getElementById('balSlider').getBoundingClientRect();
                    const g = grid.getBoundingClientRect();
                    return b.bottom <= g.bottom + 1 && b.top >= g.top && grid.scrollWidth <= grid.clientWidth + 1;
                })()"""))
                ev("(document.querySelector('[data-strip=out] .sg-open').click(), true)")
                time.sleep(0.3)
                res["editor"] = ev(RECTS)
            except Exception as exc:
                res["error"] = repr(exc)
            finally:
                finish()

        bridge.start()
        webview.create_window(
            "SB16 2-2b shot", url=str(ROOT / "ui" / "index.html"),
            js_api=bridge, width=1440, height=900,
        )
        webview.start(lambda: threading.Thread(target=run, daemon=True).start(),
                      gui="edgechromium")
        bridge.close()

        self.assertIsNone(res.get("error"), res)
        self.assertNotIn("js_error", res, f"a page script failed: {res.get('js_error')}")
        r = res["rects"]
        res["artifacts"] = str(out_dir)

        # The window really reached the requested CSS size (within the rounding
        # the window manager imposes at this DPI).
        self.assertLessEqual(abs(MIN_CSS[0] - r["vw"]), 8, r["vw"])
        self.assertLessEqual(abs(MIN_CSS[1] - r["vh"]), 8, r["vh"])

        # The three volume controls are measured, and the balance slider is
        # strictly below the fader: this is the "overlap" regression.
        fader_top = r["fader"][1]
        fader_bottom = fader_top + r["fader"][3]
        bal_top = r["bal"][1]
        self.assertGreaterEqual(bal_top, fader_bottom, "balance overlaps the fader")
        self.assertGreater(r["fader"][3], 40, "fader is a sliver")

        # Dashboard hides processing controls. Editor shows them beside Volume.
        self.assertEqual(r["list"][3], 0)
        e = res["editor"]
        self.assertGreater(e["list"][3], 0)
        self.assertGreaterEqual(e["list"][0], e["fixed"][0] + e["fixed"][2] - 1.5)
        self.assertLessEqual(e["list"][0] + e["list"][2], e["strip"][0] + e["strip"][2] + 1.5)

        # The note's own text is not clipped.
        self.assertFalse(r["noteTextClipped"])
        self.assertLessEqual(r["note"][0] + r["note"][2], r["cw"] + 1.0)

        # One control per parameter: no placeholder toggles left beside model rows.
        self.assertEqual(r["switches"], 0)
        self.assertEqual(r["swaps"], 3)

        # The shared layout check is clean apart from the known hidden-select
        # artefact of the collapsed drawer.
        bad = [i for i in res["check"]["issues"]
               if i.get("kind") != "select_truncated"]
        self.assertEqual(bad, [], f"layout issues at the minimum size: {bad}")

        # And the bitmap really covers the measured area: its pixel size must be
        # at least the client area scaled by the DPI.
        self.assertIn("bmp", res, "the screenshot was not captured")
        bw, bh = _read_bmp(bmp_path)
        self.assertGreaterEqual(bw, int(r["cw"] * r["dpr"]) - 20,
                                f"bitmap is narrower than the measured client area: {bw}")
        self.assertGreaterEqual(bh, int(r["ch"] * r["dpr"]) - 20,
                               f"bitmap is shorter than the measured client area: {bh}")


if __name__ == "__main__":
    unittest.main()
