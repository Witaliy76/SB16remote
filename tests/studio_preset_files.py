"""Run file actions in Edge with a real bridge and fake module. No COM or OS dialogs."""
from pathlib import Path
import os
import re
import sys
import tempfile
from unittest.mock import patch

from playwright.sync_api import sync_playwright
import serial

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge
import preset_file


def run(page, b, out, tmp):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    for fn in ("get_state", "get_meters", "get_model", "get_device_presets", "get_logs",
               "get_ui_settings", "set_ui_settings", "get_ui_languages", "set_block",
               "set_param", "demo_action", "demo_scope_pair", "refresh_device_presets",
               "pick_preset_file", "list_bundled_presets", "upload_presets",
               "save_preset_file", "apply_device_preset"):
        page.expose_function(fn, getattr(b, fn))
    page.goto((ROOT / "ui/index.html").as_uri())
    page.evaluate("window.pywebview={api:window};window.dispatchEvent(new Event('pywebviewready'));true")
    page.wait_for_selector(".pk", timeout=25000)
    page.wait_for_function("() => !document.querySelector('.pr-name')?.disabled")
    page.wait_for_timeout(900)
    click = page.click
    def shot(label):
        page.wait_for_timeout(130)
        text = page.inner_text("body")
        assert not re.search(r"[a-z]:[\\/]|file:|/users/|plaks|@[\w.-]+\.|(?:\d+\.){3}\d+", text, re.I)
        assert page.eval_on_selector(".pr", "e=>e.scrollWidth<=e.clientWidth")
        page.screenshot(path=out / f"{lang}-{width}-{label}.png")
    for lang in ("ru", "en"):
        page.select_option("#language", lang)
        page.wait_for_timeout(450)
        for width, height in ((1424,860),(1058,641),(806,493)):
            page.set_viewport_size(dict(width=width, height=height))
            click(".pr-name")
            page.wait_for_selector(".pf-load")
            assert page.locator(".pf-load").is_enabled(), page.inner_text(".pr")
            assert page.inner_text(".pf-export") == ("Сохранить на компьютер…" if lang=="ru" else "Save to computer…")
            shot("menu")
            b._pick_open = lambda: preset_file.ROOT / "default.json"
            click(".pf-load")
            page.wait_for_selector(".pf-slot")
            shot("load")
            page.keyboard.press("Escape")
        click(".pr-name")
        click(".pf-set")
        page.wait_for_selector(".pf-grid")
        assert "Малая колонка" in page.inner_text(".pf-grid")
        page.evaluate("""() => {
            document.querySelector('.pf .primary').click();
            const p=document.querySelector('.pf .pulse');
            if(!p)throw Error(document.querySelector('.pr').innerText);
            if(document.querySelector('.pr .cross'))throw Error("close allowed");
            if(document.querySelector('.pr').dispatchEvent(new Event('cancel',{cancelable:true})))throw Error("Esc allowed");
        }""")
        page.wait_for_selector(".pr.notice",timeout=20000)
        assert "Saved" in page.inner_text(".pr") or "Сохранено" in page.inner_text(".pr"),page.inner_text(".pr")
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        click(".pr-name")
        click("[data-slot=user3]")
        page.wait_for_selector(".pf-alert")
        assert "Drunken scream" in page.inner_text(".pf")
        page.keyboard.press("Escape")
        saved = []
        b._pick_save = lambda name: saved.append(name) or tmp / name
        click(".pr-name")
        page.locator(".item:has([data-slot=user1]) .more").click()
        click(".pf-export")
        page.wait_for_selector(".pr.notice")
        assert saved == ["Радио.json"], saved
        assert preset_file.read(tmp / saved[0])["name"] == "Радио"
        page.keyboard.press("Escape")
        click(".pr-name")
        click("[data-slot=user1]")
        page.wait_for_function("() => document.querySelector('.pr-name').textContent==='Радио'")
        click(".pr-name")
        click(".pf-export")
        page.wait_for_selector(".pr.notice")
        assert saved == ["Радио.json", "Радио.json"], saved
        page.keyboard.press("Escape")
        click(".pr-name")
        click(".pf-load")
        click(".pf-slot")
        click(".pf .primary")
        page.wait_for_selector(".pr.notice")
        assert "Радио · " in page.text_content(".pr-name"),page.inner_text(".pr")
        page.keyboard.press("Escape")
        print(lang, "PASS")
    assert not errors,errors


if __name__ == "__main__":
    with patch.object(serial,"Serial",side_effect=AssertionError("COM forbidden")), tempfile.TemporaryDirectory() as d,sync_playwright() as pw:
        out=Path(os.environ.get("LAYOUTS",d))
        out.mkdir(exist_ok=True,parents=True)
        browser=pw.chromium.launch(channel="msedge")
        page=browser.new_page(locale="ru-RU")
        page.set_default_timeout(6500)
        b=bridge.PultBridge(demo=True,v1_handshake=True,demo_admin=True,volume_on_subscribe=True,demo_new_cards=True,demo_peaks="all",demo_adaptive_eq=True,settings_path=Path(d)/"settings.json")
        b.start()
        try:
            run(page,b,out,Path(d))
        finally:
            b.close()
            browser.close()
