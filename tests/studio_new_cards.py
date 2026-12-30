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
    b = bridge.PultBridge(demo=True, v1_handshake=True, volume_on_subscribe=True, demo_mono=mono, demo_new_cards=adaptive, demo_adaptive_eq=True,
                          settings_path=directory / f"settings-{mono}-{adaptive}.json")
    b.start()
    try:
        errors=[]
        page.on("pageerror", lambda e: (errors.append(e),print(e)))
        for name in ("get_state", "get_meters", "get_model", "get_device_presets",
                     "get_logs", "get_ui_settings", "set_ui_settings", "get_ui_languages",
                     "set_block","set_param", "demo_action", "demo_scope_pair"):
            page.expose_function(name, getattr(b, name))
        page.goto((ROOT/"ui/index.html").as_uri())
        page.evaluate("window.pywebview={api:window};window.dispatchEvent(new Event('pywebviewready'));true")
        page.wait_for_selector(".sg-open",timeout=25000)
        page.wait_for_timeout(800)
        page.wait_for_function("document.querySelector('#studioAbout').textContent.trim()==='О программе'")
        page.wait_for_selector(".nc-hit")
        assert len(page.locator("#strips > section").all())==8
        assert not page.locator(".mono-view:visible").count()
        power=page.locator('[data-strip=mono] .block-toggle')
        slots=["mono"]*int(mono)+["stereo"]*int(adaptive)
        def cycle():
            def snapshot():
                live=b.get_state()["block_live"]["by_name"]
                return [bool(live[k]["enabled"]) for k in slots]
            initial=snapshot()
            assert any(initial)
            for target in [[False]*len(slots),initial]:
                power.click()
                for _ in range(60):
                    page.wait_for_timeout(100)
                    if snapshot()==target and power.is_enabled(): break
                assert snapshot()==target,(initial,target,snapshot())
        cycle()
        if not mono:
            assert not page.locator(".nc-summary .nc-line:first-child i i").is_visible()
        for mode in ([0,1] if adaptive and mono else [0]):
            if mode:
                page.locator('.nc-mode button').nth(2).click()
                page.wait_for_selector('.nc-dim')
                page.locator('.nc-mode button').nth(2).evaluate("e=>e.blur()")
            name="legacy" if not adaptive else "without" if not mono else "mono" if mode else "stereo"
            for w,h in [(1424,860),(1058,641),(806,493)]:
                page.set_viewport_size(dict(width=w,height=h))
                page.wait_for_timeout(450)
                overflow=page.evaluate("""()=>[...document.querySelectorAll('#strips>.strip')].map(e=>[e.dataset.strip,e.scrollWidth-e.clientWidth,e.scrollHeight-e.clientHeight])""")
                assert not any(x>1 or y>1 for _,x,y in overflow),(name,w,overflow)
                if adaptive:
                    rect=page.locator('[data-id="bass_punch.strength"] input').bounding_box()
                    assert rect["height"]>rect["width"],rect
                print(name,w,"ok")
                page.screenshot(path=str(Path(os.environ["LAYOUTS"])/f"{name}-{w}.png"))
                if w==806:
                    page.evaluate("document.querySelector('#strips').scrollTop=9999")
                    page.wait_for_timeout(250)
                    page.screenshot(path=str(Path(os.environ["LAYOUTS"])/f"{name}-{w}-bottom.png"))
                    page.evaluate("document.querySelector('#strips').scrollTop=0")
            if mono:
                page.set_viewport_size(dict(width=1058,height=740))
                page.locator('[data-strip=mono] .sg-open').click()
                page.wait_for_timeout(300)
                page.screenshot(path=str(Path(os.environ["LAYOUTS"])/f"{name}-editor.png"))
                if adaptive and mode==0:
                    assert page.locator(".mono-meters canvas").first.is_visible()
                    page.wait_for_function("document.querySelector('.mono-scope')._frames?.length>1",timeout=3500)
                    page.screenshot(path=str(Path(os.environ["LAYOUTS"])/"scope.png"))
                page.keyboard.press("Escape")
        page.set_viewport_size(dict(width=1058,height=641))
        page.evaluate("""()=>{
          window.commands=[];
          for (const name of ['set_block','set_param']){
            const original=window[name];
            window[name]=(...args)=>{window.commands.push(args);return original(...args)};
          }
        }""")
        if adaptive and mono:
            assert page.locator('.nc-controls .nc-locked').first.evaluate("e=>e.inert")
            page.locator('.nc-mode button').first.click()
            page.wait_for_function("()=>document.querySelector('.nc-mode button').getAttribute('aria-pressed')==='true'")
            assert not b.get_state()['block_live']['by_name']['stereo']['enabled']
            for w,h in [(1424,860),(1058,641),(806,493)]:
                page.set_viewport_size(dict(width=w,height=h))
                page.wait_for_timeout(450)
                page.screenshot(path=str(Path(os.environ["LAYOUTS"])/f"plain-{w}.png"))
            page.set_viewport_size(dict(width=1058,height=641))
            cycle()
            page.locator('.nc-plus').click()
            page.wait_for_selector('.nc-locked',state="detached")
            for key in ('stereo.width_pct','stereo.auto_pct','bass_punch.strength'):
                field=page.locator(f'[data-id="{key}"] input[type=range]')
                before=b.get_state()['param_live']['by_id'][key]['value']
                field.press('ArrowLeft')
                page.wait_for_timeout(750)
                assert b.get_state()['param_live']['by_id'][key]['value']<before,key
            page.locator('[data-strip=bass_punch] .sg-open').click()
            page.wait_for_timeout(400)
            assert page.locator(".nc-wave:visible").count()==2
            page.screenshot(path=str(Path(os.environ["LAYOUTS"])/"punch-editor.png"))
            page.locator('.nc-choices button').nth(1).click()
            page.wait_for_timeout(700)
            assert b.get_state()['param_live']['by_id']['bass_punch.hits']['value']==1
            page.keyboard.press("Escape")
        elif not adaptive:
            assert page.locator('.nc-plus').is_disabled()
            assert not page.locator('.nc-punch input,.nc-controls input').count()
            assert page.locator('[data-strip=bass_punch] .sg-open').is_disabled()
            assert not page.evaluate('window.commands')
        elif not mono:
            assert not page.locator('.nc-plus').is_disabled()
        if mono and adaptive:
            page.locator('[data-strip=adaptive_eq] .sg-open').click()
            row=page.locator('[data-id="adaptive_eq.max_cut_db"]')
            for raw,key,expected in [('2.7','Enter',2.7),('3.4','Tab',3.4),('5','Escape',None),('', 'Tab',None),('99','Tab',6)]:
                page.evaluate('window.commands=[]')
                row.locator('.pval').click()
                field=row.locator('.ae-edit')
                assert len(field.input_value())<=4
                field.fill(raw)
                field.press(key)
                page.wait_for_timeout(550)
                sent=page.evaluate("window.commands")
                assert len(sent)==int(expected is not None),(raw,key,sent)
                if sent: assert abs(sent[0][1]-expected)<.001
            page.keyboard.press("Escape")
        page.mouse.move(0,0)
        page.select_option("#language","en")
        page.wait_for_timeout(350)
        page.screenshot(path=str(Path(os.environ["LAYOUTS"])/f"{name}-en.png"))
        assert not errors,errors
    finally:
        b.close()

if __name__=="__main__":
    with patch.object(serial,"Serial",side_effect=AssertionError("COM forbidden")), tempfile.TemporaryDirectory() as d, sync_playwright() as pw:
        Path(os.environ.setdefault("LAYOUTS",d)).mkdir(parents=True,exist_ok=True)
        browser=pw.chromium.launch(executable_path=os.getenv("CHROMIUM"))
        for mono,adaptive in [(True,True),(True,False),(False,True)]:
            page=browser.new_page(locale="ru-RU", viewport={"width":1280,"height":800})
            page.set_default_timeout(6000)
            run(page,Path(d),mono,adaptive)
            page.close()
        browser.close()
