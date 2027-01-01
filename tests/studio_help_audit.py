"""Bilingual studio help audit on the in-memory v1 bridge, no COM."""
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

    import re
    for lang in ("ru","en","ru"):
        page.select_option("#language",lang)
        page.wait_for_timeout(600)
        # Inspect actual dialogs and editors, including cached hover text
        # left by the preceding locale. Device and log strings are outside.
        def inspect(selector):
            values=page.locator(selector).first.evaluate("""root=>
              [...root.querySelectorAll('*')].filter(e=>e.getClientRects().length)
              .flatMap(e=>[...e.childNodes].filter(n=>n.nodeType===3)
                .map(n=>n.data.trim()).concat([e.title,e.placeholder,e.getAttribute('aria-label')]))
              .filter(Boolean)""")
            assert values, selector
            if lang=="en":
                assert not [v for v in values if re.search("[а-яА-ЯёЁ]",v)], selector

        for button in ("#studioAbout","#lineOpen"):
            page.click(button)
            inspect("dialog[open]")
            page.keyboard.press("Escape")
        for button in page.locator(".sg-open:visible").all():
            button.click()
            inspect(".sg-editor")
            page.locator(".sg-editor .sg-open").first.click()
        for title in page.locator(".mb-band:not([hidden]) .mb-level").evaluate_all("els=>els.map(e=>e.title)"):
            assert (" Hz" if lang=="en" else " Гц") in title and " ·  · " not in title, title

        data=page.evaluate("""() => {
          const seen={};
          for(const row of document.querySelectorAll('.prow[data-id]')){
            const id=row.dataset.id;
            const el=row.querySelector('input,select,.plab')||row;
            el.dispatchEvent(new MouseEvent('mouseover',{bubbles:true}));
            seen[id]=[el.title||row.title,document.querySelector('#studioHint').textContent];
          }
          const tools={};
          for(const selector of ['.pk .nc-mode button','.pk article section','.pk-clips',
            '.spectrum-tools button','.spec-mode','.spectrum-tools label','.spec-scene',
            '.mono-scope','.nc-hit','.nc-plus','.nc-choices button']){
            tools[selector]=Array.from(document.querySelectorAll(selector),el=>{
              el.dispatchEvent(new MouseEvent('mouseover',{bubbles:true}));
              return [el.title,document.querySelector('#studioHint').textContent];
            });
          }
          return {seen,tools,titles:Array.from(document.querySelectorAll('[title]'),e=>[e.className,e.title]).filter(x=>x[1])};
        }""")
        seen=data['seen']
        print(lang,len(seen),flush=True)
        assert len(seen)>=151
        for key,(title,help_text) in seen.items():
            assert title and help_text and not help_text.startswith(('Наведи','Hover','Move the pointer')), (key,title,help_text)
            if key.startswith(('prelimiter.','clipper.','limiter.','adaptive_eq.')):
                assert key in title and help_text in title,(key,title,help_text)
        for selector,items in data['tools'].items():
            assert items,selector
            for title,help_text in items:
                assert title and help_text and title==help_text,(selector,title,help_text)
        assert len(set(t for t,_ in data['tools']['.pk article section']))==4
        if lang=='en':
            for key,title in data['titles']:
                assert not re.search('[а-яА-ЯёЁ]',title),(key,title)
            for key,(_,hint) in seen.items():
                assert not re.search('[а-яА-ЯёЁ]',hint),(key,hint)
    assert not errors,errors

if __name__=="__main__":
    with patch.object(serial,"Serial",side_effect=AssertionError("COM forbidden")), tempfile.TemporaryDirectory() as d,sync_playwright() as pw:
        out=Path(os.environ.get("LAYOUTS",ROOT.parent/"spectrum-shots"))
        out.mkdir(exist_ok=True,parents=True)
        browser=pw.chromium.launch(channel="msedge")
        page=browser.new_page(locale="ru-RU")
        page.set_default_timeout(4500)
        b=bridge.PultBridge(demo=True,demo_admin=True,v1_handshake=True,volume_on_subscribe=True,demo_new_cards=True,demo_peaks="all",demo_adaptive_eq=True,settings_path=Path(d)/"settings.json")
        b.start()
        try:
            run(page,b,out)
        finally:
            b.close()
            browser.close()
