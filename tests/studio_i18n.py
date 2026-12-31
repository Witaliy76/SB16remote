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
                if js("document.querySelector('#language').options.length>=3 && !!document.querySelector('.strip-lim.peaks .sg-open')"):
                    break
                time.sleep(.1)
            js("document.querySelector('.strip-lim.peaks .sg-open').click()")
            js("window.editor=document.querySelector('.sg-editor');true")
            for code, label in [('en','Close ×'), ('ru','Закрыть ×')]:
                js(f"document.querySelector('#language').value='{code}';document.querySelector('#language').dispatchEvent(new Event('change'));true")
                for _ in range(40):
                    if js("!document.querySelector('#language').disabled"):
                        break
                    time.sleep(.1)
                saved = bridge.get_ui_settings().get('language')
                assert saved == code, (saved,code,js("[language.dataset.error,language.value,language.title,language.disabled,document.documentElement.lang]"))
                assert js("editor===document.querySelector('.sg-editor') && !!editor")
                assert js("editor.querySelector('.sg-open').textContent") == label
                assert js("document.documentElement.lang") == code
                assert wait_can_write(bridge, 2)
                tips = js("""Array.from(document.querySelectorAll('.prow[title]'))
                    .filter(row => /лимитер и выход|Only the device can confirm/.test(row.title))
                    .map(row => [row.dataset.id, row.title])""")
                assert tips, "Missing protected parameter warning"
                hover_tip = js("""(()=>{
                    const el = editor.querySelector('.pk-limiter .prow[data-id=\"limiter.ceiling_db\"] .plab');
                    el.dispatchEvent(new MouseEvent('mouseover', {bubbles:true}));
                    return el.title;
                })()""")
                assert ("Only the device can confirm" if code == "en" else "лимитер и выход") in hover_tip, hover_tip
                print(code, "protected tooltips", len(tips))
                for param, tip in tips:
                    assert ("Only the device can confirm" if code == "en" else "лимитер и выход") in tip, (param, tip)
                if code == "en":
                    check_text = """(()=>{
                      const root = document.body.cloneNode(true);
                      root.querySelectorAll('#language,#logBody,#logPreview,script,style,#devicePresetSelect').forEach(e=>e.remove());
                      return [...root.querySelectorAll('*')].flatMap(e=>[...e.childNodes])
                        .filter(n=>n.nodeType===3 && /[а-яё]/i.test(n.data))
                        .map(n=>n.data.trim()).filter((v,i,a)=>a.indexOf(v)===i);
                    })()"""
                    print("remaining", js(check_text))
                    js("editor.querySelector('.sg-open').click()")
                    for i in range(js("document.querySelectorAll('#strips>.strip:not(.absent) .sg-open:enabled').length")):
                        js(f"document.querySelectorAll('#strips>.strip:not(.absent) .sg-open:enabled')[{i}].click()")
                        time.sleep(.4)
                        remaining = js("document.body.innerText.split('\\n').filter(x=>/[а-яё]/i.test(x) && x.trim()!=='Русский')")
                        assert not remaining, (i, remaining)
                        js("document.querySelector('.sg-editor .sg-open').click()")
                    js("document.querySelector('.strip-lim.peaks .sg-open').click()")
                print(code, js("Array.from(document.querySelectorAll('.topbar,#language')).map(e=>[e.clientWidth,e.scrollWidth])"))
            print("PASS language switch")
        except Exception as exc:
            errors.append(exc)
        finally:
            for _ in range(50):
                if not js("window.stopUiPolling?.()"):
                    break
                time.sleep(.05)
            time.sleep(.15)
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
