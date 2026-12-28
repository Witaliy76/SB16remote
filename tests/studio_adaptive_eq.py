"""Chromium + real PultBridge + in-memory v1 transport. No hardware."""
import sys
import os
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge
import serial


def run(page, directory, mono, adaptive):
    b = bridge.PultBridge(demo=True, v1_handshake=True, volume_on_subscribe=True, demo_mono=mono, demo_adaptive_eq=adaptive,
                          settings_path=directory / "settings.json")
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
        order = page.locator("#strips>section").evaluate_all("els=>els.map(e=>e.dataset.strip)")
        print("order",order)

        assert order == (["mono"] if mono else []) + (["adaptive_eq"] if adaptive else []) + [
            "tone","agc2","multiband","limiter","out"]
        card = page.locator('[data-strip=adaptive_eq]')
        mod = b._demo_module
        if not adaptive and mono:
            assert len(mod._params) == 136 and mod.layout_fp == 0x4AA5483D
        if adaptive:
            assert len(b.get_meters()["widgets"]["adaptive_eq"]) == 10
            mod.adaptive.start -= 18
            mod.adaptive.last -= 10
        folder = os.getenv("LAYOUTS")
        if folder:
            Path(folder).mkdir(parents=True,exist_ok=True)
        for code in ("ru","en"):
            page.locator("#language").select_option(code)
            for w,h in ((1424,860),(1058,641),(948,573),(806,493)):
                page.set_viewport_size(dict(width=w,height=h))
                for view in (["dashboard","editor"] if adaptive else ["dashboard"]):
                    if view=="editor":
                        card.locator(".sg-open").click()
                    page.wait_for_timeout(300)
                    name=f"{int(mono)}{int(adaptive)}-{view}-{w}-{code}"
                    if adaptive:
                        # innerText alone misses units added by CSS generated content.
                        units = card.locator(".prow[data-id] .pval:visible").evaluate_all("""els => els.map(el => [
                            el.closest('.prow').dataset.id,
                            el.innerText,
                            getComputedStyle(el, '::after').content
                        ])""")
                        assert len(units) == (10 if view == "editor" else 2), (name, units)
                        for key, value, suffix in units:
                            unit = "%" if key == "adaptive_eq.amount" else ("дБ" if code == "ru" else "dB")
                            assert suffix in ("none", "normal"), (name, key, suffix)
                            assert value.strip().endswith(unit) and value.count(unit) == 1, (name, key, value)
                    layout=page.evaluate("""()=>{
                      const grid=document.querySelector('#strips');
                      const cards=[...grid.querySelectorAll(':scope>section')];
                      const over=cards.filter(e=>e.scrollWidth-e.clientWidth>1 ||
                        (!e.classList.contains('sg-editor') && e.scrollHeight-e.clientHeight>1));
                      return [grid.scrollWidth-grid.clientWidth,over.map(e=>[e.dataset.strip,
                        e.scrollWidth-e.clientWidth,e.scrollHeight-e.clientHeight]),
                        grid.getBoundingClientRect().bottom-document.querySelector('#logDrawer').getBoundingClientRect().top,
                        document.querySelector('.strip-eq').offsetWidth];
                    }""")
                    print(name,layout)
                    if folder:
                        page.screenshot(path=str(Path(folder)/(name+".png")))
                    assert layout[0]<=1 and not layout[1] and layout[2]<=1 and layout[3]>w*(.37 if adaptive else .45)
                    if view=="dashboard" and adaptive and mono:
                        assert page.locator('#strips').evaluate("e=>e.scrollHeight<=e.clientHeight+1"),name
                        page.click("#logToggle")
                        page.wait_for_timeout(200)
                        assert page.evaluate("""()=>document.querySelector('#strips').getBoundingClientRect().bottom
                          <=document.querySelector('#logDrawer').getBoundingClientRect().top+1""")
                        if folder:
                            page.screenshot(path=str(Path(folder)/(name+"-journal.png")))
                        page.click("#logToggle")
                    if view=="editor":
                        assert card.locator('.ae-key:visible').count()==18
                        # All five targets must be visible and centered on their meters.
                        assert card.evaluate("""e=>{
                          const canvas=e.querySelector('.ae-meter'), r=canvas.getBoundingClientRect();
                          const axis=parseFloat(getComputedStyle(e).getPropertyValue('--ae-axis'));
                          const rows=[...e.querySelectorAll('.ae-targets .prow')];
                          return rows.length===5 && r.top>=e.querySelector('.strip-h').getBoundingClientRect().bottom-1 &&
                            rows.every((row,i)=>{
                              const v=row.querySelector('.pval').getBoundingClientRect();
                              const x=r.left+canvas.clientLeft+axis+(i+.5)*(canvas.clientWidth-axis)/5;
                              const keys=[...row.querySelectorAll('.ae-key')];
                              return Math.abs(x-v.left-v.width/2)<2 && v.top>=r.bottom &&
                                row.getBoundingClientRect().bottom<=e.getBoundingClientRect().bottom &&
                                keys.every(k=>Math.abs(k.getBoundingClientRect().top+k.offsetHeight/2-v.top-v.height/2)<2);
                            });
                        }"""),name
                        protection = card.locator('[data-id="adaptive_eq.protect_db"]')
                        expected = "Если полоса резко" if code=="ru" else "If a band suddenly"
                        assert expected in protection.get_attribute("title")
                        card.locator('.ae-key').last.scroll_into_view_if_needed()
                        if folder and w==806:
                            page.screenshot(path=str(Path(folder)/(name+"-controls.png")))
                        page.keyboard.press("Escape")
        if not adaptive:
            assert not card.count() and not errors
            return

        def check(key,value):
            pid="adaptive_eq."+key
            for _ in range(60):
                page.wait_for_timeout(80)
                item=b.get_state()["param_live"]["by_id"][pid]
                if item["status"]=="confirmed" and abs(item["value"]-value)<.001:
                    print(pid,"confirmed",value)
                    return
            raise AssertionError((pid,item))
        def row(key):
            return card.locator('[data-id="adaptive_eq.'+key+'"]')
        page.set_viewport_size(dict(width=1424,height=860))
        defaults={p.param_id.split(".")[1]:p for p in mod._params if p.param_id.startswith("adaptive_eq.")}
        for key in ("color_db","amount"):
            value=defaults[key].default+defaults[key].step
            row(key).locator("input").press("ArrowRight")
            check(key,value)
        card.locator(".sg-open").click()
        for p in mod._params:
            if not p.param_id.startswith("adaptive_eq.") or not p.is_advanced:
                continue
            key=p.param_id.split(".")[1]
            row(key).locator(".ae-key").last.click()
            check(key,p.default+p.step)
        page.keyboard.press("Escape")
        for enabled in (False,True):
            card.locator(".block-toggle").click()
            page.wait_for_timeout(900)
            assert bool(b.get_state()["block_live"]["by_name"]["adaptive_eq"]["enabled"])==enabled
        card.locator(".sg-open").click()
        row("max_cut_db").locator(".pval").click()
        field=row("max_cut_db").locator(".ae-edit")
        field.fill("2.7")
        field.press("Enter")
        check("max_cut_db",2.7)
        row("max_cut_db").locator(".plab").dblclick()
        check("max_cut_db",defaults["max_cut_db"].default)
        page.keyboard.press("Escape")
        def wait_meter(state):
            page.wait_for_function(
                "s=>document.querySelector('.ae-meter')?.dataset.available===s",arg=state)
        wait_meter("yes")
        for value in (1,0):
            assert b.set_bypass(value)["ok"]
            wait_meter("no" if value else "yes")
        b.demo_action("silence",True)
        page.wait_for_timeout(450)
        wait_meter("yes")
        quiet = b.get_meters()["widgets"]["adaptive_eq"]
        assert all(v is not None for v in quiet.values())
        assert all(v == 0 for k,v in quiet.items() if ".held_" in k)
        b.demo_action("silence",False)
        mod.adaptive.start=time.monotonic()
        wait_meter("yes")
        if mono:
            # Exercise the real renderer synchronously, with a controlled clock.
            assert card.evaluate("""card=>{
              const ctx=card.querySelector('.ae-meter').getContext('2d');
              const clock=performance.now, rect=ctx.fillRect, line=ctx.lineTo;
              let time=clock.call(performance)+301000, grey, marker;
              try {
                performance.now=()=>time;
                ctx.fillRect=function(...args){
                  if(this.fillStyle==='#c1c8cc') grey++;
                  rect.apply(this,args);
                };
                ctx.lineTo=function(x,y){marker=y;line.call(this,x,y)};
                function draw(g,h){
                  grey=0; marker=null;
                  card.drawAdaptive({'adaptive_eq.gain_1_db':g,'adaptive_eq.held_1_db':h});
                  time+=250;
                  return marker;
                }
                const first=draw(1,-.49);
                if (grey || first===null) return false;
                const middle=draw(3,-.5);
                if (!grey || middle>=first) return false;
                draw(NaN,0);
                if(draw(1,0)!==first) return false;
                time+=301000;
                const last=draw(3,0);
                return last<middle && Math.abs((first+last)/2-middle)<.01;
              } finally {
                performance.now=clock;ctx.fillRect=rect;ctx.lineTo=line;
              }
            }""")
        b.demo_action("unplug")
        page.wait_for_function("()=>!document.querySelector('.ae-meter[data-available=yes]')")
        assert not errors,errors
    finally:
        b.close()

if __name__=="__main__":
    with patch.object(serial,"Serial",side_effect=AssertionError("COM forbidden")), tempfile.TemporaryDirectory() as d, sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.getenv("CHROMIUM"))
        for mono,adaptive in [(True,True),(False,True),(True,False),(False,False)]:
            page=browser.new_page(viewport={"width":1280,"height":800})
            page.set_default_timeout(6000)
            run(page,Path(d),mono,adaptive)
            page.close()
        browser.close()
