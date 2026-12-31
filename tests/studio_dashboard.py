"""Studio Green visual and write smoke test. Only app.main --demo --v1."""
import sys, time, pathlib, traceback
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app, webview, threading
reject=threading.Event()
requested,ready=threading.Event(),threading.Event()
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
    fetch=bridge.get_model
    def delayed(epoch=-1):
        requested.set()
        ready.wait(30)
        return fetch(epoch)
    bridge.get_model=delayed
    write=bridge.set_param
    def guarded(param_id,value,compression=None):
        if reject.is_set() and param_id=='multiband.thr_2_ofs_db':
            return dict(ok=False,reason="read_only")
        return write(param_id,value,compression)
    bridge.set_param=guarded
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
        for _ in range(120):
            if requested.is_set(): break
            time.sleep(.05)
        try:
            assert requested.is_set()
            early=js("Array.from(document.querySelectorAll('#strips>section')).filter(e=>e.offsetWidth && getComputedStyle(e).visibility==='visible').length")
            print('early',early)
            shot('Startup')
            assert early==0,early
        finally:
            ready.set()
        for _ in range(100):
            if js("!!document.querySelector('.sg-open')"): break
            time.sleep(.1)
        time.sleep(.7)
        js("window.qid=id=>document.querySelector(':is(.sg-quick,.pk) [data-id='+JSON.stringify(id)+'] input');true")
        print('threshold',js("Array.from(document.querySelectorAll('.mb-offset'),r=>[r.dataset.min,r.dataset.max,r.dataset.step,r.querySelector('input')?.value])"))
        shot("Dashboard")
        bounds=js("Array.from(document.querySelectorAll('#strips>section'),e=>[e.dataset.strip,e.scrollHeight-e.clientHeight,e.scrollWidth-e.clientWidth])")
        print('geometry',bounds)
        assert all(y<=2 and x<=2 for _,y,x in bounds)
        for slot,pid,val in [('tone','tone.tilt_gain',1),('agc2','agc2.amount',75),('limiter','limiter.ceiling_db',-2)]:
            js(f"""(()=>{{
                const r=qid('{pid}');
                r.dispatchEvent(new PointerEvent('pointerdown',{{bubbles:true}}));
                r.value='{val}';
                for(const t of ['input','change'])r.dispatchEvent(new Event(t,{{bubbles:true}}));
            }})()""")
            assert wait_param_live(b,pid,val,tol=.01),pid
            js(f"document.querySelector('[data-strip={slot}] .sg-open').click()")
            assert js(f"""document.querySelectorAll('.sg-editor .prow[data-id="{pid}"]').length""")==1
            js("document.querySelector('.sg-editor .sg-open').click()")
            assert js(f"qid('{pid}').offsetWidth>0")
        print('PASS quick')
        assert js("Array.from(qid('tone.tilt_gain').closest('.prow').querySelectorAll('.plab,.pval')).every(e=>e.offsetWidth>0)")
        def threshold(i):
            return 'multiband.thr_'+str(i)+'_ofs_db'
        def value(i):
            return b.get_state()['param_live']['by_id'][threshold(i)]['value']
        assert b.set_param(threshold(2),2)['ok']
        assert wait_param_live(b,threshold(2),2,tol=.01)
        # The page polls the bridge: wait until it shows the new mean, -(0+2+0+0)/4.
        for _ in range(100):
            if js("!document.querySelector('#sgComp').disabled && document.querySelector('.sg-compression output').textContent==='-0.5 dB'"): break
            time.sleep(.05)
        else: raise AssertionError('page did not show the new threshold')
        before=[value(i) for i in range(1,7)]
        js("""(()=>{
            const c=document.querySelector('#sgComp');
            if(c.disabled)throw Error('locked');
            c.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true}));
            c.value=10;c.dispatchEvent(new Event('input',{bubbles:true}));
        })()""")
        assert [value(i) for i in range(1,7)]==before
        js("document.querySelector('#sgComp').dispatchEvent(new Event('change',{bubbles:true}));true")
        for i in range(1,5):
            assert wait_param_live(b,threshold(i),before[i-1]-1,tol=.01),(i,value(i),js("document.querySelector('.sg-compression').innerText"))
        assert [value(5),value(6)]==before[4:]
        print('PASS Compression')
        for _ in range(100):
            if js("!document.querySelector('#sgComp').disabled"): break
            time.sleep(.05)
        else: raise AssertionError('compression not ready')
        reject.set()
        previous=[value(i) for i in range(1,7)]
        js("""(()=>{
            const c=document.querySelector('#sgComp');
            c.value=10;c.dispatchEvent(new Event('input',{bubbles:true}));
            c.dispatchEvent(new Event('change',{bubbles:true}));
        })()""")
        assert wait_param_live(b,threshold(1),previous[0]-1,tol=.01)
        for _ in range(70):
            if js("document.querySelector('.sg-compression small').innerText.includes('1 / 4.')"): break
            time.sleep(.1)
        else: raise AssertionError("partial change not reported")
        assert [value(i) for i in range(2,7)]==previous[1:]
        print('PASS partial failure')
        b.demo_action('unplug')
        time.sleep(1)
        b.demo_action('replug')
        assert wait_can_write(b,12)
        time.sleep(1)
        assert js("document.querySelectorAll('.sg-quick').length")==3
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
