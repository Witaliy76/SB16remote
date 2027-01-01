"""D-204: Edge + in-memory bridge and simulated picture replies. Never opens serial."""
import io
import os
import struct
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import serial
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge
import codec
from transport import PultTransport, TransportCallbacks


def simulate(page, model, live, transport):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    mode = {"offline": False}
    def state():
        st = model.get_state()
        st.update(demo=False, scope_pair_available=transport.scope_available(),
                  spectrum_available=transport.spectrum_available())
        if mode["offline"]:
            st["link_status"] = "offline"
        return st

    page.expose_function("get_state", state)
    for name in ("get_meters", "get_model", "get_device_presets", "get_logs",
                 "get_ui_settings", "set_ui_settings", "get_ui_languages"):
        page.expose_function(name, getattr(model, name))
    for name in ("scope_pair", "spectrum_frame"):
        page.expose_function(name, getattr(live, name))
    page.goto((ROOT/"ui/index.html").as_uri())
    page.evaluate("window.pywebview={api:window};window.dispatchEvent(new Event('pywebviewready'));true")
    page.wait_for_selector(".spectrum-tools button", timeout=25000)
    def count():
        return len(times[2])
    def stopped():
        page.wait_for_timeout(350)
        before=count()
        page.wait_for_timeout(450)
        assert before==count(), (before,count())
    for lang in ("ru","en"):
        page.select_option("#language",lang)
        page.wait_for_timeout(900)
        before=[len(times[k]) for k in (1,2)]
        page.wait_for_timeout(1500)
        after=[len(times[k]) for k in (1,2)]
        print(lang, "pair/spectrum in 1.5 s", [a-b for a,b in zip(after,before)])
        assert all(a>b for a,b in zip(after,before))
        assert page.evaluate("!!document.querySelector('.mono-scope')._stamp")
        assert page.evaluate("""() => {
          const c=document.querySelector('.spec-layer');
          return c.getContext('2d').getImageData(0,0,c.width,c.height).data.some(v=>v);
        }""")
        page.screenshot(path=str(out/f"{lang}-both.png"))
        page.click(".spectrum-tools button")
        stopped()
        page.click(".spectrum-tools button")
        page.click(".strip:has(.mono-scope) .sg-open")
        stopped()
        page.click(".sg-editor .sg-open")
        live._window_minimized=True
        stopped()
        live._window_minimized=False
        mode["offline"]=True
        # The simulated state reaches the UI asynchronously via get_state.
        page.wait_for_function("document.querySelector('.spec-note').textContent.length>0")
        stopped()
        mode["offline"]=False
        before=count()
        page.wait_for_timeout(900)
        assert count()>before
    transport._dsp_caps=SimpleNamespace(has=lambda bit: bit==1<<25)
    stopped()
    assert not page.is_visible(".spectrum-tools button")
    assert not errors,errors


def worker(t, stop):
    decoder=codec.SlipDecoder()
    while not stop.wait(.003):
        now=time.monotonic()
        t._tick_scope(now)
        t._tick_spectrum(now)
        packets=[f for b in t._ser.getvalue() if (f:=decoder.feed(b))]
        t._ser.seek(0)
        t._ser.truncate()
        for f in reversed(packets):
            kind=f.payload[0]
            times[kind].append(now)
            if kind==1:
                data=struct.pack("<HBBBBIHHHH128h",1,1,3,1,1,2756,128,0,128,256,*([5000,-5000]*64))
            else:
                data=struct.pack("<HBBBBIHHHH64h",1,2,2,2,1,44100,64,0,64,128,*[-500-i*80 for i in range(64)])
            t._handle_frame(codec.Frame(0xc7,0,f.seq,data))


if __name__=="__main__":
    times={1:[],2:[]}
    out=Path(os.environ.get("LAYOUTS",ROOT.parent/"spectrum-live-shots"))
    out.mkdir(exist_ok=True)
    with patch.object(serial,"Serial",side_effect=AssertionError("COM forbidden")), tempfile.TemporaryDirectory() as d,sync_playwright() as pw:
        t=PultTransport(TransportCallbacks(*([lambda *args:None]*8)))
        t._connected=t._link_ready=t._device_state_done=t._model_ready=True
        t._ser=io.BytesIO()
        t._dsp_caps=SimpleNamespace(has=lambda bit:bit in (1<<25,1<<30))
        live=bridge.PultBridge(demo=False,settings_path=Path(d)/"live.json")
        live._transport=t
        model=bridge.PultBridge(demo=True,demo_admin=True,v1_handshake=True,volume_on_subscribe=True,demo_new_cards=True,demo_peaks="all",demo_adaptive_eq=True,settings_path=Path(d)/"model.json")
        model.start()
        stop=threading.Event()
        th=threading.Thread(target=worker,args=(t,stop),daemon=True)
        th.start()
        browser=pw.chromium.launch(channel="msedge")
        try:
            simulate(browser.new_page(viewport=dict(width=1424,height=860)),model,live,t)
            assert all(y-x>=.05 for x,y in zip(times[2],times[2][1:]))
            print("PASS")
        finally:
            stop.set()
            th.join()
            model.close()
            browser.close()
