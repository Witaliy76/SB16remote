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


def layouts(page, mono):
    folder=Path(os.environ["LAYOUTS"])
    folder.mkdir(parents=True,exist_ok=True)
    for code in ("ru","en"):
        page.locator("#language").select_option(code)
        for width,height in [(1424,860),(1058,641),(948,573),(806,493)]:
            page.set_viewport_size(dict(width=width,height=height))
            for state in (["dashboard","advanced","journal","editor"] if mono else ["dashboard","journal"]):
                if state=="advanced": page.click('[data-strip="mono"] .adv-toggle')
                if state=="journal": page.click("#logToggle")
                if state=="editor": page.click('[data-strip="mono"] .sg-open')
                page.wait_for_timeout(240)
                name=f"{'mono' if mono else 'nomono'}-{state}-{width}-{code}"
                layout=page.evaluate("""()=>{
                  const q=s=>document.querySelector(s), rect=s=>q(s).getBoundingClientRect();
                  const cards=[...document.querySelectorAll('#strips>section')];
                  const overflow=cards.filter(e=>e.scrollWidth-e.clientWidth>1 || e.scrollHeight-e.clientHeight>1).map(e=>[e.dataset.strip,e.scrollWidth-e.clientWidth,e.scrollHeight-e.clientHeight]);
                  return [Math.round(rect('.strip-eq').width),overflow,rect('#strips').bottom<=rect('#logDrawer').top+1,
                          q('#logBody').clientHeight, q('#logTools').scrollHeight-q('#logTools').clientHeight,
                          q('#app').scrollWidth-innerWidth];
                }""")
                print(name,layout)
                eq,overflow,separate,log_height,tools_overflow,extra_width=layout
                assert eq>width*.45 and separate and extra_width<=1, (name,layout)
                assert all(x<=1 and state=="editor" and width==806 for _,x,y in overflow), (name,layout)
                if mono and state=="dashboard":
                    assert page.locator("#strips").evaluate("""grid =>
                      grid.scrollHeight <= grid.clientHeight+1 &&
                      grid.scrollWidth <= grid.clientWidth+1 &&
                      grid.querySelector(".eq-x").getBoundingClientRect().bottom <=
                        grid.querySelector(".strip-eq .sg-quick").getBoundingClientRect().top+1
                    """), name
                    assert page.locator(".gr-col .frequency").all_text_contents()==[
                        "<120","120–700","700–5000",">5000"]
                if state=="journal":
                    assert log_height>=32 and tools_overflow<=1, (name,layout)
                    assert page.locator("#logClear").bounding_box()["y"] == page.locator("#logPause").bounding_box()["y"]
                page.screenshot(path=str(folder/(name+".png")))
                if state=="journal": page.click("#logToggle")
                if state=="editor":
                    editor=page.locator('.sg-editor[data-strip="mono"]')
                    polarity=editor.locator('[data-id="mono.polarity"]')
                    toggle=editor.locator(".adv-toggle")
                    assert not polarity.is_visible()
                    toggle.click()
                    assert polarity.is_visible()
                    polarity.scroll_into_view_if_needed()
                    row,button=polarity.bounding_box(),toggle.bounding_box()
                    assert 0 <= row["y"]-button["y"]-button["height"] <= 12
                    assert button["y"]>=0 and row["y"]+row["height"]<=height
                    page.screenshot(path=str(folder/(name+"-open.png")))
                    toggle.click()
                    assert not polarity.is_visible()
                    page.keyboard.press("Escape")
                if state=="advanced": page.click('[data-strip="mono"] .adv-toggle')
    page.set_viewport_size(dict(width=1280,height=800))



