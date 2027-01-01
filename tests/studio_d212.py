"""D-212 regression on the in-memory v1 bridge, no COM."""
import sys, tempfile
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
import serial
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import bridge

def run(page,b):
    errors=[]
    page.on("pageerror",lambda e: (errors.append(e),print(e)))
    writes=[]
    norm=[0]
    def state():
        snapshot=deepcopy(b.get_state())
        live=(snapshot.get("param_live") or {}).get("by_id",{})
        if "out.loud_full_db" in live:
            live["out.loud_full_db"].update(value=32.5,text="32.5")
        if "out.norm_on" in live:
            live["out.norm_on"]["value"]=norm[0]
        return snapshot

    page.expose_function("get_state",state)
    page.expose_function("set_param",lambda *args:writes.append(args))
    for fn in ("get_meters","get_model","get_device_presets","get_logs",
               "get_ui_settings","set_ui_settings","get_ui_languages","set_block",
               "demo_action","demo_scope_pair"):
        page.expose_function(fn,getattr(b,fn))
    page.goto((ROOT/"ui/index.html").as_uri())
    page.evaluate("window.pywebview={api:window};window.dispatchEvent(new Event('pywebviewready'));true")
    page.wait_for_selector(".pk",timeout=25000)
    page.wait_for_timeout(1200)



    full=page.locator('.prow[data-id="out.loud_full_db"]').first
    peak=page.locator('.prow[data-id="clipper.ceiling_db"]').first
    slider=full.locator('input[type=range]')
    for lang in ("ru","en"):
        page.select_option("#language",lang)
        norm[0]=0
        page.wait_for_function("""lang=>{
          const el=document.querySelector('.prow[data-id="clipper.ceiling_db"]');
          return el?.title.includes(lang==="ru"?"−2 дБ":"−2 dB");
        }""",arg=lang)
        assert "−2" in peak.get_attribute("data-peak-hint")
        assert slider.get_attribute("min")=="40"
        assert full.locator(".pnum").text_content().replace(",",".").startswith("32.5")
        norm[0]=1
        page.wait_for_function("""()=>!document.querySelector('.prow[data-id="clipper.ceiling_db"]').title.includes("−2")""")
        assert "−2" not in peak.get_attribute("data-peak-hint")
        assert not writes,writes
    slider.evaluate("""e=>{ e.value='15'; e.dispatchEvent(new Event('input',{bubbles:true})); }""")
    page.wait_for_timeout(500)
    assert len(writes)==1 and writes[0][:2]==("out.loud_full_db",40),writes
    assert not errors,errors
    print("D-212 RU/EN OK")

if __name__=="__main__":
    with patch.object(serial,"Serial",side_effect=AssertionError("COM forbidden")), tempfile.TemporaryDirectory() as d,sync_playwright() as pw:
        browser=pw.chromium.launch(channel="msedge")
        page=browser.new_page(locale="ru-RU")
        page.set_default_timeout(4500)
        b=bridge.PultBridge(demo=True,demo_admin=True,v1_handshake=True,volume_on_subscribe=True,demo_new_cards=True,demo_peaks="clip",demo_adaptive_eq=True,settings_path=Path(d)/"settings.json")
        b.start()
        try:
            run(page,b)
        finally:
            b.close()
            browser.close()
