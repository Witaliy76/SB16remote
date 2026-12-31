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
        assert js("""Array.from(document.querySelectorAll('#strips>section')).every(card =>
            !card.querySelector('.strip-h').innerText.includes('управление') &&
            card.querySelector('.sg-open').textContent === 'Параметры ›')"""), "ambiguous dashboard header"
        shot("Studio-Headers")
        js("document.querySelector('[data-strip=limiter] .sg-open').click()")
        time.sleep(.4)
        metrics=js("""(()=>{
            const card=document.querySelector('.sg-editor');
            const rows=Array.from(card.querySelectorAll('.pk-limiter .pk-fields .prow'));
            const ceiling=card.querySelector('[data-id="limiter.ceiling_db"] input');
            return [rows.map(r=>[r.dataset.id,r.offsetHeight]),ceiling.offsetWidth,
                card.scrollHeight-card.clientHeight,card.scrollWidth-card.clientWidth,
                card.querySelector('.block-toggle').disabled,ceiling.min,ceiling.max,ceiling.value]
        })()""")
        print('Limiter',metrics)
        assert len(metrics[0])==4 and all(h>0 for _,h in metrics[0])
        assert metrics[1]>=150 and metrics[2:5]==[0,0,True],metrics
        js("""(()=>{
            const input=document.querySelector('.sg-editor [data-id="limiter.ceiling_db"] input');
            input.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true}));
            input.value='-2';
            for(const type of ['input','change']) input.dispatchEvent(new Event(type,{bubbles:true}));
        })()""")
        assert wait_param_live(b,'limiter.ceiling_db',-2,tol=.01)
        shot("Limiter")
        js("document.querySelector('.sg-editor .sg-open').click()")
        print("PASS Limiter")
        js("document.querySelector('[data-strip=out] .sg-open').click()")
        time.sleep(.4)
        js("window.outputCard=document.querySelector('.sg-editor');true")
        layout=js("""(()=>{
            const c=outputCard, rows=Array.from(c.querySelectorAll('.prow'));
            const list=c.querySelector('.plist');
            return [rows.length,new Set(rows.map(r=>r.dataset.id)).size,
                c.querySelectorAll('details').length,c.scrollWidth-c.clientWidth,
                c.scrollHeight-c.clientHeight,list.scrollHeight-list.clientHeight,
                c.querySelector('#volFader').offsetHeight]
        })()""")
        print('Output',layout)
        shot("Output")
        assert layout[:6]==[30,30,3,0,0,0] and layout[6]>150,layout
        js("outputCard.querySelector('summary').click()")
        shot("Output-Advanced")
        assert js("""(()=>{
            const [a,b]=outputCard.querySelectorAll('details[open] .prow');
            return a.offsetTop===b.offsetTop && b.offsetLeft>a.offsetLeft;
        })()""")
        js("outputCard.querySelectorAll('details:not([open]) summary').forEach(el=>el.click())")
        assert js("Array.from(outputCard.querySelectorAll('.prow')).every(r=>r.offsetHeight>0)")
        assert js("outputCard.querySelector('#volFader').offsetHeight")==layout[6]
        js("outputCard.querySelectorAll('summary').forEach(el=>el.click())")
        js("""(()=>{
            const input=outputCard.querySelector('[data-id="out.norm_target_lufs"] input');
            input.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true}));
            input.value='-16';
            for(const type of ['input','change']) input.dispatchEvent(new Event(type,{bubbles:true}));
        })()""")
        assert wait_param_live(b,'out.norm_target_lufs',-16,tol=.01)
        js("outputCard.querySelector('.sg-open').click()")
        print("PASS Output")
        results=js("""(()=>{
          const ui=window.__pultUi;
          const all=s=>Array.from(document.querySelectorAll(s));
          const bars=all('.bidir-bar');
          const val=(e,k)=>e.style.getPropertyValue('--'+k);
          const data={agc2:{gain_low_db:3,gain_high_db:-3},limiter:{gr_db:-6,clips_total:10},
            multiband:{active_bands:3,bands:Array.from({length:6},()=>({gr_db:-12}))}};
          const sizes=[];
          for (const n of [3,4,6]){
            data.multiband.active_bands=n;
            ui.applyMeters({out_peak_db:[0,-6],out_rms_db:[-15,-16],widgets:data});
            const tracks=all('.gr-col .seg-bar').filter(x=>x.offsetWidth);
            sizes.push([n,tracks.length,Math.min(...tracks.map(x=>x.offsetWidth)),
              all('.gr-col:not(.neutral) .m-read').every(x=>x.scrollWidth<=x.clientWidth+1)]);
          }
          const levels=[val(bars[0],'up'),val(bars[0],'down'),val(bars[1],'up'),val(bars[1],'down'),
            val(document.querySelector('.seg-bar:not(.lim-bar)'),'fill'),val(document.querySelector('.pk article .pk-limiter i'),'pct'),sgPeakL.textContent,sgPeakR.textContent];
          const bounds=all('#strips>section').map(c=>[c.dataset.strip,c.scrollHeight-c.clientHeight,c.scrollWidth-c.clientWidth]);
          ui.applyMeters(null);
          return {levels,sizes,bounds,empty:[val(bars[0],'up'),val(bars[1],'down'),val(document.querySelector('.pk article .pk-limiter i'),'pct'),sgPeakL.textContent,sgPeakR.textContent]};
        })()""")
        print(results)
        assert results["levels"]==["25%","0%","0%","25%","50%","50%","0.0","-6.0"]
        assert results["empty"]==["0%","0%","0%","—","—"]
        assert all(n==actual and width>=12 and ok for n,actual,width,ok in results["sizes"])
        assert all(dh<=2 and dw<=2 for _,dh,dw in results["bounds"])
        b.demo_action("unplug")
        time.sleep(1)
        b.demo_action("replug")
        assert wait_can_write(b,12)
        time.sleep(1)
        assert js("document.querySelectorAll('[data-strip=out] .sg-output-group .placeholder-swap').length")==3
        print("PASS Studio meters and reconnect")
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
