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
    b = bridge.PultBridge(demo=True, v1_handshake=True, volume_on_subscribe=True, demo_mono=mono, demo_adaptive_eq=adaptive,
                          settings_path=directory / f"settings-{mono}-{adaptive}.json")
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
        page.wait_for_function("document.querySelector('#studioAbout').textContent.trim()==='О программе'")
        for demo in (True,False):
            if not demo:
                page.add_style_tag(content="#demoBadge{display:none!important}")
            for code in ("ru","en"):
                page.select_option("#language",code)
                for w in (806,938,939,940,948,1058,1150):
                    page.set_viewport_size(dict(width=w,height=573))
                    page.wait_for_timeout(150)
                    states=page.evaluate("""()=>{
                      const cpu=document.querySelector('#dspLoadBadge'),fw=document.querySelector('#fwLabel'),
                        note=document.querySelector('#modelNote'),bar=document.querySelector('.topbar');
                      const fmt=document.querySelector('#fmtBadge'), out=[];
                      const conn=document.querySelector('#connLabel');
                      const saved=[cpu.textContent,fw.textContent,fmt.textContent,conn.textContent];
                      for(const label of [saved[3],document.documentElement.lang==="ru"?"Нет связи":"Offline"])
                      for(const format of ["—","48.0 kHz · 32 bit"])
                      for(const version of ["","fw 0.3.0"])
                        for(const value of ["DSP —","DSP 9.1%","DSP 100.0%"]){
                          conn.textContent=label;fmt.textContent=format;cpu.textContent=value;fw.textContent=version;
                          const r=note.getBoundingClientRect();
                          out.push([r.x,r.y,bar.offsetHeight,cpu.offsetWidth,fw.parentElement.offsetWidth,
                            note.scrollWidth>note.clientWidth || r.bottom>bar.getBoundingClientRect().bottom+1]);
                        }
                      [cpu.textContent,fw.textContent,fmt.textContent,conn.textContent]=saved;
                      return out;
                    }""")
                    positions=set(tuple(s[:3]) for s in states)
                    print(demo,code,w,positions)
                    assert len(positions)==1 and not any(s[-1] for s in states),states
        assert not errors,errors
    finally:
        b.close()

if __name__=="__main__":
    with patch.object(serial,"Serial",side_effect=AssertionError("COM forbidden")), tempfile.TemporaryDirectory() as d, sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.getenv("CHROMIUM"))
        page=browser.new_page(locale="ru-RU", viewport={"width":1280,"height":800})
        page.set_default_timeout(6000)
        run(page,Path(d),True,False)
        page.close()
        browser.close()
