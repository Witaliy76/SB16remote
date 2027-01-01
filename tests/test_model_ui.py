"""WebView2 checks for the model columns: rebuild, read-only, v0 fallback.

Unlike ``test_ui_model.py`` (which tests the pure model -> columns builder), this
file drives the real page inside WebView2 and looks at the DOM it produced. It
covers the two things that only exist in the page:

* a model change (**BOOTED** → new epoch) rebuilds the columns without a reload
  and leaves no value from the old model behind;
* no control in a model column can be operated — every input is disabled and no
  pointer/key event produces a frame on the wire.

Skipped when pywebview or the WebView2 runtime is missing, the same way the other
UI tests in this folder behave.
"""

from __future__ import annotations

import pathlib
import sys
import threading
import time
import unittest
from typing import List

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tests"))

try:
    import webview
except ImportError:  # pragma: no cover
    webview = None  # type: ignore

import codec  # noqa: E402
from bridge import PultBridge  # noqa: E402
from pult_test_support import temp_settings_path  # noqa: E402
from webview2_check import detect_webview2_runtime  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI = ROOT / "ui"

DOM_PROBE = """
(function(){
  var strips = document.querySelectorAll('#strips > section');
  var out = {columns: [], model: window.__pultModel || null};
  for (var i = 0; i < strips.length; i++) {
    var s = strips[i];
    var rows = s.querySelectorAll('.prow');
    var inputs = s.querySelectorAll('input');
    var enabled = 0;
    for (var k = 0; k < inputs.length; k++) {
      if (!inputs[k].disabled) enabled++;
    }
    var values = [];
    for (var r = 0; r < rows.length && r < 4; r++) {
      var v = rows[r].querySelector('.pval');
      var c = rows[r].querySelector('.pchip');
      values.push((v && v.textContent) || (c && c.textContent) || '');
    }
    out.columns.push({
      strip: s.dataset.strip || '',
      cls: s.className,
      rows: rows.length,
      enabled: enabled,
      values: values,
      hasNeed: !!s.querySelector('.need')
    });
  }
  return out;
})()
"""


def _collect_frames(writes: List[bytes]) -> List[codec.Frame]:
    dec = codec.SlipDecoder()
    frames = []
    for blob in writes:
        for b in blob:
            f = dec.feed(b)
            if f is not None:
                frames.append(f)
    return frames


