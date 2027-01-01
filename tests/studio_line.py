"""Headless demo and read-only synthetic bridge states. Never opens serial."""
import sys
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from bridge import PultBridge


def check_states(page):
    """Feed the panel directly, with no transport or polling."""
    for lang in ("ru", "en"):
        for w, h in ((806, 493), (1058, 641), (1424, 860)):
            page.set_viewport_size(dict(width=w, height=h))
            page.evaluate("lang=>document.documentElement.lang=lang", lang)
            page.evaluate("real({})")
            page.click("#lineOpen")
            panel = page.locator("#linePanel")
            for extra, expected in [
                ({}, ("не искали", "not checked")),
                ({"status":"fault", "last_bad":"19:02:55"}, ("19:02:55",)*2),
                ({"status":"click", "found":5, "repair":True, "working":True, "delay":52}, ("52 мс","52 ms")),
                ({"status":"missing"}, ("Нет тактов","No source clock")),
                ({"status":"unknown", "repair":None}, ("Нет данных","No data")),
                ({"repair":True, "rate":96000}, ("не работает","Inactive")),
                ({"pending":2}, ("Проверяю","Checking")),
                ({"wires":{"BCLK":"OK","LRCK":"NO","DIN":"UNSURE"}}, ("UNSURE",)*2),
                ({"error":"busy"}, ("занят","busy")),
                ({"error":"timeout"}, ("не ответил","No answer")),
                ({"error":"denied"}, ("другой пульт","Another remote")),
                ({"control":False}, ("Выкл","Off")),
            ]:
                page.evaluate("d=>real(d)", extra)
                assert expected[lang=="en"] in panel.inner_text(), (lang, extra, panel.inner_text())
                assert panel.locator("button#lineRepair,button#lineCheck").count()==(0 if extra.get("control") is False else 2)
                assert panel.evaluate("""e=>{
                  const cells = [...e.querySelectorAll('.lineCounts .lineRow,.wire')];
                  return e.scrollWidth<=e.clientWidth && e.scrollHeight<=e.clientHeight &&
                    cells.every((c,i)=>c.scrollWidth<=c.clientWidth &&
                      (!i || cells[i-1].parentNode!==c.parentNode ||
                       cells[i-1].getBoundingClientRect().right<=c.getBoundingClientRect().left));
                }"""), (w,lang,extra)
            page.keyboard.press("Escape")
    print("12 states x 6 viewports/languages passed")


