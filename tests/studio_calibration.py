"""Calibration scenarios on the in-memory v1 bridge, no COM."""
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
               "set_param","demo_action","demo_scope_pair","select_input","calibration_command"):
        page.expose_function(fn,getattr(b,fn))
    page.goto((ROOT/"ui/index.html").as_uri())
    page.evaluate("window.pywebview={api:window};window.dispatchEvent(new Event('pywebviewready'));true")
    page.wait_for_selector(".pk",timeout=25000)
    page.wait_for_timeout(1200)



    page.set_default_timeout(10000)
    for lang,w,h in [("ru",806,493),("en",1058,641),("ru",1424,860)]:
        page.select_option("#language",lang)
        page.set_viewport_size(dict(width=w,height=h))
        page.wait_for_timeout(500)
        page.click("#calOpen")
        panel=page.locator("#calBox")
        def click(text):
            panel.get_by_role("button",name=text,exact=True).click()
        ru=lang=="ru"
        sw=panel.get_by_role("switch")
        sw.click()
        page.wait_for_selector('#calBox [aria-checked=false]')
        page.screenshot(path=str(out/f"{lang}-{w}.png"))
        sw.click()
        page.wait_for_selector('#calBox [aria-checked=true]')
        click("Начать калибровку" if ru else "Start calibration")
        page.click("#calStart")
        page.wait_for_selector("#calGenerator[disabled]")
        page.wait_for_timeout(1800)
        assert page.locator("#calGenerator[disabled]").count()
        assert panel.evaluate("e=>e.scrollHeight<=e.clientHeight+1")
        page.screenshot(path=str(out/f"signal-{w}.png"))
        page.click("#calBox .stop")
        page.wait_for_selector("#calGenerator:not([disabled])")
        click("Далее →" if ru else "Next →")
        page.wait_for_selector("#calFrequency")
        page.fill("#calFrequency","80")
        page.press("#calFrequency","Tab")
        page.click("#calUseTone")
        page.wait_for_selector("#calCut")
        assert float(page.input_value("#calCut"))==80
        page.click("#calStart")
        page.wait_for_selector("#calStart:disabled")
        assert page.input_value("#calBox input[type=range]")==page.get_attribute("#calBox input[type=range]","min")
        page.screenshot(path=str(out/f"cut-{lang}-{w}.png"))
        page.click("#calBox .stop")
        page.wait_for_selector("#calStart:enabled")
        if w==1424:
            click("Выйти без сохранения")
        else:
            click("Далее →" if ru else "Next →")
            page.wait_for_function("()=>document.querySelector('#calBox .current')?.textContent.startsWith('3')")
            if w==806:
                click("+ Поправка")
            click("Далее →" if ru else "Next →")
            click("До" if ru else "Before")
            page.wait_for_selector("#calBox .sel:text-is('До')" if ru else "#calBox .sel:text-is('Before')")
            click("После" if ru else "After")
            page.wait_for_selector("#calBox .sel:text-is('После')" if ru else "#calBox .sel:text-is('After')")
            click("Сохранить" if ru else "Save")
            sw.wait_for()
            click("Закрыть" if ru else "Close")
        page.wait_for_selector("#calBox",state="hidden")
        print(lang,w,"OK")
    assert not errors,errors

if __name__=="__main__":
    with patch.object(serial,"Serial",side_effect=AssertionError("COM forbidden")), tempfile.TemporaryDirectory() as d,sync_playwright() as pw:
        out=Path(os.environ.get("LAYOUTS",ROOT.parent/"cal-shots"))
        out.mkdir(exist_ok=True,parents=True)
        browser=pw.chromium.launch(channel="msedge")
        page=browser.new_page(locale="ru-RU")
        page.set_default_timeout(4500)
        b=bridge.PultBridge(demo=True,demo_calibration=sys.argv[1],demo_admin=True,v1_handshake=True,volume_on_subscribe=True,demo_new_cards=True,demo_peaks="all",demo_adaptive_eq=True,settings_path=Path(d)/"settings.json")
        b.start()
        try:
            run(page,b,out)
        finally:
            b.close()
            browser.close()
