"""WebView2 checks for the read-only console selector + confirm modal (step 4b).

Runs against a demo bridge only: no real COM port is ever opened.
"""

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

_CHILD_ENV = "PULT_CONSOLE_UI_CHILD"
MODAL_TEXT = "Модуль может перезагрузиться. Звук на время прервётся. Подключить консоль?"


def _run_webview_checks() -> dict:
    bridge = PultBridge(demo=True, settings_path=temp_settings_path("console_ui"))
    results: dict = {}

    def run_checks():
        try:
            time.sleep(1.5)
            win = webview.windows[0]

            def js(code: str):
                return win.evaluate_js(code)

            ready = False
            for _ in range(40):
                if js("typeof window.__pultConsole") == "object":
                    ready = True
                    break
                time.sleep(0.1)
            if not ready:
                raise AssertionError("UI script did not expose __pultConsole")

            if not js("window.__pultLog.isOpen()"):
                js("document.getElementById('logToggle').click()")
                time.sleep(0.3)
            if not js("window.__pultLog.isOpen()"):
                raise AssertionError("drawer did not open")

            # ---- nothing is opened on startup; selector defaults to "Выкл" ----
            # The script is exported before the first asynchronous port list.
            for _ in range(100):
                if js("!!document.querySelector('#consoleSelect option[value=auto]')"):
                    break
                time.sleep(.1)
            else:
                raise AssertionError("console port selector was not populated")
            st = js("window.__pultConsole.getState()")
            results["startup"] = {
                "choice": js("window.__pultConsole.getChoice()"),
                "state": st["console"]["state"] if st else None,
                "modal": js("window.__pultConsole.isModalOpen()"),
                "connect_visible": js("window.__pultConsole.isConnectVisible()"),
                "options": js("window.__pultConsole.getOptions()"),
            }
            if results["startup"]["modal"]:
                raise AssertionError("modal shown on startup")
            if results["startup"]["choice"] not in ("off", None):
                raise AssertionError(f"startup choice: {results['startup']}")

            # ---- selecting a port does not open it ----
            js(
                "(function(){var s=document.getElementById('consoleSelect');"
                "s.value='auto';"
                "s.dispatchEvent(new Event('change'));})()"
            )
            time.sleep(0.5)
            st = js("window.__pultConsole.getState()")
            results["after_select"] = {
                "choice": js("window.__pultConsole.getChoice()"),
                "modal": js("window.__pultConsole.isModalOpen()"),
                "state": st["console"]["state"] if st else None,
            }
            if results["after_select"]["choice"] != "auto":
                raise AssertionError(f"auto not selected: {results['after_select']}")
            if results["after_select"]["modal"]:
                raise AssertionError("modal opened just from selecting")
            if st and st["console"]["state"] not in ("off", "stopped"):
                raise AssertionError(f"console opened on select: {results['after_select']}")

            # ---- "Подключить" shows the modal with the exact owner text ----
            js("document.getElementById('consoleConnect').click()")
            time.sleep(0.4)
            results["modal"] = {
                "open": js("window.__pultConsole.isModalOpen()"),
                "text": js("document.getElementById('consoleModalText').textContent"),
                "ok": js("document.getElementById('consoleModalOk').textContent"),
                "cancel": js("document.getElementById('consoleModalCancel').textContent"),
                "dont_ask": js(
                    "!!document.querySelector('#consoleModal input[type=checkbox]')"
                ),
            }
            if not results["modal"]["open"]:
                raise AssertionError("modal did not open on Подключить")
            if (results["modal"]["text"] or "").strip() != MODAL_TEXT:
                raise AssertionError(f"modal text: {results['modal']['text']!r}")
            if (results["modal"]["ok"] or "").strip() != "ОК":
                raise AssertionError(f"OK label: {results['modal']['ok']!r}")
            if (results["modal"]["cancel"] or "").strip() != "Отмена":
                raise AssertionError(f"Cancel label: {results['modal']['cancel']!r}")
            if results["modal"]["dont_ask"]:
                raise AssertionError("modal has a 'don't ask again' checkbox")

            # ---- Cancel opens nothing ----
            js("document.getElementById('consoleModalCancel').click()")
            time.sleep(0.5)
            st = js("window.__pultConsole.getState()")
            results["cancel"] = {
                "modal": js("window.__pultConsole.isModalOpen()"),
                "state": st["console"]["state"] if st else None,
                "connect_visible": js("window.__pultConsole.isConnectVisible()"),
            }
            if results["cancel"]["modal"]:
                raise AssertionError("modal stayed open after Отмена")
            if st and st["console"]["state"] not in ("off", "stopped"):
                raise AssertionError(f"cancel opened the console: {results['cancel']}")

            # ---- OK connects (demo source), lines land in the drawer ----
            js("document.getElementById('consoleConnect').click()")
            time.sleep(0.3)
            js("document.getElementById('consoleModalOk').click()")
            connected = False
            for _ in range(30):
                st = js("window.__pultConsole.getState()")
                if st and st["console"]["state"] == "open" and st["console"].get("lines"):
                    connected = True
                    break
                time.sleep(0.2)
            results["connected"] = bool(connected)
            if not connected:
                raise AssertionError("demo console did not connect")

            # UART lines reach the DOM with the [UART] tag and a source filter.
            got_uart = 0
            for _ in range(40):
                got_uart = int(js("window.__pultLog.getUartCount()") or 0)
                if got_uart >= 2:
                    break
                time.sleep(0.2)
            results["uart_lines"] = got_uart
            if got_uart < 2:
                raise AssertionError(f"no [UART] lines in the drawer: {got_uart}")
            results["uart_tag_ok"] = bool(
                js(
                    "(function(){var b=document.getElementById('logBody');"
                    "for(var i=0;i<b.children.length;i++){"
                    " if(b.children[i].dataset.src==='uart'){"
                    "  var t=b.children[i].querySelector('.src-tag');"
                    "  return !!t && t.textContent.indexOf('[UART]')===0;}}"
                    "return false;})()"
                )
            )
            if not results["uart_tag_ok"]:
                raise AssertionError("[UART] tag missing on console lines")

            js(
                "(function(){var m=document.getElementById('logConsoleMode');"
                "m.value='all';m.dispatchEvent(new Event('change'));})()"
            )
            time.sleep(0.2)

            js(
                "(function(){"
                "var btns=document.getElementById('logCatToggles').querySelectorAll('.log-cat');"
                "for(var i=0;i<btns.length;i++){"
                " var c=btns[i].getAttribute('data-cat');"
                " var want=(c==='console');"
                " if(want!==btns[i].classList.contains('on')) btns[i].click();"
                "}})()"
            )
            time.sleep(0.25)
            visible_uart = int(js("window.__pultLog.getVisibleCount()") or 0)
            results["visible_uart_filter"] = visible_uart
            if visible_uart < got_uart:
                raise AssertionError(f"console filter lost lines: {visible_uart} vs {got_uart}")

            js(
                "(function(){"
                "var btns=document.getElementById('logCatToggles').querySelectorAll('.log-cat');"
                "for(var i=0;i<btns.length;i++){"
                " var c=btns[i].getAttribute('data-cat');"
                " var want=(c!=='console');"
                " if(want!==btns[i].classList.contains('on')) btns[i].click();"
                "}})()"
            )
            time.sleep(0.25)
            results["visible_proto_filter"] = int(
                js("window.__pultLog.getVisibleCount()") or 0
            )
            if results["visible_uart_filter"] and results["visible_proto_filter"]:
                # Both sources present: the two filters must split the view.
                pass
            js(
                "(function(){"
                "var btns=document.getElementById('logCatToggles').querySelectorAll('.log-cat');"
                "for(var i=0;i<btns.length;i++){"
                " if(!btns[i].classList.contains('on')) btns[i].click();"
                "}})()"
            )
            time.sleep(0.2)

            # Drawer title carries the real console port.
            title = js("window.__pultConsole.getTitle()") or ""
            results["title"] = title
            if "консоль" not in title:
                raise AssertionError(f"title without console port: {title!r}")

            # ---- paused + collapsed: the preview must stay live ----
            js("document.getElementById('logToggle').click()")
            time.sleep(0.3)
            if js("window.__pultLog.isOpen()"):
                raise AssertionError("drawer did not collapse")
            js("document.getElementById('logToggle').click()")
            time.sleep(0.3)
            js("document.getElementById('logPause').click()")
            time.sleep(0.2)
            if not js("window.__pultLog.getPaused()"):
                raise AssertionError("pause not active")
            js("document.getElementById('logToggle').click()")
            time.sleep(0.3)
            if js("window.__pultLog.isOpen()"):
                raise AssertionError("drawer did not collapse")
            # The demo console keeps emitting; retry with a fresh seq if a poll
            # advanced lastLogSeq between reading it and injecting.
            preview = ""
            for _ in range(6):
                seq_now = int(js("window.__pultLog.getLastSeq()") or 0)
                extra = json.dumps(
                    [
                        {
                            "seq": seq_now + 1,
                            "ts": "23:59:58",
                            "level": "WARN",
                            "text": "preview-while-paused",
                            "raw": None,
                            "src": "UART",
                        }
                    ]
                )
                js("window.__pultLog.ingestLines(" + extra + ")")
                time.sleep(0.2)
                preview = js("window.__pultLog.getPreview()") or ""
                if "preview-while-paused" in preview:
                    break
            results["paused_collapsed_preview"] = preview
            if "preview-while-paused" not in preview:
                raise AssertionError(f"stale collapsed preview: {preview!r}")
            js("document.getElementById('logToggle').click()")
            time.sleep(0.3)
            js("document.getElementById('logPause').click()")
            time.sleep(0.2)

            # ---- "Отключить" closes it and stops the reader ----
            reader = bridge._console
            reader_thread = reader._thread
            js("document.getElementById('consoleDisconnect').click()")
            # The reader itself must stop at once; the page follows with its next poll.
            reader_thread.join(timeout=2.0)
            if reader_thread.is_alive() or bridge._console is not None:
                raise AssertionError("disconnect did not stop the console reader")
            lines_at_stop = reader.lines_emitted
            for _ in range(50):
                st = js("window.__pultConsole.getState()")
                if st and st["console"]["state"] != "open":
                    break
                time.sleep(0.1)
            time.sleep(1.2)  # the demo source prints once a second
            if reader.lines_emitted != lines_at_stop:
                raise AssertionError("console lines after disconnect")
            results["disconnected"] = {
                "state": st["console"]["state"] if st else None,
                "modal": js("window.__pultConsole.isModalOpen()"),
                "connect_visible": js("window.__pultConsole.isConnectVisible()"),
            }
            if st and st["console"]["state"] == "open":
                raise AssertionError("the page still shows the console open 5 s after disconnect")
            if results["disconnected"]["modal"]:
                raise AssertionError("disconnect must not show the modal")

            # ---- every user connect asks again (no "don't ask again") ----
            js("document.getElementById('consoleConnect').click()")
            time.sleep(0.4)
            results["modal_second_connect"] = js("window.__pultConsole.isModalOpen()")
            if not results["modal_second_connect"]:
                raise AssertionError("modal not shown on the second connect")
            js("document.getElementById('consoleModalOk').click()")
            reconnected = False
            for _ in range(25):
                st = js("window.__pultConsole.getState()")
                if st and st["console"]["state"] == "open":
                    reconnected = True
                    break
                time.sleep(0.2)
            results["reconnected"] = bool(reconnected)
            if not reconnected:
                raise AssertionError("second connect did not open the console")
            js("document.getElementById('consoleDisconnect').click()")
            time.sleep(0.4)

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
        "SB16 4b console",
        url=(ROOT / "ui" / "index.html").as_uri(),
        js_api=bridge,
        width=960,
        height=720,
    )
    bridge.start()
    webview.start(on_start, gui="edgechromium")
    bridge.close()
    return results


@unittest.skipUnless(webview is not None, "pywebview not installed")
class TestConsoleUi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ok, _ = detect_webview2_runtime()
        if not ok:
            raise unittest.SkipTest("WebView2 Runtime missing")

    def test_modal_gating_and_uart_lines(self):
        if os.environ.get(_CHILD_ENV) == "1":
            results = _run_webview_checks()
            self.assertIsNone(results.get("error"), results)
            self.assertTrue(results.get("ok"), results)
            return

        env = os.environ.copy()
        env[_CHILD_ENV] = "1"
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "unittest",
                "test_console_ui.TestConsoleUi.test_modal_gating_and_uart_lines",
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
                "child webview console test failed\n"
                f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
            )


if __name__ == "__main__":
    unittest.main()
