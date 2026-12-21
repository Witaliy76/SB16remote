"""Studio Green visual and write smoke test. Only app.main --demo --v1."""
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
        assert js("document.querySelectorAll('#strips>section').length") == len(b.get_model(-1)["columns"])
        opened = js("!!document.querySelector('.sg-open')")
        if opened:
            shot("Dashboard")
            js("document.querySelector('[data-strip=tone] .sg-open').click()")
        js("document.querySelector('.eq-f-sel[data-eq-sel=p2]').click()")
        ids = js("Array.from(document.querySelectorAll('.eq-detail-body .prow'),e=>e.dataset.id)")
        print('Selection P2:',ids)
        assert 'tone.p2_freq' in ids and 'tone.p2_q' in ids, ids
        assert js("document.querySelectorAll('.eq-f-col').length")==8
        for key,val in [('gain',3),('freq',250),('q',1.4)]:
            pid='tone.p2_'+key
            js(f"""(()=>{{const n=document.querySelector('.sg-number[data-param="{pid}"]');n.focus();n.value='{val}';n.dispatchEvent(new Event('change',{{bubbles:true}}));n.blur()}})()""")
            live=wait_param_live(b,pid,val,tol=.015)
            print(pid,live)
            assert live
        print("EQ points",len((b.get_state().get('eq_curve') or {}).get('points',[])))
        js("document.querySelector('.eq-f-col.eq-selected .pchip').click()")
        time.sleep(.6)
        shot("Tone-EQ")
        assert js("document.querySelector('.sg-editor').scrollHeight <= document.querySelector('.sg-editor').clientHeight+2")
        js("document.querySelector('.eq-f-col.eq-selected input').value='-2'; document.querySelector('.eq-f-col.eq-selected input').dispatchEvent(new Event('input',{bubbles:true}))")
        assert wait_param_live(b,"tone.p2_gain",-2,tol=.02)
        time.sleep(.45)
        assert js("document.querySelector('[data-param=\"tone.p2_gain\"]').valueAsNumber")==-2
        ids=js("""(()=>{const s=document.querySelector('[data-strip=tone]'),keys=new Set();
        for(const button of s.querySelectorAll('.eq-f-sel,.eq-special-chip')){
          button.click();
          const ids=Array.from(s.querySelectorAll('.prow'),e=>e.dataset.id);
          if(ids.length!==new Set(ids).size) throw Error("duplicate id");
          ids.forEach(id=>keys.add(id));
        }
        return [...keys]})()""")
        print('Coverage',len(ids))
        assert len(ids)==41
        print(js("Array.from(document.querySelectorAll('#strips>section'),e=>[e.dataset.strip,e.offsetHeight,e.scrollHeight])"))
        print(js("""Array.from(document.querySelectorAll('.sg-editor,.eq-fixed,.eq-f-col:first-child,.eq-detail,.eq-btns,.eq-curve,.eq-plot')).map(e=>[e.className,e.offsetWidth,e.offsetHeight,e.scrollHeight])"""))
        b.demo_action("unplug")
        time.sleep(1)
        b.demo_action("replug")
        assert wait_can_write(b,12)
        time.sleep(1)
        assert js("[document.querySelectorAll('.sg-open').length,document.querySelectorAll('.eq-f-col').length,document.querySelectorAll('.sg-space').length]") == [5,8,0]
        print('PASS reconnect')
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
