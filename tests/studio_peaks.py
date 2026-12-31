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


def run(page, directory, scenario):
    b = bridge.PultBridge(demo=True, v1_handshake=True, volume_on_subscribe=True, demo_new_cards=scenario!="old", demo_peaks=scenario, demo_adaptive_eq=True,
                          settings_path=directory / f"settings-{scenario}.json")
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

        page.wait_for_selector(".pk")
        shots=Path(os.environ["LAYOUTS"])
        page.evaluate("""()=>{window.sent=[];const orig=window.set_block;
            window.set_block=(name,on)=>{sent.push([name,on]);return window.drop?{ok:true}:orig(name,on)}}""")
        buttons=page.locator('.pk .nc-mode button')
        def choose(i):
            buttons.nth(i).click()
            page.wait_for_function("i=>document.querySelectorAll('.pk button')[i].getAttribute('aria-pressed')==='true' && !document.querySelectorAll('.pk button')[i].disabled",arg=i)
        def capture(name):
            for w,h in [(1058,641),(806,493),(1424,860)]:
                page.set_viewport_size(dict(width=w,height=h))
                page.evaluate("document.querySelector('#strips').scrollTop=9999")
                for detail in (0,1):
                    if detail:
                        page.locator('.peaks .sg-open').click()
                    page.wait_for_timeout(200)
                    assert "pk." not in page.locator(".peaks").inner_text().lower()
                    assert not page.locator('.peaks [title^="pk."]').count()
                    page.screenshot(path=str(shots/f"{name}-{w}-{detail}.png"))
                    overflow=page.evaluate("""()=>[...document.querySelectorAll('.peaks,.pk,.pk>div,.pk .prow,.pk button')].filter(e=>e.offsetHeight&&(e.scrollWidth-e.clientWidth>2||e.scrollHeight-e.clientHeight>2)).map(e=>[e.className,e.scrollWidth-e.clientWidth,e.scrollHeight-e.clientHeight])""")
                    assert not overflow,(name,w,detail,overflow)
                    print(name,w,detail,"ok")
                    if detail: page.keyboard.press("Escape")
        if scenario=="all":
            capture("lim")
            choose(1)
            capture("pre")
            page.locator('.peaks .sg-open').click()
            page.locator('[data-id="prelimiter.diff"] .pchip').click()
            page.wait_for_timeout(650)
            page.keyboard.press("Escape")
            assert page.locator(".pk-status.warn").count()
            page.screenshot(path=str(shots/"diff.png"))
            choose(2)
            capture("density")
            # Sample label and fill in the same animation frame.
            sample=page.wait_for_function("""()=>{
              const el=document.querySelector('.pk-cut');
              const db=parseFloat(el.querySelector('b').innerText.replace('−','-').replace(',','.'));
              return db < -12 && [db,el.querySelector('i').style.getPropertyValue('--pct')];
            }""").json_value()
            assert sample[0] < -12 and sample[1]=="100%",sample
            page.screenshot(path=str(shots/"saturated.png"))
            page.locator('.peaks .sg-open').click()
            page.locator('[data-id="clipper.ceiling_db"] input[type=range]').press('ArrowLeft')
            page.wait_for_timeout(750)
            assert page.locator(".pk-status.warn").count()
            page.screenshot(path=str(shots/"mismatch.png"))
            page.keyboard.press("Escape")
            assert page.evaluate("sent")==[['prelimiter',1],['prelimiter',0],['clipper',1]]
            page.locator('.peaks .sg-open').click()
            page.locator('[data-id="clipper.ceiling_db"] input[type=range]').press('ArrowRight')
            page.wait_for_timeout(650)
            page.keyboard.press("Escape")
            page.select_option("#language","en")
            page.wait_for_timeout(500)
            capture("english")
            choose(1)
            capture("enpre")
            choose(0)
            capture("enlim")
            choose(2)
            page.evaluate("window.sent=[]")
            page.evaluate("window.drop=true")
            buttons.nth(1).click()
            page.wait_for_timeout(300)
            assert all(buttons.nth(i).is_disabled() for i in range(3))
            page.screenshot(path=str(shots/"waiting.png"))
            page.wait_for_timeout(4300)
            assert page.evaluate("sent")==[['clipper',0]]
            assert buttons.nth(2).get_attribute("aria-pressed")=="true"
            assert "Not confirmed" in page.locator('.pk-status').inner_text()
            page.screenshot(path=str(shots/"timeout.png"))
        elif scenario=="both":
            page.screenshot(path=str(shots/"both.png"))
            assert all(buttons.nth(i).is_enabled() for i in range(3))
            assert not page.evaluate("sent")
            assert "режим" in page.locator(".pk-status").get_attribute("title")
            choose(1)
            assert page.evaluate("sent")==[['clipper',0]]
        elif scenario=="clip":
            assert buttons.nth(1).is_disabled() and buttons.nth(2).is_enabled()
            choose(2)
            choose(0)
            for _ in range(3):
                b.demo_action("unplug")
                page.wait_for_function("!document.querySelector('#connStatus.online')",timeout=12000)
                b.demo_action("replug")
                page.wait_for_selector(".pk .nc-mode button:nth-child(3):enabled",timeout=25000)
                assert page.locator(".pk").count()==1
                assert page.locator('.prow[data-id="limiter.ceiling_db"]').count()==1
            assert page.evaluate("sent")==[['clipper',1],['clipper',0]]
        elif scenario=="pre":
            assert buttons.nth(2).is_disabled()
            choose(1)
            choose(0)
        else:
            assert buttons.nth(1).is_disabled() and buttons.nth(2).is_disabled()
            assert not page.evaluate("sent")
            capture("legacy" if scenario=="none" else "old")
            page.locator('[data-id="limiter.ceiling_db"] input[type=range]').press('ArrowLeft')
            page.wait_for_timeout(750)
            assert b.get_state()['param_live']['by_id']['limiter.ceiling_db']['value'] < -1
            assert not page.evaluate("sent")
        assert not errors,errors
    finally:
        b.close()

if __name__=="__main__":
    with patch.object(serial,"Serial",side_effect=AssertionError("COM forbidden")), tempfile.TemporaryDirectory() as d, sync_playwright() as pw:
        Path(os.environ.setdefault("LAYOUTS",d)).mkdir(parents=True,exist_ok=True)
        browser=pw.chromium.launch(executable_path=os.getenv("CHROMIUM"))
        for scenario in os.getenv("PEAK_CASES","clip,all,pre,both,none,old").split(","):
            print(scenario)
            page=browser.new_page(locale="ru-RU", viewport={"width":1280,"height":800})
            page.set_default_timeout(9000)
            run(page,Path(d),scenario)
            page.close()
        browser.close()
