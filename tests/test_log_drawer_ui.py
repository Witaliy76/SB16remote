"""WebView2 checks for log drawer filter/pause (isolated subprocess)."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import threading
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    import webview
except ImportError:  # pragma: no cover
    webview = None  # type: ignore

from bridge import PultBridge  # noqa: E402
from pult_test_support import temp_settings_path  # noqa: E402
from webview2_check import detect_webview2_runtime  # noqa: E402

_CHILD_ENV = "PULT_LOG_DRAWER_CHILD"


def _run_webview_checks() -> dict:
    bridge = PultBridge(demo=True, settings_path=temp_settings_path("log_drawer"))
    results: dict = {}

    def run_checks():
        try:
            time.sleep(1.5)
            win = webview.windows[0]

            def js(code: str):
                return win.evaluate_js(code)

            ready = False
            for _ in range(40):
                if js("typeof window.__pultLog") == "object":
                    ready = True
                    break
                time.sleep(0.1)
            if not ready:
                raise AssertionError("UI script did not expose __pultLog")

            # Temp settings start collapsed; the drawer must be open to render.
            if not js("window.__pultLog.isOpen()"):
                js("document.getElementById('logToggle').click()")
                time.sleep(0.25)
            if not js("window.__pultLog.isOpen()"):
                raise AssertionError("drawer did not open")

            with bridge._lock:
                bridge._append_log("LOG", "alpha-plain")
                bridge._append_log("WARN", "beta-warn")
                bridge._append_log("ERROR", "gamma-error")

            for _ in range(30):
                if int(js("window.__pultLog.getDomCount()") or 0) >= 3:
                    break
                time.sleep(0.15)
            if int(js("window.__pultLog.getDomCount()") or 0) < 3:
                payload = json.dumps(bridge.get_logs(0)["lines"])
                js("window.__pultLog.ingestLines(" + payload + ")")
                time.sleep(0.1)

            dom = int(js("window.__pultLog.getDomCount()") or 0)
            results["dom"] = dom
            if dom < 3:
                raise AssertionError(f"dom={dom}")

            js('document.getElementById("logLevel").value = "error"')
            js(
                "document.getElementById('logLevel').dispatchEvent("
                "new Event('change'))"
            )
            time.sleep(0.2)
            visible_errors = int(
                js(
                    """
                    (function(){
                      var n=0, kids=document.getElementById('logBody').children;
                      for (var i=0;i<kids.length;i++){
                        if (!kids[i].classList.contains('hidden')) n++;
                      }
                      return n;
                    })()
                    """
                )
                or 0
            )
            results["visible_errors"] = visible_errors
            if visible_errors < 1:
                raise AssertionError(f"visible_errors={visible_errors}")

            js('document.getElementById("logLevel").value = "all"')
            js(
                "document.getElementById('logLevel').dispatchEvent("
                "new Event('change'))"
            )
            js('document.getElementById("logSearch").value = "beta"')
            js(
                "document.getElementById('logSearch').dispatchEvent("
                "new Event('input'))"
            )
            time.sleep(0.2)
            visible_search = int(
                js(
                    """
                    (function(){
                      var n=0, kids=document.getElementById('logBody').children;
                      for (var i=0;i<kids.length;i++){
                        if (!kids[i].classList.contains('hidden')) n++;
                      }
                      return n;
                    })()
                    """
                )
                or 0
            )
            results["visible_search"] = visible_search
            if visible_search != 1:
                raise AssertionError(f"visible_search={visible_search}")

            js('document.getElementById("logSearch").value = ""')
            js(
                "document.getElementById('logSearch').dispatchEvent("
                "new Event('input'))"
            )
            js("document.getElementById('logPause').click()")
            time.sleep(0.15)
            if not js("window.__pultLog.getPaused()"):
                raise AssertionError("pause not active")

            before_seq = int(js("window.__pultLog.getLastSeq()") or 0)
            with bridge._lock:
                for i in range(5):
                    bridge._append_log("LOG", f"paused-{i}")
            extra = bridge.get_logs(before_seq)["lines"]
            js("window.__pultLog.ingestLines(" + json.dumps(extra) + ")")
            time.sleep(0.15)
            arrived = int(js("window.__pultLog.getPausedArrived()") or 0)
            results["paused_arrived"] = arrived
            if arrived < 5:
                raise AssertionError(f"paused_arrived={arrived}")

            js("document.getElementById('logPause').click()")
            time.sleep(0.15)
            if js("window.__pultLog.getPaused()"):
                raise AssertionError("still paused")
            if int(js("window.__pultLog.getPausedArrived()") or 0) != 0:
                raise AssertionError("paused count not cleared")

            js("document.getElementById('logToggle').click()")
            time.sleep(0.25)
            if js("window.__pultLog.isOpen()"):
                raise AssertionError("drawer did not collapse")
            js("document.getElementById('logToggle').click()")
            time.sleep(0.3)
            if not js("window.__pultLog.isOpen()"):
                raise AssertionError("drawer did not reopen")
            results["drawer_toggled"] = True

            # ---- pause freezes the view even with a full DOM buffer ----
            seq0 = int(js("window.__pultLog.getLastSeq()") or 0)
            fill = [
                {
                    "seq": seq0 + i + 1,
                    "ts": "00:00:00",
                    "level": "LOG",
                    "text": f"fill-{i}",
                    "raw": None,
                }
                for i in range(2100)
            ]
            js("window.__pultLog.ingestLines(" + json.dumps(fill) + ")")
            time.sleep(0.2)
            dom_full = int(js("window.__pultLog.getDomCount()") or 0)
            results["dom_full"] = dom_full
            if dom_full != 2000:
                raise AssertionError(f"dom_full={dom_full}")
            evicted_before = int(js("window.__pultLog.getEvicted()") or 0)
            if evicted_before < 100:
                raise AssertionError(f"evicted_before={evicted_before}")

            js("document.getElementById('logPause').click()")
            time.sleep(0.15)
            top_seq = int(js("window.__pultLog.getTopSeq()") or 0)
            scroll_top = float(js("window.__pultLog.getScrollTop()") or 0)
            seq1 = int(js("window.__pultLog.getLastSeq()") or 0)
            more = [
                {
                    "seq": seq1 + i + 1,
                    "ts": "00:00:01",
                    "level": "ERROR",
                    "text": f"while-paused-{i}",
                    "raw": None,
                }
                for i in range(300)
            ]
            js("window.__pultLog.ingestLines(" + json.dumps(more) + ")")
            time.sleep(0.2)
            results["paused"] = {
                "dom": int(js("window.__pultLog.getDomCount()") or 0),
                "top": int(js("window.__pultLog.getTopSeq()") or 0),
                "scroll": float(js("window.__pultLog.getScrollTop()") or 0),
                "arrived": int(js("window.__pultLog.getPausedArrived()") or 0),
                "queued": int(js("window.__pultLog.getQueued()") or 0),
                "label": js("window.__pultLog.getPausedLabel()"),
            }
            if results["paused"]["dom"] != dom_full:
                raise AssertionError(f"paused dom changed: {results['paused']}")
            if results["paused"]["top"] != top_seq:
                raise AssertionError(f"paused top moved: {results['paused']}")
            if abs(results["paused"]["scroll"] - scroll_top) > 0.5:
                raise AssertionError(f"paused scroll moved: {results['paused']}")
            if results["paused"]["queued"] < 200:
                raise AssertionError(f"paused queued: {results['paused']}")

            # Text search still works on the frozen view (DOM is not rebuilt).
            js('document.getElementById("logSearch").value = "fill-19"')
            js(
                "document.getElementById('logSearch').dispatchEvent("
                "new Event('input'))"
            )
            time.sleep(0.15)
            visible_frozen = int(js("window.__pultLog.getVisibleCount()") or 0)
            results["visible_frozen"] = visible_frozen
            if visible_frozen < 1:
                raise AssertionError("search broken on frozen view")
            js('document.getElementById("logSearch").value = ""')
            js(
                "document.getElementById('logSearch').dispatchEvent("
                "new Event('input'))"
            )
            time.sleep(0.1)
            if int(js("window.__pultLog.getVisibleCount()") or 0) != dom_full:
                raise AssertionError("clearing search did not restore the view")

            # Resume applies the queued batch in one go and jumps to the end.
            js("document.getElementById('logPause').click()")
            time.sleep(0.3)
            results["resumed"] = {
                "dom": int(js("window.__pultLog.getDomCount()") or 0),
                "top": int(js("window.__pultLog.getTopSeq()") or 0),
                "queued": int(js("window.__pultLog.getQueued()") or 0),
                "at_bottom": bool(
                    js(
                        "(function(){var b=document.getElementById('logBody');"
                        "return b.scrollHeight-b.scrollTop-b.clientHeight<10;})()"
                    )
                ),
            }
            if results["resumed"]["dom"] > 2000:
                raise AssertionError(f"resume overflow: {results['resumed']}")
            if results["resumed"]["top"] <= top_seq:
                raise AssertionError(f"resume did not advance: {results['resumed']}")
            if results["resumed"]["queued"] != 0:
                raise AssertionError(f"queue not drained: {results['resumed']}")
            if not results["resumed"]["at_bottom"]:
                raise AssertionError(f"resume not at end: {results['resumed']}")

            # ---- a get_logs reply that started before "Очистить" ----
            gen = int(js("window.__pultLog.getGeneration()") or 0)
            late = json.dumps(
                [
                    {
                        "seq": 999999,
                        "ts": "00:00:02",
                        "level": "ERROR",
                        "text": "late-line",
                        "raw": None,
                    }
                ]
            )
            js("document.getElementById('logClear').click()")
            time.sleep(0.35)
            applied = js(
                "window.__pultLog.applyReply({lines:" + late + ", last_seq:999999}, "
                + str(gen)
                + ")"
            )
            time.sleep(0.15)
            results["late_reply"] = {
                "applied": bool(applied),
                "dom": int(js("window.__pultLog.getDomCount()") or 0),
            }
            if results["late_reply"]["applied"]:
                raise AssertionError("late reply was applied after clear")
            if results["late_reply"]["dom"] != 0:
                raise AssertionError(f"late reply re-added lines: {results['late_reply']}")

            # Title never carries the drop counter; the label does, and resets.
            title = js("window.__pultLog.getTitle()") or ""
            label_after_clear = js("window.__pultLog.getEvictedLabel()") or ""
            results["title"] = title
            results["label_after_clear"] = label_after_clear
            if "−" in title or "вытеснено" in title:
                raise AssertionError(f"title still carries the counter: {title}")
            if label_after_clear != "":
                raise AssertionError(f"evicted label not reset: {label_after_clear}")

            results["ok"] = True
        except Exception as e:  # pragma: no cover
            results["error"] = repr(e)
        finally:
            try:
                webview.windows[0].destroy()
            except Exception:
                pass

    def on_start():
        threading.Thread(target=run_checks, daemon=True).start()

    webview.create_window(
        "SB16 4a log drawer",
        url=(ROOT / "ui" / "index.html").as_uri(),
        js_api=bridge,
        width=960,
        height=720,
    )
    # Only the deterministic lines supplied above may enter this drawer.
    # Starting the synthetic audio transport injects asynchronous logs.
    webview.start(on_start, gui="edgechromium")
    bridge.close()
    return results


@unittest.skipUnless(webview is not None, "pywebview not installed")
class TestLogDrawerUi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ok, _ = detect_webview2_runtime()
        if not ok:
            raise unittest.SkipTest("WebView2 Runtime missing")

    def test_filter_pause_incremental(self):
        # pywebview.start() is once-per-process; run body in a child so the
        # suite can still host test_volume_ui_events in the parent.
        if os.environ.get(_CHILD_ENV) == "1":
            results = _run_webview_checks()
            self.assertIsNone(results.get("error"), results)
            self.assertTrue(results.get("ok"), results)
            return

        env = os.environ.copy()
        env[_CHILD_ENV] = "1"
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        # Discover loads this as top-level `test_log_drawer_ui` (cwd=repo root, -s tests).
        mod = "test_log_drawer_ui"
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "unittest",
                f"{mod}.TestLogDrawerUi.test_filter_pause_incremental",
            ],
            cwd=str(ROOT / "tests"),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            self.fail(
                "child webview log-drawer test failed\n"
                f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
            )


if __name__ == "__main__":
    unittest.main()
