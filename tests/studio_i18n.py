"""Run as a standalone WebView2 smoke test with isolated settings."""
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import app
import webview
from pult_test_support import temp_settings_path
from pult_hw_fix3_demo_tone import wait_can_write


def main():
    factory, start = app.PultBridge, webview.start
    errors = []
    bridges = []

    def demo(**kw):
        assert kw["demo"] and kw["v1_handshake"]
        bridges.append(factory(settings_path=temp_settings_path("i18n"), **kw))
        return bridges[0]

    def check():
        window = webview.windows[0]
        js = window.evaluate_js
        try:
            bridge = bridges[0]
            assert wait_can_write(bridge, 12)
            for _ in range(100):
                if js("document.querySelector('#language').options.length>=3 && !!document.querySelector('[data-strip=agc2] .sg-open')"):
                    break
                time.sleep(.1)
            js("document.querySelector('[data-strip=agc2] .sg-open').click()")
            js("window.editor=document.querySelector('.sg-editor');true")
            for code, label in [('en','Close ×'), ('ru','Закрыть ×')]:
                js(f"document.querySelector('#language').value='{code}';document.querySelector('#language').dispatchEvent(new Event('change'));true")
                for _ in range(120):
                    if (bridge.get_ui_settings().get('language') == code
                            and js("!document.querySelector('#language').disabled")):
                        break
                    time.sleep(.1)
                assert bridge.get_ui_settings().get('language') == code
                assert js("editor===document.querySelector('.sg-editor') && !!editor")
                assert js("editor.querySelector('.sg-open').textContent") == label
                assert js("document.documentElement.lang") == code
                assert wait_can_write(bridge, 2)
                print(code, js("Array.from(document.querySelectorAll('.topbar,#language')).map(e=>[e.clientWidth,e.scrollWidth])"))
            print("PASS language switch")
        except Exception as exc:
            errors.append(exc)
        finally:
            window.destroy()

    def run(callback, **kw):
        def task():
            callback()
            check()
        start(task, **kw)

    app.PultBridge = demo
    webview.start = run
    app.main(['--demo','--v1','--volume-on-subscribe'])
    if errors:
        raise errors[0]


if __name__ == '__main__':
    main()