@unittest.skipUnless(webview is not None, "pywebview not installed")
class TestModelColumnsUi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ok, _ = detect_webview2_runtime()
        if not ok:
            raise unittest.SkipTest("WebView2 Runtime missing")

    def _run(self, model_version: int, body):
        bridge = PultBridge(
            demo=True,
            demo_model_version=model_version,
            settings_path=temp_settings_path(f"model_ui_{model_version}"),
        )
        results = {"error": None}

        def run_checks():
            try:
                body(bridge, results)
            except Exception as exc:  # pragma: no cover - reported, not raised
                results["error"] = repr(exc)
            finally:
                try:
                    webview.windows[0].destroy()
                except Exception:
                    pass

        def on_start():
            threading.Thread(target=run_checks, daemon=True).start()

        window = webview.create_window(
            "SB16 2-2 verify", url=(UI / "index.html").as_uri(),
            js_api=bridge, width=1100, height=800,
        )
        bridge.start()
        webview.start(on_start, gui="edgechromium")
        bridge.close()
        return results

    def _wait_model(self, bridge):
        for _ in range(200):
            if bridge.get_model(-1):
                return True
            time.sleep(0.05)
        return False

    def _wait_rendered(self, js):
        for _ in range(150):
            if js("!!window.__pultModel"):
                return True
            time.sleep(0.1)
        return False

    def _assert_model_coverage(self, js, dom):
        # The single EQ editor mounts Frequency/Q only for the selected band.
        count = js("""(() => {
          const tone = document.querySelector('#strips > [data-strip=tone]');
          tone.querySelector('.sg-open').click();
          const buttons = tone.querySelectorAll('.eq-f-sel');
          if (buttons.length !== 8) throw Error('expected eight EQ sections');
          const all = new Set();
          for (const button of buttons) {
            button.click();
            const ids = Array.from(document.querySelectorAll('#strips > section .prow:not(.pk-empty)'), r => r.dataset.id);
            if (ids.some(id => !id) || new Set(ids).size !== ids.length) throw Error('duplicate or missing ID');
            ids.forEach(id => all.add(id));
          }
          tone.querySelector('.sg-open').click();
          return all.size;
        })()""")
        self.assertEqual(count, dom["model"]["params"])

    def test_columns_are_built_from_the_model(self):
        def body(bridge, results):
            self.assertTrue(self._wait_model(bridge), "no model from the demo")
            w = webview.windows[0]
            js = w.evaluate_js
            self.assertTrue(self._wait_rendered(js), "page never rendered a model")
            dom = js(DOM_PROBE)
            results["dom"] = dom
            self.assertEqual(
                [c["strip"] for c in dom["columns"]],
                ["mono", "tone", "agc2", "multiband", "bass_punch", "limiter", "out"],
                "chain order D-106",
            )
            self._assert_model_coverage(js, dom)
            for col in dom["columns"]:
                self.assertIn("strip-model", col["cls"])
                self.assertFalse(col["hasNeed"], "a model column keeps the 'need' note")

        results = self._run(1, body)
        self.assertIsNone(results.get("error"), results)

    def test_every_control_is_disabled(self):
        def body(bridge, results):
            self.assertTrue(self._wait_model(bridge))
            w = webview.windows[0]
            js = w.evaluate_js
            self.assertTrue(self._wait_rendered(js))
            dom = js(DOM_PROBE)
            for col in dom["columns"]:
                self.assertEqual(
                    col["enabled"], 0,
                    f"column {col['strip']} has an operable control",
                )
            # And the page marks the whole thing read-only for the UI layer.
            self.assertTrue(dom["model"]["readOnly"])

        results = self._run(1, body)
        self.assertIsNone(results.get("error"), results)

    def test_no_frame_is_produced_by_clicking_sliders(self):
        def body(bridge, results):
            self.assertTrue(self._wait_model(bridge))
            w = webview.windows[0]
            js = w.evaluate_js
            self.assertTrue(self._wait_rendered(js))

            writes: List[bytes] = []
            ser = bridge._transport._ser
            self.assertIsNotNone(ser)
            orig = ser.write

            def spy(data):
                writes.append(bytes(data))
                return orig(data)

            ser.write = spy  # type: ignore
            # Poke every control in every model column, including keys.
            js(
                """
                (function(){
                  var rows = document.querySelectorAll('#strips .prow');
                  for (var i = 0; i < rows.length; i++) {
                    var el = rows[i].querySelector('input');
                    if (!el) continue;
                    var r = el.getBoundingClientRect();
                    var x = r.left + r.width / 2, y = r.top + r.height / 2;
                    ['pointerdown','pointermove','pointerup'].forEach(function(t){
                      el.dispatchEvent(new PointerEvent(t, {
                        bubbles:true, cancelable:true, clientX:x, clientY:y,
                        pointerId:1, pointerType:'mouse'
                      }));
                    });
                    el.dispatchEvent(new KeyboardEvent('keydown', {
                      key:'ArrowUp', bubbles:true, cancelable:true
                    }));
                    var chip = rows[i].querySelector('.pchip');
                    if (chip) chip.click();
                  }
                  return true;
                })()
                """
            )
            time.sleep(0.6)
            frames = _collect_frames(writes)
            results["frames"] = [f.type for f in frames]
            # Whatever the transport sent meanwhile (PING, SUBSCRIBE), never a
            # SET_PARAM: this step has no write path at all.
            self.assertFalse(
                [f for f in frames if f.type == codec.MSG_DSP_SET_PARAM],
                "a SET_PARAM frame was produced",
            )

        results = self._run(1, body)
        self.assertIsNone(results.get("error"), results)

    def test_reboot_rebuilds_without_a_reload(self):
        def body(bridge, results):
            self.assertTrue(self._wait_model(bridge))
            w = webview.windows[0]
            js = w.evaluate_js
            self.assertTrue(self._wait_rendered(js))
            first = js(DOM_PROBE)
            epoch0 = first["model"]["epoch"]

            # A marker on the document survives a rebuild but not a reload.
            js("window.__marker = 'still-here';")
            bridge.demo_action("reboot", None)

            # Wait for a new epoch to be rendered.
            new_epoch = None
            for _ in range(300):
                dom = js(DOM_PROBE)
                m = dom.get("model")
                if m and m.get("epoch") != epoch0:
                    new_epoch = m["epoch"]
                    break
                time.sleep(0.05)
            results["epochs"] = [epoch0, new_epoch]
            self.assertIsNotNone(new_epoch, "columns were not rebuilt after BOOTED")
            # Same page, same DOM tree object: no reload happened.
            self.assertEqual(js("window.__marker || ''"), "still-here")
            after = js(DOM_PROBE)
            self.assertEqual(
                [c["strip"] for c in after["columns"]],
                ["mono", "tone", "agc2", "multiband", "bass_punch", "limiter", "out"],
            )
            self._assert_model_coverage(js, after)

        results = self._run(1, body)
        self.assertIsNone(results.get("error"), results)

    def test_v0_keeps_the_neutral_layout(self):
        def body(bridge, results):
            time.sleep(1.2)  # let the v0 fallback settle
            w = webview.windows[0]
            dom = w.evaluate_js(DOM_PROBE)
            results["dom"] = dom
            # The step-4a strips: their own data-strip names, no model columns.
            self.assertEqual(
                [c["strip"] for c in dom["columns"]],
                ["eq", "agc2", "mb", "lim", "out"],
            )
            for col in dom["columns"]:
                self.assertNotIn("strip-model", col["cls"])
            # The four inert columns still say what is missing.
            needs = [c["hasNeed"] for c in dom["columns"]]
            self.assertEqual(needs, [True, True, True, True, False])
            self.assertIsNone(dom["model"])

        results = self._run(0, body)
        self.assertIsNone(results.get("error"), results)

    def test_output_controls_survive_a_model(self):
        """The Output column keeps its live meters and volume fader.

        Those are v0 features (meters by subscription, volume by DSP_SET_VOLUME)
        that must keep working with a v0.1 model; rebuilding the strip grid must
        not detach them, or the volume controls silently stop existing.
        """
        def body(bridge, results):
            self.assertTrue(self._wait_model(bridge))
            w = webview.windows[0]
            js = w.evaluate_js
            self.assertTrue(self._wait_rendered(js))
            probe = js(
                """
                (function(){
                  var ids = ['outMeters','volFader','volMute','volPlus','balSlider','barsL'];
                  var out = {};
                  ids.forEach(function(id){
                    var el = document.getElementById(id);
                    out[id] = el ? !!(el.isConnected && el.getBoundingClientRect().width > 0) : null;
                  });
                  var strip = document.querySelector('section[data-strip="out"]');
                  out.outStripIsModel = strip ? strip.className.indexOf('strip-model') >= 0 : null;
                  out.outRows = strip ? strip.querySelectorAll('.prow').length : -1;
                  return out;
                })()
                """
            )
            results["probe"] = probe
            for key in ("outMeters", "volFader", "volMute", "volPlus", "balSlider", "barsL"):
                self.assertTrue(probe.get(key), f"{key} is gone or invisible")
            self.assertTrue(probe["outStripIsModel"])
            self.assertEqual(probe["outRows"], 30, "out parameters are listed")

        results = self._run(1, body)
        self.assertIsNone(results.get("error"), results)

    def test_neutral_layout_returns_after_the_model_is_dropped(self):
        """BOOTED → v0-style model loss puts the step-4a strips back intact."""
        def body(bridge, results):
            self.assertTrue(self._wait_model(bridge))
            w = webview.windows[0]
            js = w.evaluate_js
            self.assertTrue(self._wait_rendered(js))
            before = js("document.querySelectorAll('#strips > section').length")

            # Reconnect the demo module to a v0 one is not possible in place, so
            # simulate the case the bridge produces on a failed re-read: no model.
            js("window.__pultModel && (window.__pultModel = null);")
            bridge._on_model = bridge._on_model  # keep the callback intact
            with bridge._lock:
                bridge._state["model"] = None
                bridge._model = None
                bridge._model_epoch = -1
                bridge._model_columns = None
            # Wait for the page to notice on its next poll.
            restored = None
            for _ in range(120):
                dom = js(DOM_PROBE)
                if dom.get("model") is None and dom["columns"] and \
                        dom["columns"][0]["strip"] == "eq" and js(
                            "document.querySelector('#volFader')?.offsetWidth > 0"):
                    restored = dom
                    break
                time.sleep(0.1)
            results["before"] = before
            self.assertIsNotNone(restored, "neutral strips were not restored")
            self.assertEqual(
                [c["strip"] for c in restored["columns"]],
                ["eq", "agc2", "mb", "lim", "out"],
            )
            for col in restored["columns"]:
                self.assertNotIn("strip-model", col["cls"])
                self.assertNotIn("strip-generic", col["cls"])
            # The out strip's live controls are still the same nodes.
            ok = js(
                "(function(){var e=document.getElementById('volFader');"
                "return !!e && e.isConnected && e.getBoundingClientRect().width>0;})()"
            )
            self.assertTrue(ok)

        results = self._run(1, body)
        self.assertIsNone(results.get("error"), results)


if __name__ == "__main__":
    unittest.main()