def run(page, directory, mono, baseline):
    b = bridge.PultBridge(demo=True, v1_handshake=True, volume_on_subscribe=True, demo_mono=mono,
                          settings_path=directory / "settings.json")
    b.start()
    try:
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        calls = []
        def read_scope():
            calls.append(time.monotonic())
            return b.demo_scope_pair()

        for name in ("get_state", "get_meters", "get_model", "get_device_presets",
                     "get_logs", "get_ui_settings", "set_ui_settings", "get_ui_languages",
                     "set_param", "demo_action", "demo_scope_pair"):
            page.expose_function(name, read_scope if name=="demo_scope_pair" else getattr(b, name))
        page.goto((ROOT/"ui/index.html").as_uri())
        page.evaluate("window.pywebview={api:window};window.dispatchEvent(new Event('pywebviewready'));true")
        page.wait_for_selector(".sg-open")
        page.wait_for_timeout(800)
        order = page.locator("#strips>section").evaluate_all("els=>els.map(e=>e.dataset.strip)")
        print("order",order)
        card = page.locator('[data-strip="mono"]')
        if mono:
            print("mono",card.inner_text(),card.locator("select").count(), "mask",b._demo_module._selected.hex())
        if os.getenv("LAYOUTS"):
            layouts(page,mono)
        def check(pid, val, ui=False):
            mod = b._demo_module
            def values():
                return {p.param_id:mod._values[p.index] for p in mod._params}
            before = values()
            assert before[pid] != val, (pid,val)
            if ui:
                sel = card.locator(f'[data-id="{pid}"] select')
                if baseline:
                    assert sel.is_visible() and sel.is_enabled()
                    sel.dispatch_event("pointerdown")
                    sel.select_option(str(val))
                else:
                    button = card.locator(f'[data-id="{pid}"] button[value="{val}"]')
                    assert button.is_visible() and button.is_enabled()
                    button.click()
            else:
                assert b.set_param(pid,val)["ok"],pid
            for _ in range(80):
                page.wait_for_timeout(60)
                live=b.get_state()["param_live"]["by_id"][pid]
                if live["value"]==val and live["status"] in ("live","confirmed","unchanged"):
                    break
            else:
                raise AssertionError((pid,live))
            if ui and not baseline:
                page.wait_for_function("(x)=>document.querySelector(x)?.getAttribute('aria-pressed')==='true'",
                    arg=f'[data-id="{pid}"] button[value="{val}"]')
                if pid == "mono.mode":
                    inv = card.locator(".mono-route").get_attribute("data-flip") == "1"
                    assert card.locator(".formula").text_content() == ["","(L−R)/2" if inv else "(L+R)/2","L","−R" if inv else "R"][val]
                    assert card.locator(".mono-route path").evaluate_all(
                        "ps=>ps.map(p=>!!p.getAttribute('d'))") == [val!=3,val!=2,True,True]
            after=values()
            assert {k for k in after if after[k]!=before[k]}=={pid} and after[pid]==val
            print(pid,val,live["status"])
        if mono:
            # Как в прошивке: mono.polarity помечен ADVANCED, пульт прячет его до раскрытия.
            polarity = card.locator('[data-id="mono.polarity"]')
            assert not polarity.is_visible()
            card.locator(".adv-toggle").click()
            gap = card.evaluate("""c => c.querySelector('[data-id="mono.polarity"]').getBoundingClientRect().top - c.querySelector(".adv-toggle").getBoundingClientRect().bottom""")
            assert -1 <= gap <= 12, gap
            assert polarity.is_visible()
            if not baseline:
                assert len(card.locator("select").all()) == 2
                assert [sel.input_value() for sel in card.locator("select").all()] == ["0","1"]
                assert card.locator("[data-mono-meter]").count() == 3
                for code, labels in [("ru",["Моно","Режим","Полярность","Корреляция","Потери в моно","Инверсия R"]),
                                     ("en",["Mono","Mode","Polarity","Correlation","Mono loss","R inverted"])]:
                    page.locator("#language").select_option(code)
                    page.wait_for_timeout(300)
                    print(code,card.evaluate("e=>[e.clientWidth,e.scrollWidth,e.clientHeight,e.scrollHeight]"))
                    assert all(label in card.inner_text() for label in labels),card.inner_text()
                    if os.getenv("SHOTS"):
                        page.screenshot(path=f"{os.environ['SHOTS']}/mono-{code}.png")
                assert all(t != "—" for t in card.locator("[data-mono-meter]").all_inner_texts())
            if not baseline:
                card.locator(".sg-open").click()
            check("mono.mode",1,True)
            if not baseline and os.getenv("LAYOUTS"):
                page.set_viewport_size(dict(width=1424,height=860))
                for code in ("ru","en"):
                    page.locator("#language").select_option(code)
                    page.wait_for_timeout(350)
                    page.screenshot(path=str(Path(os.environ["LAYOUTS"])/f"sum-{code}.png"))
            if not baseline:
                assert not calls
                card.locator(".mono-view").click()
                page.wait_for_function("document.querySelector('.mono-scope')._frames?.length>1",timeout=3000)
                page.wait_for_function("document.querySelector('.formula').textContent==='(L−R)/2'",timeout=35000)
                assert card.locator('[data-mono-meter="mono.corr"]').inner_text().startswith("-")
                if os.getenv("LAYOUTS"):
                    page.screenshot(path=str(Path(os.environ["LAYOUTS"])/"scope-auto.png"))
                page.wait_for_function("document.querySelector('.formula').textContent==='(L+R)/2'",timeout=16000)
                b._scope_caps = 1 << 17
                card.locator(".mono-view").wait_for(state="hidden",timeout=3000)
                count = len(calls)
                page.wait_for_timeout(350)
                assert count == len(calls)
                b._scope_caps = 1 << 25
                card.locator(".mono-view").wait_for(state="visible",timeout=3000)
            check("mono.polarity",2,True)
            if baseline:
                return
            page.wait_for_function("document.querySelector('.formula').textContent==='(L−R)/2'")
            card.locator(".mono-view").click()
            page.wait_for_function("document.querySelector('.mono-scope')._frames?.length>1",timeout=3000)
            if os.getenv("LAYOUTS"):
                for code in ("ru","en"):
                    page.locator("#language").select_option(code)
                    page.wait_for_timeout(350)
                    page.screenshot(path=str(Path(os.environ["LAYOUTS"])/f"scope-{code}.png"))
            check("mono.mode",2,True)
            check("mono.mode",3,True)
            page.keyboard.press("Escape")
            check("mono.mode",0,True)
            check("mono.polarity",0,True)
            page.wait_for_timeout(400)
            assert card.locator('[data-mono-meter="mono.flipped"]').inner_text()=="off"
            check("mono.polarity",1,True)
            b.demo_action("stop_meters", True)
            page.wait_for_function("""[...document.querySelectorAll('[data-mono-meter]')].every(e=>e.textContent==='—')""",timeout=6000)
            b.demo_action("stop_meters", False)
            page.wait_for_function("""[...document.querySelectorAll('[data-mono-meter]')].every(e=>e.textContent!=='—')""",timeout=6000)
            assert not errors,errors
        else:
            assert not card.count()
        assert order==(["mono"] if mono else [])+["tone","agc2","multiband","limiter","out"]
        for key,val in [("tone.p1_gain",2),("agc2.mode",1),("multiband.quality",2),("limiter.ceiling_db",-3)]:
            check(key,val)
        if not baseline:
            def ranges(expected):
                page.wait_for_function("""expected => JSON.stringify(expected) === JSON.stringify(
                    [...document.querySelectorAll('.gr-col .frequency')].map(e=>e.textContent))""",
                    arg=expected,timeout=4000)
            ranges(["<100","100–250","250–800","800–2500","2500–7000",">7000"])
            check("multiband.xover_1_ofs_oct",1)
            check("multiband.xover_2_ofs_oct",-1)
            ranges(["<200","200–202","202–800","800–2500","2500–7000",">7000"])
            check("multiband.xover_1_ofs_oct",0)
            check("multiband.xover_2_ofs_oct",0)
            check("multiband.quality",0)
            ranges(["<200","200–3000",">3000"])
            assert not errors,errors
    finally:
        b.close()


if __name__=="__main__":
    with patch.object(serial,"Serial",side_effect=AssertionError("COM forbidden")), tempfile.TemporaryDirectory() as d, sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.getenv("CHROMIUM"))
        for mono in ([True] if "--baseline" in sys.argv else [False,True]):
            page=browser.new_page(viewport={"width":1280,"height":800})
            run(page,Path(d),mono,"--baseline" in sys.argv)
            page.close()
        browser.close()
