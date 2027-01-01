"""Visual inputs scenarios on the in-memory v1 bridge, no COM."""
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
               "set_param","demo_action","demo_scope_pair","select_input"):
        page.expose_function(fn,getattr(b,fn))
    page.goto((ROOT/"ui/index.html").as_uri())
    page.evaluate("window.pywebview={api:window};window.dispatchEvent(new Event('pywebviewready'));true")
    page.wait_for_selector(".pk",timeout=25000)
    page.wait_for_timeout(1200)


    for lang in ("ru","en"):
        page.select_option("#language",lang)
        page.wait_for_timeout(650)
        for w,h in ((806,493),(1058,641),(1424,860)):
            page.set_viewport_size(dict(width=w,height=h))
            page.click("#fmtBadge[role=button]")
            page.click(".ip-row:not(:disabled):not([aria-pressed=true])")
            assert page.locator(".ip-row").nth(2).is_disabled()
            page.screenshot(path=str(out/f"{lang}-{w}.png"))
            print(lang,w,page.locator("#fmtBadge").evaluate("e=>[e.textContent,e.clientWidth,e.scrollWidth]"))
            page.click(".ip-go")
            page.wait_for_selector("#inputBox .ip-row",state="detached")
            page.wait_for_selector("#inputBox .ip-row")
            assert b.get_state()["inputs"]["state"]["active"]==(2 if (lang=="ru") == (w!=1058) else 1)
            page.keyboard.press("Escape")
    import input_panel as ip
    demo = b._demo_inputs
    for frame, expected in (("0302010001010001000000000000000001","Waiting for clock"),
                            ("030201000101000200020444ac00001001","Returned to Radio")):
        with demo.lock:
            demo.view["state"] = ip.parse(bytes.fromhex(frame))
        page.click("#fmtBadge")
        page.wait_for_function("s=>document.querySelector('#inputBox').innerText.includes(s)",arg=expected)
        page.click("#inputBox summary")
        assert "GPIO4" in page.inner_text("#inputBox")
        page.keyboard.press("Escape")
    with demo.lock:
        demo.view.update(state=ip.parse(ip._STATE_A + bytes([5,0,1])),
                         board=ip.parse(ip._BOARD + bytes([1,16])))
        demo.view["items"][0].update(why=9,flags=0)
    for lang, label in (("ru","Радио недоступно"),("en","Radio unavailable")):
        page.select_option("#language",lang)
        page.click("#fmtBadge")
        page.wait_for_function("s=>document.querySelector('#inputBox').innerText.includes(s)",arg=label)
        assert page.locator(".ip-row").first.is_disabled()
        page.click("#inputBox summary")
        assert "256×Fs" in page.inner_text("#inputBox")
        page.keyboard.press("Escape")
    with b._lock:
        b._demo_inputs = None
    page.wait_for_selector("#fmtBadge[role=button]",state="detached")
    assert not b.select_input(2)
    assert not errors,errors

if __name__=="__main__":
    with patch.object(serial,"Serial",side_effect=AssertionError("COM forbidden")), tempfile.TemporaryDirectory() as d,sync_playwright() as pw:
        out=Path(os.environ.get("LAYOUTS",ROOT.parent/"inputs-shots"))
        out.mkdir(exist_ok=True,parents=True)
        browser=pw.chromium.launch(channel="msedge")
        page=browser.new_page(locale="ru-RU")
        page.set_default_timeout(4500)
        b=bridge.PultBridge(demo=True,demo_inputs=True,demo_admin=True,v1_handshake=True,volume_on_subscribe=True,demo_new_cards=True,demo_peaks="all",demo_adaptive_eq=True,settings_path=Path(d)/"settings.json")
        b.start()
        try:
            run(page,b,out)
        finally:
            b.close()
            browser.close()
