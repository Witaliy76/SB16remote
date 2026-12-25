"""Demo screenshots for journal filters (no COM)."""
from __future__ import annotations

import pathlib
import sys
import time
import traceback

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app
import webview
from _capture_dpi import capture
from pult_test_support import temp_settings_path

out = pathlib.Path(sys.argv[1]).resolve()
out.mkdir(parents=True, exist_ok=True)
errors: list[str] = []
original = webview.start
bridge = None
factory = app.PultBridge


def demo(**kw):
    assert kw["demo"] and kw["v1_handshake"]
    global bridge
    bridge = factory(settings_path=temp_settings_path("journal-shots"), **kw)
    return bridge


def shot(win, name: str):
    time.sleep(0.55)
    bmp = out / f"{name}.bmp"
    capture(win.native.Handle.ToInt64(), str(bmp))
    png = out / f"{name}.png"
    try:
        from PIL import Image

        with Image.open(bmp) as im:
            blue, green, red = im.split()
            im = Image.merge("RGB", (red, green, blue))
            im.save(png)
    except ImportError:
        png = bmp
    return png


def check():
    w = webview.windows[0]
    js = w.evaluate_js
    try:
        w.resize(720, 820)
        time.sleep(0.3)
        for _ in range(80):
            if js("typeof window.__pultLog === 'object'"):
                break
            time.sleep(0.1)
        if not js("window.__pultLog.isOpen()"):
            js("document.getElementById('logToggle').click()")
            time.sleep(0.35)
        js("(function(){var s=document.getElementById('consoleSelect');"
           "for(var i=0;i<s.options.length;i++){if(s.options[i].value!=='off'){s.selectedIndex=i;break;}}"
           "s.dispatchEvent(new Event('change'));})()")
        time.sleep(0.6)
        js("document.getElementById('consoleConnect').click()")
        time.sleep(0.4)
        # Confirm the "module may reboot" dialog.
        js("(function(){var b=document.querySelectorAll('button');for(var i=0;i<b.length;i++){"
           "if((b[i].textContent.trim()==='OK'||b[i].textContent.trim()==='ОК')&&b[i].offsetParent)"
           "{b[i].click();break;}}})()")
        bridge.set_block("multiband", 0)
        time.sleep(4.0)
        p1 = shot(w, "journal-open-700px")
        js("(function(){var m=document.getElementById('logConsoleMode');"
           "m.value='all';m.dispatchEvent(new Event('change'));})()")
        shot(w, "journal-console-all-700px")
        js("document.getElementById('logToggle').click()")
        time.sleep(0.35)
        p2 = shot(w, "journal-collapsed-700px")
        print("shots", p1, p2)
    except Exception:
        errors.append(traceback.format_exc())
    finally:
        w.destroy()


def run(start, **kw):
    def task():
        start()
        check()

    original(task, **kw)


if __name__ == "__main__":
    app.PultBridge = demo
    webview.start = run
    app.main(["--demo", "--v1", "--volume-on-subscribe"])
    if errors:
        raise AssertionError(errors)