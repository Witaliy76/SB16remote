"""Automated WebView2 checks: real pointer/key events for volume/balance."""

from __future__ import annotations

import pathlib
import struct
import sys
import threading
import time
import unittest
from typing import List, Tuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

try:
    import webview
except ImportError:  # pragma: no cover
    webview = None  # type: ignore

import codec  # noqa: E402
from bridge import PultBridge  # noqa: E402
from pult_test_support import temp_settings_path  # noqa: E402
from webview2_check import detect_webview2_runtime  # noqa: E402


def collect_set_volume(writes: List[bytes]) -> List[Tuple[int, int, int]]:
    dec = codec.SlipDecoder()
    out = []
    for blob in writes:
        for byte in blob:
            f = dec.feed(byte)
            if f is not None and f.type == codec.MSG_DSP_SET_VOLUME and len(f.payload) >= 4:
                cdb, mute, bal = struct.unpack_from("<hBb", f.payload, 0)
                out.append((int(cdb), int(mute), int(bal)))
    return out


@unittest.skipUnless(webview is not None, "pywebview not installed")
class TestVolumeUiEvents(unittest.TestCase):
    """Drive real pointer/key events in the page via evaluate_js."""

    @classmethod
    def setUpClass(cls):
        ok, _ = detect_webview2_runtime()
        if not ok:
            raise unittest.SkipTest("WebView2 Runtime missing")

    def test_track_press_move_sends_nothing_and_keys_complete(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        ui = root / "ui"
        writes: List[bytes] = []
        bridge = PultBridge(
            demo=True,
            volume_on_subscribe=True,
            settings_path=temp_settings_path("vol_ui"),
        )
        results = {"error": None, "checks": {}}

        def spy_write(orig):
            def wrapped(data):
                writes.append(bytes(data))
                return orig(data)

            return wrapped

        def run_checks():
            try:
                for _ in range(80):
                    if not bridge.get_state()["volume_ui"]["locked"]:
                        break
                    time.sleep(0.05)
                else:
                    results["checks"]["unlock"] = False
                    return
                results["checks"]["unlock"] = True

                bridge.apply_volume(volume_cdb=-4000)
                time.sleep(0.25)
                w = webview.windows[0]
                ser = bridge._transport._ser
                if ser is not None and not getattr(ser, "_pult_spy", False):
                    ser.write = spy_write(ser.write)  # type: ignore
                    ser._pult_spy = True  # type: ignore
                writes.clear()

                # The page renders the fader with zero height first: wait for the layout.
                for _ in range(100):
                    if (w.evaluate_js(
                        "document.getElementById('volFader').getBoundingClientRect().height"
                    ) or 0) > 60:
                        break
                    time.sleep(0.05)
                results["checks"]["no_hit_without_layout"] = not w.evaluate_js(
                    """
                    window.__pult_slider_hit_thumb({min:'-6000', max:'0', value:'-4000',
                      getBoundingClientRect:function(){
                        return {left:0, right:0, top:0, bottom:0, width:0, height:0};
                      }}, 0, 4, true)
                    """
                )

                w.evaluate_js("document.getElementById('volFader').value='-4000';")
                time.sleep(0.05)

                track = w.evaluate_js(
                    """
                    (function(){
                      const el = document.getElementById('volFader');
                      const rect = el.getBoundingClientRect();
                      const x = rect.left + rect.width / 2;
                      const y0 = rect.top + 4;
                      const out = [];
                      for (const dy of [5, 50, 200]) {
                        const before = el.value;
                        el.dispatchEvent(new PointerEvent('pointerdown', {
                          bubbles:true, cancelable:true, clientX:x, clientY:y0,
                          pointerId:1, pointerType:'mouse'
                        }));
                        el.dispatchEvent(new PointerEvent('pointermove', {
                          bubbles:true, cancelable:true, clientX:x, clientY:y0+dy,
                          pointerId:1, pointerType:'mouse'
                        }));
                        el.dispatchEvent(new PointerEvent('pointerup', {
                          bubbles:true, cancelable:true, clientX:x, clientY:y0+dy,
                          pointerId:1, pointerType:'mouse'
                        }));
                        out.push({dy:dy, before:before, after:el.value,
                                  focused: document.activeElement === el});
                      }
                      return out;
                    })()
                    """
                )
                time.sleep(0.35)
                triples = collect_set_volume(writes)
                results["checks"]["track"] = track
                results["checks"]["track_no_tx"] = triples == []
                results["checks"]["track_values_unchanged"] = all(
                    str(r.get("after")) == str(r.get("before")) for r in (track or [])
                )
                # Track press must not focus the fader.
                results["checks"]["track_no_focus"] = all(
                    not r.get("focused") for r in (track or [])
                )

                # Thumb click → focus; then ArrowUp without a separate focus() call.
                writes.clear()
                before = bridge.get_state()["volume_ui"]["volume_cdb"]
                thumb = w.evaluate_js(
                    """
                    (function(){
                      const el = document.getElementById('volFader');
                      // Blur first so focus must come from thumb hit.
                      if (document.activeElement && document.activeElement.blur) {
                        document.activeElement.blur();
                      }
                      const rect = el.getBoundingClientRect();
                      const min = Number(el.min), max = Number(el.max), val = Number(el.value);
                      const t = max === min ? 0 : (val - min) / (max - min);
                      const x = rect.left + rect.width / 2;
                      const y = rect.top + (1 - t) * rect.height;
                      el.dispatchEvent(new PointerEvent('pointerdown', {
                        bubbles:true, cancelable:true, clientX:x, clientY:y,
                        pointerId:2, pointerType:'mouse'
                      }));
                      el.dispatchEvent(new PointerEvent('pointerup', {
                        bubbles:true, cancelable:true, clientX:x, clientY:y,
                        pointerId:2, pointerType:'mouse'
                      }));
                      const focusedAfterThumb = document.activeElement === el;
                      el.dispatchEvent(new KeyboardEvent('keydown', {
                        key:'ArrowUp', bubbles:true, cancelable:true
                      }));
                      return {
                        focusedAfterThumb: focusedAfterThumb,
                        value: el.value,
                        active: document.activeElement && document.activeElement.id
                      };
                    })()
                    """
                )
                # Wait for the serialized apply_volume from ArrowUp.
                expect_cdb = (before or 0) + 50
                key_ok = False
                for _ in range(40):
                    ui_state = bridge.get_state()["volume_ui"]
                    if ui_state["volume_cdb"] == expect_cdb and not ui_state.get("gesture"):
                        key_ok = True
                        break
                    time.sleep(0.05)
                results["checks"]["thumb"] = thumb
                results["checks"]["thumb_focus"] = bool(thumb and thumb.get("focusedAfterThumb"))
                results["checks"]["key_step"] = key_ok
                results["checks"]["key_no_gesture"] = (
                    not bridge.get_state()["volume_ui"].get("gesture")
                )
                ui_state = bridge.get_state()["volume_ui"]

                # Module-side change must move the thumb while the fader stays focused.
                w.evaluate_js(
                    "document.getElementById('volFader').focus({preventScroll:true});"
                )
                cdb_before_mod = bridge.get_state()["volume_ui"]["volume_cdb"]
                bridge.demo_action("volume_key", 1.0)
                followed = False
                for _ in range(50):
                    st = bridge.get_state()
                    expect = str(st["volume_ui"]["fader_cdb"])
                    dom = w.evaluate_js(
                        """
                        (function(){
                          const el = document.getElementById('volFader');
                          return {
                            value: el.value,
                            focused: document.activeElement === el
                          };
                        })()
                        """
                    )
                    if (
                        st["volume_ui"]["volume_cdb"] == cdb_before_mod + 100
                        and dom
                        and str(dom.get("value")) == expect
                        and dom.get("focused")
                    ):
                        followed = True
                        break
                    time.sleep(0.05)
                results["checks"]["follow_while_focused"] = followed
                results["checks"]["follow_after_key"] = (
                    bridge.get_state()["volume_ui"]["volume_cdb"] == cdb_before_mod + 100
                )

                writes.clear()
                m0 = bridge.get_state()["volume_ui"]["mute"]
                w.evaluate_js("document.getElementById('volMute').click()")
                time.sleep(0.15)
                w.evaluate_js("document.getElementById('volMute').click()")
                time.sleep(0.4)
                mutes = [m for _c, m, _b in collect_set_volume(writes)]
                final_mute = bridge.get_state()["volume_ui"]["mute"]
                results["checks"]["mute_frames"] = mutes
                results["checks"]["mute_back"] = final_mute == m0
                if len(mutes) >= 2:
                    results["checks"]["mute_toggle_pair"] = mutes[-2] != mutes[-1]
                else:
                    results["checks"]["mute_toggle_pair"] = final_mute == m0

                results["ok"] = all(
                    results["checks"].get(k)
                    for k in (
                        "unlock",
                        "no_hit_without_layout",
                        "track_no_tx",
                        "track_values_unchanged",
                        "track_no_focus",
                        "thumb_focus",
                        "key_step",
                        "key_no_gesture",
                        "follow_while_focused",
                        "follow_after_key",
                        "mute_back",
                        "mute_toggle_pair",
                    )
                )
            except Exception as e:  # pragma: no cover
                results["error"] = repr(e)
            finally:
                try:
                    webview.windows[0].destroy()
                except Exception:
                    pass

        def on_start():
            threading.Thread(target=run_checks, daemon=True).start()

        webview.create_window(
            "SB16 3d verify",
            url=(ui / "index.html").as_uri(),
            js_api=bridge,
            width=960,
            height=720,
        )
        bridge.start()
        webview.start(on_start, gui="edgechromium")
        bridge.close()
        self.assertIsNone(results.get("error"), results)
        self.assertTrue(results.get("ok"), results)


if __name__ == "__main__":
    unittest.main()
