"""Visual spectrum scenarios on the in-memory v1 bridge, no COM."""
import os, sys, tempfile
from pathlib import Path
from unittest.mock import patch
import serial
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import bridge

def run(page,b,out):
    errors=[]
    page.on("pageerror",lambda e: (errors.append(e),print(e)))
    for fn in ("get_state","get_meters","get_model","get_device_presets","get_logs",
               "get_ui_settings","set_ui_settings","get_ui_languages","set_block",
               "set_param","demo_action","demo_scope_pair"):
        page.expose_function(fn,getattr(b,fn))
    page.goto((ROOT/"ui/index.html").as_uri())
    page.evaluate("window.pywebview={api:window};window.dispatchEvent(new Event('pywebviewready'));true")
    page.wait_for_selector(".pk",timeout=25000)
    page.wait_for_timeout(1200)

    for lang in ('ru','en'):
        page.select_option('#language',lang)
        page.wait_for_timeout(500)
        for w,h in [(806,493),(1058,641),(1424,860)]:
            page.set_viewport_size(dict(width=w,height=h))
            def shot(name):
                page.wait_for_timeout(280)
                page.screenshot(path=out/f"{lang}-{w}-{name}.png")
            shot('dash')
            page.click('.strip:has(.eq-plot) .sg-open')
            for mode in ('64','32','fill'):
                page.select_option('.spec-mode',mode)
                shot(mode)
            page.select_option('.spec-mode','64')
            for scene in ('quiet','none','old'):
                page.select_option('.spec-scene',scene)
                if scene=='none':
                    page.wait_for_function("document.querySelector('.spec-note').textContent.length>0")
                assert page.inner_text('.spec-note')
                shot(scene)
            page.select_option('.spec-scene','music')
            page.wait_for_timeout(250)
            page.click('.spectrum-tools input')
            page.click('.spectrum-tools input')
            page.evaluate("""() => {
              window.latencies=[];
              window.inputWatch?.abort();
              window.inputWatch=new AbortController();
              document.querySelector('.sg-editor').addEventListener('input',()=>{
                const t=performance.now();
                requestAnimationFrame(()=>latencies.push(performance.now()-t));
              },{signal:inputWatch.signal});
            }""")
            slider=page.locator('.eq-gain-row input[type=range]:visible').nth(3)
            assert slider.is_enabled()
            box=slider.bounding_box()
            x,y=box['x']+box['width']/2,box['y']+box['height']/2
            page.mouse.move(x,y)
            page.mouse.down()
            page.mouse.move(x,y-16,steps=12)
            page.mouse.move(x,y+14,steps=16)
            page.mouse.up()
            page.wait_for_timeout(450)
            delays=page.evaluate('latencies')
            assert len(delays)>3,delays
            print('input',len(delays),round(max(delays),1))
            dot=page.locator('.sg-dot.selected').first.bounding_box()
            x,y=dot['x']+dot['width']/2,dot['y']+dot['height']/2
            page.mouse.move(x,y)
            page.mouse.down()
            page.mouse.move(x,y-8,steps=5)
            assert page.locator('.sg-dot.moving').count()
            page.mouse.up()
            page.wait_for_timeout(300)
            if w==806:
                for key in ('hpf','tilt','lpf'):
                    panel=page.locator(f'.sg-editor [data-filter="{key}"]')
                    panel.scroll_into_view_if_needed()
                    assert panel.evaluate("""e=>{
                      const r=e.getBoundingClientRect();
                      return [r.top+5,r.bottom-5].every(y=>e.contains(document.elementFromPoint(r.left+r.width/2,y)));
                    }"""),key
                shot('filters')
            page.click('.sg-editor .sg-open')
            print(lang,w)
    page.click('.strip:has(.eq-plot) .sg-open')
    page.select_option('.spec-mode','32')
    page.click('.spectrum-tools input')
    page.click('.spectrum-tools button')
    page.wait_for_timeout(500)
    assert b.get_ui_settings()['spectrum']==dict(mode='32',on=False,peaks=False)
    page.reload()
    page.evaluate("window.pywebview={api:window};window.dispatchEvent(new Event('pywebviewready'));true")
    page.wait_for_selector('.spectrum-tools',timeout=20000)
    page.wait_for_timeout(500)
    assert page.input_value('.spec-mode')=='32'
    assert not page.is_checked('.spectrum-tools input')
    assert page.get_attribute('.spectrum-tools button','aria-pressed')=='false'
    page.click('.strip:has(.eq-plot) .sg-open')
    assert page.evaluate("""() => {
      const plot=document.querySelector('.eq-plot');
      const card=plot.closest('section');
      const state={demo:false,link_status:'online'};
      const visible=q=>!!card.querySelector(q).getClientRects().length;
      window.eqSpectrum.deviceSource={subscribe(){return ()=>{}}};
      window.eqSpectrum(card,plot,state);
      const supported=visible('.spec-mode') && visible('.spectrum-tools label')
        && !visible('.spec-scene') && !card.querySelector('.spectrum-tools button').disabled;
      delete window.eqSpectrum.deviceSource;
      window.eqSpectrum(card,plot,state);
      return supported && !visible('.spec-mode') && card.querySelector('.spectrum-tools button').disabled;
    }""")
    assert not errors,errors

if __name__=="__main__":
    with patch.object(serial,"Serial",side_effect=AssertionError("COM forbidden")), tempfile.TemporaryDirectory() as d,sync_playwright() as pw:
        out=Path(os.environ.get("LAYOUTS",ROOT.parent/"spectrum-shots"))
        out.mkdir(exist_ok=True,parents=True)
        browser=pw.chromium.launch(channel="msedge")
        page=browser.new_page(locale="ru-RU")
        page.set_default_timeout(4500)
        b=bridge.PultBridge(demo=True,demo_admin=True,v1_handshake=True,volume_on_subscribe=True,demo_new_cards=True,demo_peaks="all",demo_adaptive_eq=True,settings_path=Path(d)/"settings.json")
        b.start()
        try:
            run(page,b,out)
        finally:
            b.close()
            browser.close()
