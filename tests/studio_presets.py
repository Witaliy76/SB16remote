"""Visual preset scenarios on the in-memory v1 bridge, no COM."""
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
    click=page.click
    def scenario(id):
        page.select_option("#prScenario",id)
    def write():
        click(".pr-save")
        click(".pr .primary")
        click(".pr .primary")
    def shot(id):
        page.wait_for_timeout(120)
        page.screenshot(path=out/f"{lang}-{width}-{id}.png")
    def close():
        page.press("body","Escape")
    for lang in ("ru","en"):
        page.select_option("#language",lang)
        page.wait_for_timeout(400)
        for width,height in ((1424,860),(1058,641),(806,493)):
            print(lang,width)
            page.set_viewport_size(dict(width=width,height=height))
            scenario("longName")
            for toggle in page.locator(".pr-row [data-toggle]").all():
                if "selected" not in toggle.get_attribute("class") and toggle.is_enabled():
                    toggle.click()
                    page.wait_for_timeout(450)
            for hidden in [False,True]:
                page.evaluate("h=>document.querySelector('#demoBadge').style.display=h?'none':''",hidden)
                bar=page.locator(".topbar")
                page.evaluate("""()=>{const f=document.querySelector('#fmtBadge');f.textContent='192.0 kHz · 32 bit';
                    if(!f._test){f._test=new MutationObserver(()=>{if(f.textContent!=='192.0 kHz · 32 bit')f.textContent='192.0 kHz · 32 bit'});f._test.observe(f,{childList:true})}}""")
                assert bar.evaluate("b=>b.scrollWidth<=b.clientWidth && b.clientHeight<50")
                assert page.locator(".pr-row [data-toggle].selected").count()==2
                print(bar.evaluate("b=>[b.scrollWidth,b.clientWidth,b.clientHeight,document.querySelectorAll('.pr-row .selected').length]"))
                bar.screenshot(path=out/f"{lang}-{width}-bar{int(hidden)}.png")
            page.evaluate("document.querySelector('#demoBadge').style.display=''")
            if width==806:
                click(".pr-name")
                shot("longlist")
                close()
                click(".pr-save")
                assert page.locator(".pr .choices").first.locator("button[title='Клиппер выключен']").count()==3
                shot("longsave")
                close()
                scenario("lost")
                write()
                page.wait_for_selector(".pr.notice")
                shot("lost")
                close()
            if os.getenv("HEADER_ONLY"): continue
            scenario("dirty")
            shot("top")
            assert page.locator(".pr-save").text_content()==("Save" if lang=="en" else "Сохранить")
            if width==1058: continue
            click(".pr-name")
            shot("list")
            click('[data-slot="flat"]')
            shot("switch")
            close()
            scenario("fail")
            click(".pr-save")
            shot("save")
            click(".pr .primary")
            shot("replace")
            click(".pr .primary")
            token=page.evaluate("presetDemo.request")
            page.evaluate("presetDemo.finish('other','SAVED')")
            assert page.is_visible(".pr.writing")
            shot("writing")
            page.wait_for_selector(".pr.notice")
            shot("error")
            click(".pr .primary")
            assert token!=page.evaluate("presetDemo.request")
            page.wait_for_selector(".pr.notice")
            close()
            for id in ("wait","busyWait","busyRun","busyDone","pause"):
                scenario(id)
                top=page.locator("#strips").bounding_box()["y"]
                write()
                if id=="pause":
                    assert page.locator("#strips").bounding_box()["y"]==top
                shot(id)
                if id=="wait":
                    page.wait_for_selector(".pr.writing",state="hidden")
                elif id=="pause":
                    click("#prPause")
                else: close()
        if os.getenv("HEADER_ONLY"): continue
        for id in ("empty","full","none","pauseOnly","legacy","old","normal"):
            scenario(id)
            if id=="legacy":
                assert page.is_disabled(".pr-save")
                shot(id)
            elif id in ("normal","old"):
                for action in (0,1):
                    click(".pr-name")
                    page.locator(".pr .more").first.click()
                    if id=="old":
                        assert page.locator(".pr .wide").first.is_disabled()
                        shot(id)
                        close()
                        break
                    page.locator(".pr .wide").nth(action).click()
                    shot(("rename","delete")[action])
                    close()
            else:
                click(".pr-save")
                shot(id)
                if id=="full": assert page.is_disabled(".pr .primary")
                if id=="pauseOnly": assert page.locator(".pr .choices").last.locator("button").first.is_disabled()
                page.fill(".pr input","я"*15+"1я")
                assert page.input_value(".pr input")=="я"*15+"1"
                close()
    assert not errors,errors

if __name__=="__main__":
    with patch.object(serial,"Serial",side_effect=AssertionError("COM forbidden")), tempfile.TemporaryDirectory() as d,sync_playwright() as pw:
        out=Path(os.environ.get("LAYOUTS",ROOT.parent/"preset-shots"))
        out.mkdir(exist_ok=True,parents=True)
        browser=pw.chromium.launch(channel="msedge")
        page=browser.new_page(locale="ru-RU")
        page.set_default_timeout(4500)
        b=bridge.PultBridge(demo=True,v1_handshake=True,volume_on_subscribe=True,demo_new_cards=True,demo_peaks="all",demo_adaptive_eq=True,settings_path=Path(d)/"settings.json")
        b.start()
        try:
            run(page,b,out)
        finally:
            b.close()
            browser.close()