def run(page,b,out):
    errors=[]
    page.on("pageerror",lambda e: errors.append(str(e)))
    for fn in ("get_state","get_meters","get_model","get_device_presets","get_logs",
               "get_ui_settings","set_ui_settings","get_ui_languages","set_block",
               "set_param","demo_action"):
        if hasattr(b,fn):
            page.expose_function(fn,getattr(b,fn))
    page.goto((ROOT/"ui/index.html").as_uri())
    page.evaluate("window.pywebview={api:window};window.dispatchEvent(new Event('pywebviewready'));true")
    page.wait_for_selector(".studio",timeout=18000)
    page.wait_for_timeout(1200)
    page.click("#demoFormat")
    page.wait_for_function("()=>document.querySelector('#fmtBadge').textContent.includes('kHz')")
    for lang in ("ru","en"):
        page.select_option("#language",lang)
        page.wait_for_timeout(400)
        for w,h in [(806,493),(1058,641),(1424,860)]:
            page.set_viewport_size(dict(width=w,height=h))
            page.wait_for_timeout(250)
            header=page.locator(".topbar")
            print(lang,w,header.evaluate("e=>[e.clientWidth,e.scrollWidth]"))
            assert header.evaluate("e=>e.scrollWidth<=e.clientWidth")
            page.click("#lineOpen")
            page.click("#lineCheck")
            assert page.locator(".wire.OK").count()==3
            page.screenshot(path=str(out/f"{lang}-{w}.png"))
            assert page.locator("#linePanel").evaluate("e=>e.scrollWidth<=e.clientWidth")
            page.keyboard.press("Escape")
    page.check("#demoSilence")
    page.click("#lineOpen")
    page.wait_for_selector(".wire.UNSURE")
    page.click("#lineMore")
    page.check("#lineSimMissing")
    page.wait_for_selector('#lineOpen[data-line="missing"]')
    page.click("#lineMore")
    page.click("#lineCheck")
    assert page.locator(".wire.NO").count()==2
    page.screenshot(path=str(out/"missing-en.png"))
    page.keyboard.press("Escape")
    assert not errors,errors
    page.goto((ROOT/"ui/index.html").as_uri())
    page.evaluate("""() => {
      const feed=(demo,status,boot=0)=>linePanel.update({demo,link_status:"online",i2s_boot:boot,i2s:{status}});
      window.feed=feed;
      feed(true,"ok");
    }""")
    page.click("#lineOpen")
    page.click("#lineRepair")
    assert page.get_attribute("#lineRepair","aria-checked")=="true"
    page.evaluate("feed(true,'ok',1)")
    assert page.get_attribute("#lineRepair","aria-checked")=="false"
    for status in ("ok","fault","click","missing","unknown"):
        page.evaluate("s=>feed(false,s)",status)
        assert page.get_attribute("#lineOpen","data-line")==status
        assert page.locator("#lineRepair,#lineCheck").count()==0
    for repair,found,shown,idle in ((False,0,"—",1),(False,3,"3",1),(True,0,"0",0)):
        page.evaluate("""([repair,found])=>linePanel.update({demo:false,
          i2s:{status:"ok",repair,found,fixed:found,late:0}})""",[repair,found])
        assert page.locator("#linePanel section > .lineRow b").first.text_content()==shown
        assert page.locator("#lineIdle").count()==idle
    page.evaluate("""()=>{
      window.calls=[];
      window.pywebview={api:{set_click_repair:async on=>{calls.push(on);return true;},
                             check_i2s_wires:async()=>{calls.push("check");return false;}}};
      window.real=extra=>linePanel.update({demo:false,i2s:Object.assign({control:true,status:"ok",
        repair:false,working:false,delay:0,pending:null,error:"",wires:null,rate:44100,found:0,fixed:0,late:0},extra)});
      real({});
    }""")
    page.click("#lineRepair")
    assert page.is_disabled("#lineCheck")
    assert page.evaluate("calls")==[True]
    page.evaluate("real({repair:true,working:true,delay:52,wires:{BCLK:'OK',LRCK:'OK',DIN:'UNSURE'}})")
    assert page.get_attribute("#lineRepair","aria-checked")=="true"
    assert page.locator(".wire").all_text_contents()==["BCLK  OK","LRCK  OK","DIN  UNSURE"]
    assert "52" in page.locator("#linePanel section").text_content()
    page.screenshot(path=str(out/"real.png"))
    page.click("#lineCheck")
    page.evaluate("real({pending:2})")
    assert page.is_disabled("#lineRepair") and page.locator("#lineError").count()==1
    page.evaluate("linePanel.update({demo:false,i2s:{status:'unknown'}})")
    assert page.locator("#lineRepair,#lineCheck").count()==0
    page.keyboard.press("Escape")
    check_states(page)
    assert not errors,errors


if __name__=="__main__":
    with patch("serial.Serial.open",side_effect=AssertionError("COM forbidden")), TemporaryDirectory() as tmp, sync_playwright() as pw:
        out=Path(os.environ.get("LAYOUTS",tmp))
        out.mkdir(exist_ok=True,parents=True)
        browser=pw.chromium.launch(executable_path=os.getenv("CHROMIUM"))
        b=PultBridge(demo=True,v1_handshake=True,demo_admin=True,settings_path=Path(tmp)/"settings.json")
        b.start()
        try:
            run(browser.new_page(locale="ru-RU"),b,out)
        finally:
            b.close()
            browser.close()
