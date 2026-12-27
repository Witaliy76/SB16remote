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
            for w,h in ((1424,860),(1058,641),(806,493)):
                page.set_viewport_size(dict(width=w,height=h))
                for view in (["dashboard","editor"] if adaptive else ["dashboard"]):
                    if view=="editor":
                        card.locator(".sg-open").click()
                    page.wait_for_timeout(300)
                    name=f"{int(mono)}{int(adaptive)}-{view}-{w}-{code}"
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
                    assert layout[0]<=1 and not layout[1] and layout[2]<=1 and layout[3]>w*.45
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
        for key,value in (("color_db",-1.4),("amount",71)):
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
        check("max_cut_db",3.)
        page.keyboard.press("Escape")
        def wait_meter(state):
            page.wait_for_function(
                "s=>document.querySelector('.ae-meter')?.dataset.available===s",arg=state)
        wait_meter("yes")
        b.demo_action("silence",True)
        page.wait_for_timeout(450)
        wait_meter("yes")
        quiet = b.get_meters()["widgets"]["adaptive_eq"]
        assert all(v is not None for v in quiet.values())
        assert all(v == 0 for k,v in quiet.items() if ".held_" in k)
        b.demo_action("silence",False)
        mod.adaptive.start=time.monotonic()
        wait_meter("yes")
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
