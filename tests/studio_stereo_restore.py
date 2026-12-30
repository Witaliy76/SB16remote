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
        power=page.locator('[data-strip=mono] .block-toggle')
        def check(expected):
            for _ in range(60):
                live=b.get_state()["block_live"]["by_name"]
                actual=tuple(bool(live[k]["enabled"]) for k in ("mono","stereo"))
                if actual==expected and power.is_enabled():
                    return
                page.wait_for_timeout(100)
            raise AssertionError((expected,actual))
        for index in [0,1]:
            page.locator('.nc-mode button').nth(index).click()
            check((True,bool(index)))
            power.click()
            check((False,False))
            page.reload()
            page.evaluate("window.pywebview={api:window};window.dispatchEvent(new Event('pywebviewready'));true")
            page.wait_for_selector(".nc-plus")
            page.wait_for_timeout(600)
            check((False,False))
            power.click()
            check((True,bool(index)))
            print("restored",index)
        page.set_viewport_size(dict(width=806,height=493))
        for state in ("dashboard","editor","editor-log","dashboard-log"):
            if state=="editor":
                page.locator(".strip-out .sg-open").click()
            if state=="editor-log":
                page.evaluate("document.getElementById('logToggle').click()")
            if state=="dashboard-log":
                page.keyboard.press("Escape")
            page.evaluate("document.querySelector('#strips').scrollTop=9999")
            page.wait_for_timeout(450)
            assert page.evaluate("""()=>{
                const label=document.querySelector('.strip-out [data-db="-42"]')
                const r=label.getBoundingClientRect()
                return r.height>0 && r.bottom<=innerHeight && r.top>=0 &&
                    [...label.parentElement.children].every(e=>e===label||!e.offsetHeight||
                    e.getBoundingClientRect().bottom<=r.top||e.getBoundingClientRect().top>=r.bottom)
            }"""),state
            page.screenshot(path=str(Path(os.environ["LAYOUTS"])/f"level-{state}.png"))
        assert not errors,errors
    finally:
        b.close()

if __name__=="__main__":
    with patch.object(serial,"Serial",side_effect=AssertionError("COM forbidden")), tempfile.TemporaryDirectory() as d, sync_playwright() as pw:
        Path(os.environ.setdefault("LAYOUTS",d)).mkdir(parents=True,exist_ok=True)
        browser=pw.chromium.launch(executable_path=os.getenv("CHROMIUM"))
        page=browser.new_page(locale="ru-RU", viewport={"width":1058,"height":641})
        page.set_default_timeout(12000)
        run(page,Path(d),"all")
        browser.close()
