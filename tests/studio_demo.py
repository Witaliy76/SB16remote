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
        slots={c["slot_name"] for c in b.get_model(-1)["columns"]}
        expected=(slots-{"stereo","prelimiter","clipper"})|{"mono","bass_punch"}
        assert sorted(js("Array.from(document.querySelectorAll('#strips>section'),e=>e.dataset.strip)"))==sorted(expected)
        opened = js("!!document.querySelector('.sg-open')")
        if opened:
            pass
            js("document.querySelector('[data-strip=tone] .sg-open').click()")
        js("document.querySelector('.eq-f-sel[data-eq-sel=p2]').click()")
        ids = js("Array.from(document.querySelectorAll('.eq-detail-body .prow'),e=>e.dataset.id)")
        print('Selection P2:',ids)
        assert 'tone.p2_freq' in ids and 'tone.p2_q' in ids, ids
        assert js("document.querySelectorAll('.eq-f-col').length")==8
        panels = js("""Array.from(document.querySelectorAll('.eq-special'),el =>
            [el.dataset.filter,el.querySelectorAll('.sg-number').length,el.scrollWidth-el.clientWidth])""")
        print('panels',panels)
        assert panels == [['hpf',1,0],['tilt',2,0],['lpf',1,0]], panels
        assert js("document.querySelectorAll('.eq-f-col > .eq-f-en:first-child').length")==8
        geometry=js("""(()=>{
          const editor=document.querySelector('.sg-editor');
          const tracks=Array.from(editor.querySelectorAll('.eq-gain-row input[type=range]'),e=>e.offsetHeight);
          const bottom=editor.querySelector('.eq-btns').getBoundingClientRect().bottom;
          return [tracks,Math.round(editor.getBoundingClientRect().bottom-bottom),innerHeight];
        })()""")
        print('travel geometry',geometry)
        shot("EQ-Panels")
        tracks,gap,_=geometry
        assert len(tracks)==8 and max(tracks)-min(tracks)<=1 and 0<=gap<=16,geometry
        overflow=js("document.querySelector('.sg-editor').scrollHeight-document.querySelector('.sg-editor').clientHeight")
        print('panels overflow',overflow)
        assert overflow<=2,overflow
        assert not js("document.querySelector('.eq-special .sg-slope').disabled")
        js("document.querySelectorAll('.eq-special .sg-slope')[1].click()")
        assert wait_param_live(b,'tone.hpf_slope',1,tol=.01)
        selected=js("document.querySelector('.eq-f-col.eq-selected .eq-f-sel').dataset.eqSel")
        assert selected=="p2",selected

        for pid,val in [('tone.hpf_freq',45),('tone.tilt_gain',1),('tone.lpf_freq',16000)]:
            js(f"""(()=>{{const n=document.querySelector('.sg-number[data-param="{pid}"]');n.focus();n.value='{val}';n.dispatchEvent(new Event('change',{{bubbles:true}}));n.blur()}})()""")
            assert wait_param_live(b,pid,val,tol=.015),pid
        time.sleep(.4)
        js("""(()=>{const el=document.querySelector('[data-id="tone.hpf_freq"] input[type=range]');
          el.focus();el.dispatchEvent(new WheelEvent('wheel',{deltaY:-100,shiftKey:true,cancelable:true}))})()""")
        assert wait_param_live(b,'tone.hpf_freq',46,tol=.01)
        print("PASS filters and wheel")
        for key,val in [('gain',3),('freq',250),('q',1.4)]:
            pid='tone.p2_'+key
            js(f"""(()=>{{const n=document.querySelector('.sg-number[data-param="{pid}"]');n.focus();n.value='{val}';n.dispatchEvent(new Event('change',{{bubbles:true}}));n.blur()}})()""")
            live=wait_param_live(b,pid,val,tol=.015)
            print(pid,live)
            assert live
        print("EQ points",len((b.get_state().get('eq_curve') or {}).get('points',[])))
        # Exercise the actual DOM handlers, without injecting parameter state.
        def pointer(kind, x=0, y=0):
            js(f"""(()=>{{
              const el=document.querySelector('.sg-dot[data-band=p2]');
              const box=el.parentElement.getBoundingClientRect();
              el.dispatchEvent(new PointerEvent('{kind}',{{pointerId:8,button:0,bubbles:true,
                clientX:box.left+box.width*(.4+{x}),clientY:box.top+box.height*(.5+{y})}}))
            }})()""")
        assert js("document.querySelectorAll('.sg-dot:not([hidden])').length")==8
        # The page polls the bridge: wait until the point has the confirmed values.
        for _ in range(100):
            if js("(e=>!e.classList.contains('waiting') && e.title.includes('250 Hz') && e.title.includes('3.0 dB'))(document.querySelector('.sg-dot[data-band=p2]'))"): break
            time.sleep(.05)
        else: raise AssertionError('page did not show the new point')
        pointer('pointerdown')
        pointer('pointermove',.04,-.2)
        time.sleep(.45)
        assert js("!!document.querySelector('.sg-dot.moving')")
        assert js("document.querySelector('[data-param=\"tone.p2_gain\"]').valueAsNumber") > 7
        assert wait_param_live(b,"tone.p2_gain",3,tol=.02)
        pointer('pointercancel')
        assert js("document.querySelector('[data-param=\"tone.p2_gain\"]').valueAsNumber")==3
        pointer('pointerdown')
        pointer('pointermove',.25,-.2)
        preview=js("Array.from(document.querySelectorAll('.eq-detail-body .sg-number'),n=>n.valueAsNumber)")
        print('Preview',preview)
        assert 250<preview[0]<600 and preview[1]>7
        pointer('pointerup',.25,-.2)
        assert wait_param_live(b,"tone.p2_gain",preview[1],tol=.02)
        assert wait_param_live(b,"tone.p2_freq",preview[0],tol=.02)
        assert wait_param_live(b,"tone.p2_on",0)
        print("PASS drag, neighbour clamp, cancel and disabled band")
        js("document.querySelector('.eq-f-col.eq-selected .pchip').click()")
        time.sleep(.6)
        shot("Tone-EQ-Drag")
        assert js("document.querySelector('.sg-editor').scrollHeight <= document.querySelector('.sg-editor').clientHeight+2")
        js("document.querySelector('.eq-f-col.eq-selected input').value='-2'; document.querySelector('.eq-f-col.eq-selected input').dispatchEvent(new Event('input',{bubbles:true}))")
        assert wait_param_live(b,"tone.p2_gain",-2,tol=.02)
        time.sleep(.45)
        assert js("document.querySelector('[data-param=\"tone.p2_gain\"]').valueAsNumber")==-2
        ids=js("""(()=>{const s=document.querySelector('[data-strip=tone]'),keys=new Set();
        for(const button of s.querySelectorAll('.eq-f-sel')){
          button.click();
          const ids=Array.from(s.querySelectorAll('.prow'),e=>e.dataset.id);
          if(ids.length!==new Set(ids).size) throw Error("duplicate id");
          ids.forEach(id=>keys.add(id));
        }
        return [...keys]})()""")
        print('Coverage',len(ids))
        js("document.querySelector('.eq-f-col.eq-selected .eq-gain-row input').dispatchEvent(new MouseEvent('mouseover',{bubbles:true}))")
        assert js("document.getElementById('studioHint').textContent.includes('0 ')")
        js("document.querySelector('.eq-f-col:has([data-id=\"tone.p2_gain\"]) .eq-gain-row input').dispatchEvent(new MouseEvent('dblclick',{bubbles:true}))")
        assert wait_param_live(b,'tone.p2_gain',0,tol=.01)
        assert js("document.querySelector('#studioEntries').childElementCount>0")
        time.sleep(.5)
        js("document.getElementById('studioEvents').click()")
        assert js("document.querySelector('#studioHistory').open && document.querySelector('#studioEntries').innerText.includes('подтверждено')")
        js("document.querySelector('#studioHistory').close()")
        print('PASS reset, hint, history')
        assert len(ids)==41
        print(js("Array.from(document.querySelectorAll('#strips>section'),e=>[e.dataset.strip,e.offsetHeight,e.scrollHeight])"))
        print(js("""Array.from(document.querySelectorAll('.sg-editor,.eq-fixed,.eq-f-col:first-child,.eq-detail,.eq-btns,.eq-curve,.eq-plot')).map(e=>[e.className,e.offsetWidth,e.offsetHeight,e.scrollHeight])"""))
        b.demo_action("unplug")
        time.sleep(1)
        b.demo_action("replug")
        assert wait_can_write(b,12)
        time.sleep(1)
        assert js("[document.querySelectorAll('.sg-open').length,document.querySelectorAll('.eq-f-col').length,document.querySelectorAll('.sg-space').length]") == [len(expected),8,0]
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
