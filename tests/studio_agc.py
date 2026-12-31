"""Studio AGC visual and write smoke test. Only app.main --demo --v1."""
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
        js("document.querySelector('[data-strip=agc2] .sg-open').click()")
        time.sleep(.5)
        js("window.ag = document.querySelector('.sg-editor');true")
        def verify(count):
            info=js('''(()=>{
              const rows=[...ag.querySelectorAll('.prow')];
              return [rows.length,new Set(rows.map(r=>r.dataset.id)).size,
                rows.filter(r=>r.offsetHeight).length,
                [...ag.querySelectorAll('.bidir-bar')].filter(e=>e.offsetHeight).length,
                ag.scrollWidth-ag.clientWidth,ag.scrollHeight-ag.clientHeight]
            })()''')
            print('geometry',info)
            assert js("""Array.from(ag.querySelectorAll('.sg-agc-main input')).every(el=>{
                const panel=el.closest('.sg-agc-main').getBoundingClientRect();
                const box=el.getBoundingClientRect();
                return box.height>=60 && box.bottom<=panel.bottom && box.top>=panel.top;
            })""")
            assert info[:4]==[20,20,20,count] and info[4]==0 and info[5]<=2,info
        js("if(ag.querySelector('.adv-toggle').getAttribute('aria-expanded')!='true') ag.querySelector('.adv-toggle').click()")
        time.sleep(.4)
        assert js("ag.querySelectorAll('.sg-agc-group').length")==6
        verify(2)
        def hover(selector):
            return js("""(selector=>{
              const el=document.querySelector(selector);
              el.dispatchEvent(new MouseEvent('mouseover',{bubbles:true}));
              return [document.querySelector('#studioHint').textContent,el.closest('[title]')?.title || ''];
            })("""+repr(selector)+")")
        message, tip = hover('[data-id="agc2.amount"] input')
        assert 'Amount' in message and message in tip and 'agc2.amount' in tip and '%' in tip, (message,tip)
        shot('AGC-Linked')
        js("ag.querySelector('[data-mode=ms]').click()")
        assert wait_param_live(b,'agc2.mode',1,tol=.01)
        time.sleep(.6)
        verify(4)
        assert 'Mid' in hover('[data-agc=low] .bidir-bar')[0]
        assert 'Side' in hover('.sg-side[data-side="0"] .bidir-bar')[0]
        shot('AGC-MS')
        js("ag.querySelector('.sg-open').click()")
        visible = "Array.from(ag.querySelectorAll('.agc-col')).filter(c=>c.offsetWidth && c.querySelector('.bidir-bar').offsetHeight).length"
        assert js(visible)==4
        assert 'ВЧ' in hover('.sg-side[data-side="1"] .bidir-bar')[0]
        assert 'L —' in hover('#barsL')[0] and 'R —' in hover('#barsR')[0]
        assert 'Limiter' in hover('#limBar')[0]
        assert 'Полоса 1' in hover('.gr-col .seg-bar')[0]
        assert 'Side' in hover('.sg-side[data-side="1"] .bidir-bar')[0]
        shot('Dashboard-MS')
        js("ag.querySelector('.sg-open').click()")
        js("ag.querySelector('[data-mode=linked]').click()")
        assert wait_param_live(b,'agc2.mode',0,tol=.01)
        started=time.monotonic()
        while js(visible)!=2 and time.monotonic()-started<4:
            time.sleep(.05)
        print("Linked render delay",time.monotonic()-started)
        verify(2)
        assert "Linked" in hover('[data-agc=low] .bidir-bar')[0]
        js("ag.querySelector('.sg-open').click()")
        assert js("!document.querySelector('.sg-editor') && !ag.querySelector('.sg-agc-main').offsetHeight")
        assert js(visible)==2
        js("document.querySelector('[data-strip=multiband] .sg-open').click()")
        for key in ('in','gr','out'):
            assert key.upper()+' —' in hover('.mb-level.'+key+' i')[0]
        print('PASS AGC and meter tips')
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
