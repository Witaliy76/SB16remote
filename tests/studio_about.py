"""Studio About dialog smoke test. Only app.main --demo --v1."""
import sys, time, pathlib, traceback
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app, webview
from PIL import Image
from _capture_dpi import capture
from pult_test_support import temp_settings_path
from pult_hw_fix3_demo_tone import wait_can_write

out = pathlib.Path(sys.argv[1]).resolve()
out.mkdir(exist_ok=True)
errors = []
original = webview.start
factory = app.PultBridge

def demo(**kw):
    assert kw['demo'] and kw['v1_handshake']
    global bridge
    bridge = factory(settings_path=temp_settings_path('studio'), **kw)
    return bridge

def check():
    w = webview.windows[0]
    b = bridge
    js = w.evaluate_js
    def shot(name):
        time.sleep(.55)
        bmp = out / (name+'.bmp')
        capture(w.native.Handle.ToInt64(), str(bmp))
        with Image.open(bmp) as im:
            # _capture_dpi writes RGB bytes to a BGR bitmap. Restore native channels.
            blue, green, red = im.split()
            im = Image.merge("RGB", (red, green, blue))
            im.save(out / (name+'.png'))
            im.thumbnail((880,600))
            im.save(out / (name+'-small.png'))
    try:
        assert wait_can_write(b,12)
        for _ in range(100):
            if js("!!document.querySelector('.eq-f-sel')"): break
            time.sleep(.1)
        time.sleep(1)
        js("document.getElementById('studioAbout').click()")
        assert js("document.querySelector('#aboutDialog').open")
        assert js("document.querySelector('#aboutFirmware').textContent === 'Демомодель'")
        assert js("document.querySelector('#aboutDialog a').href === 'https://github.com/Witaliy76/SB16remote'")
        shot('About')
        js("document.querySelector('#aboutDialog button').click()")
        assert js("!document.querySelector('#aboutDialog').open")
        print('PASS About')
    except Exception:
        errors.append(traceback.format_exc())
    finally:
        w.destroy()

def run(start,**kw):
    def task():
        start()
        check()
    original(task,**kw)

if __name__=='__main__':
    app.PultBridge=demo
    webview.start=run
    app.main(['--demo','--v1','--volume-on-subscribe'])
    if errors: raise AssertionError(errors)
