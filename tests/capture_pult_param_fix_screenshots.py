"""Demo-mode GUI screenshots for PULT-PARAM-FIX acceptance."""

from __future__ import annotations

import pathlib
import sys
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tests"))

import webview  # noqa: E402
from bridge import PultBridge  # noqa: E402
from pult_test_support import temp_settings_path  # noqa: E402
from webview2_check import detect_webview2_runtime  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI = ROOT / "ui"
MEDIA = pathlib.Path(
    r"C:\Users\plaks\AppData\Local\Cursor\AgentStores\cursor_agent_stores"
    r"\bc-48ec48ed-9930-48de-9285-8e3a21aa36ea\files\media"
)


def wait_model(bridge: PultBridge) -> bool:
    for _ in range(200):
        if bridge.get_model(-1):
            return True
        time.sleep(0.05)
    return False


def run_session(out_dir: pathlib.Path) -> list[str]:
    ok, _ = detect_webview2_runtime()
    if not ok:
        return ["WebView2 runtime missing — screenshots skipped"]

    from _capture_dpi import capture as cap_bmp, find_pult_window

    out_dir.mkdir(parents=True, exist_ok=True)
    bridge = PultBridge(
        demo=True,
        demo_model_version=1,
        settings_path=temp_settings_path("paramfix_shot"),
    )
    notes: list[str] = []

    def runner() -> None:
        try:
            time.sleep(1.5)
            w = webview.windows[0]
            assert wait_model(bridge), "demo model timeout"
            for _ in range(150):
                if w.evaluate_js("!!window.__pultModel"):
                    break
                time.sleep(0.1)
            time.sleep(0.8)

            bridge.get_meters()
            w.evaluate_js(
                "if(window.__pultUi&&window.__pultUi.applyMeters)"
                "{window.__pultUi.applyMeters({out_peak_db:[-5,-7],out_rms_db:[-12,-14],"
                "widgets:{agc2:{gain_low_db:1.2,gain_high_db:-0.5,gain_s_low_db:0,gain_s_high_db:0},"
                "multiband:{active_bands:2,bands:["
                "{gr_db:-3,in_db:-10,out_db:-13,neutral:false},"
                "{gr_db:-2,in_db:-9,out_db:-11,neutral:false}]}," 
                "limiter:{gr_db:-4,clips_total:7}}});}"
            )
            time.sleep(0.3)
            cap_bmp(find_pult_window("SB16"), out_dir / "pult-param-fix-01-overview.bmp")

            w.evaluate_js(
                "(function(){"
                "var s=document.querySelector('[data-strip=eq]');"
                "if(s){var a=s.querySelector('.adv-toggle');if(a)a.click();}"
                "})()"
            )
            time.sleep(0.35)
            cap_bmp(find_pult_window("SB16"), out_dir / "pult-param-fix-02-tone-eq-expanded.bmp")

            w.evaluate_js(
                "(function(){"
                "var row=[].slice.call(document.querySelectorAll('.prow')).find("
                "function(r){return r.dataset.id==='tone.p1_freq';});"
                "if(row){row.scrollIntoView();row.classList.add('param-focus');"
                "var inp=row.querySelector('input');if(inp){inp.focus();inp.value='0.3333333';"
                "inp.dispatchEvent(new Event('input',{bubbles:true}));}}"
                "})()"
            )
            time.sleep(0.35)
            cap_bmp(find_pult_window("SB16"), out_dir / "pult-param-fix-03-log-freq.bmp")

            w.evaluate_js(
                "(function(){"
                "var row=[].slice.call(document.querySelectorAll('.prow')).find("
                "function(r){return r.dataset.id==='tone.ls_gain';});"
                "if(row){row.classList.add('param-bad');"
                "var e=row.querySelector('.perr')||document.createElement('span');"
                "e.className='perr';e.textContent='ожидание PARAM…';if(!e.parentNode)row.appendChild(e);}"
                "})()"
            )
            time.sleep(0.25)
            cap_bmp(find_pult_window("SB16"), out_dir / "pult-param-fix-04-pending.bmp")

            w.evaluate_js(
                "(function(){"
                "var row=[].slice.call(document.querySelectorAll('.prow')).find("
                "function(r){return r.dataset.id==='tone.ls_gain';});"
                "if(row){row.classList.add('param-bad');"
                "var e=row.querySelector('.perr')||document.createElement('span');"
                "e.className='perr';e.textContent='нет права';if(!e.parentNode)row.appendChild(e);}"
                "})()"
            )
            time.sleep(0.25)
            cap_bmp(find_pult_window("SB16"), out_dir / "pult-param-fix-05-refusal.bmp")

            w.evaluate_js(
                "(function(){var d=document.getElementById('logDrawer');"
                "if(d){d.classList.add('open');}})()"
            )
            time.sleep(0.3)
            cap_bmp(find_pult_window("SB16"), out_dir / "pult-param-fix-06-log-panel.bmp")
            notes.append(f"screenshots in {out_dir}")
        except Exception as exc:  # pragma: no cover
            notes.append(f"capture failed: {exc}")
        finally:
            try:
                webview.windows[0].destroy()
            except Exception:
                pass

    webview.create_window(
        "SB16 PULT demo",
        url=(UI / "index.html").as_uri(),
        js_api=bridge,
        width=1280,
        height=900,
    )
    bridge.start()
    webview.start(lambda: threading.Thread(target=runner, daemon=True).start(), gui="edgechromium")
    bridge.close()
    return notes


if __name__ == "__main__":
    for line in run_session(MEDIA):
        print(line)