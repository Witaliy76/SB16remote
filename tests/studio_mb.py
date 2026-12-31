"""Studio Multiband visual and write smoke test. Only app.main --demo --v1."""
import sys, time, pathlib, traceback
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app, webview
from PIL import Image
from _capture_dpi import capture
from pult_test_support import temp_settings_path
from pult_hw_fix3_demo_tone import wait_can_write, wait_param_live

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
        slots={c["slot_name"] for c in b.get_model(-1)["columns"]}
        expected=(slots-{"stereo","prelimiter","clipper"})|{"mono","bass_punch"}
        assert sorted(js("Array.from(document.querySelectorAll('#strips>section'),e=>e.dataset.strip)"))==sorted(expected)
        js("document.querySelector('[data-strip=multiband] .sg-open').click()")
        time.sleep(.5)

        js("window.mb=document.querySelector('.sg-editor');true")
        print('quality',js("mb.querySelector('[data-id=\"multiband.quality\"]')?.innerText"))
        for mode,n in [(0,3),(1,4),(2,6)]:
            js(f"mb.querySelectorAll('.mb-quality button')[{mode}].click()")
            assert wait_param_live(b,'multiband.quality',mode,tol=.01)
            time.sleep(.65)
            info=js("""(()=>{
                const rows=Array.from(mb.querySelectorAll('.prow'));
                return [rows.length,new Set(rows.map(r=>r.dataset.id)).size,
                    mb.querySelectorAll('.mb-band:not([hidden])').length,
                    mb.querySelectorAll('.mb-cross .prow:not([hidden])').length,
                    mb.scrollWidth-mb.clientWidth,mb.scrollHeight-mb.clientHeight,
                    [...mb.querySelectorAll('.mb-level output')].filter(o=>o.offsetWidth && o.textContent!=='—').length]
            })()""")
            print('geometry',info)
            print("geometry visible",js("Array.from(mb.querySelectorAll('.prow')).filter(r=>r.offsetHeight).length"))
            assert js("""Array.from(mb.querySelectorAll('.mb-band:not([hidden]) .gr')).every(el=>
                Math.abs(-Number(el.querySelector('output').textContent)/24-Number(el.style.getPropertyValue('--level')))<.003)""")
            shot('MB-'+str(n))
            assert js("Array.from(mb.querySelectorAll('.prow')).filter(r=>r.offsetHeight).length")==6*n+3
            assert js("mb.querySelector('.mb-offset input').offsetHeight")>55
            assert info==[39,39,n,n-1,0,0,n*3],info
        js("mb.querySelector('.sg-open').click()")
        assert js("!document.querySelector('.sg-editor')")
        print("PASS Multiband")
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
