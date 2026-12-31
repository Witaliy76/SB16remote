"""Chromium + real PultBridge + in-memory v1 transport. No hardware."""
import sys
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge
import serial


def run(page, directory, mono, adaptive):
    b = bridge.PultBridge(demo=True, v1_handshake=True, volume_on_subscribe=True, demo_mono=mono, demo_adaptive_eq=adaptive,
                          settings_path=directory / f"settings-{mono}-{adaptive}.json")
    b.start()
    try:
        errors=[]
        page.on("pageerror", lambda e: (errors.append(e),print(e)))
        for name in ("get_state", "get_meters", "get_model", "get_device_presets",
                     "get_logs", "get_ui_settings", "set_ui_settings", "get_ui_languages",
                     "set_block","set_param", "demo_action"):
            page.expose_function(name, getattr(b, name))
        page.goto((ROOT/"ui/index.html").as_uri())
        page.evaluate("window.pywebview={api:window};window.dispatchEvent(new Event('pywebviewready'));true")
        page.wait_for_selector(".sg-open",timeout=25000)
        page.wait_for_timeout(800)
        page.wait_for_function("document.querySelector('#studioAbout').textContent.trim()==='О программе'")
        if adaptive:
            page.wait_for_function("""()=>document.querySelector('[data-id="adaptive_eq.color_db"] .pnum')?.textContent.includes(',')""")
        for opened in (False, True):
            if page.locator("#logDrawer:not(.collapsed)").count() != int(opened):
                page.locator("#logToggle").click()
            page.wait_for_selector("#logDrawer:not(.collapsed)" if opened else "#logDrawer.collapsed")
            for ms in (0,1):
                if ms or opened:
                    assert b.set_param("agc2.mode",ms)["ok"]
                    page.wait_for_selector(".sg-ms",state="attached" if ms else "detached")
                for quality,count in [(2,6),(1,4),(0,3)]:
                    assert b.set_param("multiband.quality",quality)["ok"]
                    page.wait_for_function("n=>document.querySelectorAll('.gr-col:not(.neutral)').length===n",arg=count)
                    for w,h in [(948,573),(806,493),(1058,641),(1424,860)]:
                        page.set_viewport_size(dict(width=w,height=h))
                        page.wait_for_timeout(220)
                        data=page.evaluate("""()=>{
                          const grid=document.querySelector('#strips');
                          const widths=s=>[...grid.querySelectorAll(s)].filter(e=>e.offsetHeight).map(e=>e.offsetWidth);
                          return {base:parseInt(grid.style.getPropertyValue('--studio-meter')),
                            agc:widths('.bidir-bar'), mb:widths('.gr-col:not(.neutral) .seg-bar'),
                            lim:widths('.pk article .pk-limiter i'),
                            peakWidth: Math.round(Math.min(49,document.querySelector('.pk article .pk-limiter').getBoundingClientRect().width*.7)), output:widths('.out-meters .bars'),
                            clipped:[...grid.querySelectorAll('.agc-body,.meter-track,.gr-body,.pk article')].filter(e=>e.scrollWidth>e.clientWidth+1).map(e=>[e.className,e.clientWidth,e.scrollWidth,...Array.from(e.children,c=>[c.className,c.offsetWidth])])}
                        }""")
                        base=data["base"]
                        print(ms,count,w,base,data["output"],data["clipped"])
                        assert data["agc"]==[base]*(4 if ms else 2),data
                        assert data["mb"]==[base]*count and data["lim"]==[data["peakWidth"]] and data["peakWidth"]>0,data
                        assert data["output"]==[int(base*1.1+.5)]*2,data
                        assert not data["clipped"],data
                        if opened and adaptive:
                            heights = page.evaluate("""() => ['.ae-meter','.pk article .pk-limiter i','.gr-body'].map(
                                s=>document.querySelector(s).clientHeight)""")
                            assert min(heights)>=60,(w,h,heights)
                            clipped = page.evaluate("""()=>[...document.querySelectorAll(
                                '.mono-flip,.gr-col:not(.neutral) .m-lab')].filter(el=>{
                                  const r=el.getBoundingClientRect(),card=el.closest('.strip').getBoundingClientRect();
                                  return r.bottom>card.bottom+1 || el.scrollHeight>el.clientHeight+1;
                                }).map(el=>el.textContent)""")
                            assert not clipped,(w,h,clipped)
                        if os.getenv("LAYOUTS"):
                            page.screenshot(path=str(Path(os.environ["LAYOUTS"])/f"meters-{opened}-{adaptive}-{ms}-{count}-{w}.png"))
        assert not errors,errors
    finally:
        b.close()

if __name__=="__main__":
    with patch.object(serial,"Serial",side_effect=AssertionError("COM forbidden")), tempfile.TemporaryDirectory() as d, sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.getenv("CHROMIUM"))
        for mono,adaptive in [(True,True),(True,False)]:
            page=browser.new_page(locale="ru-RU", viewport={"width":1280,"height":800})
            page.set_default_timeout(6000)
            run(page,Path(d),mono,adaptive)
            page.close()
        browser.close()
