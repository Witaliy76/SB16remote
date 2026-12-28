"""Step 2-2b regressions: the Output block, the model note, one control per param.

These are the defects reported after step 2-2, each with the check that would
have caught it:

1. the model parameter list squeezed the meters/fader block — the block
   collapsed to 0 px, the balance slider rode up over the fader, Mute was
   covered, the fader was a sliver. Checked by geometry at the three window
   sizes, including that ``.plist`` never overlaps ``.out-fixed``;
2. the model note in the top bar overflowed the window;
3. "Нормализация" / "Тонкомпенсация" / "Ночной режим" appeared twice — as a
   step-4a placeholder and as a model parameter. Checked by counting;
4. read-only had to be visible: dimmed and inert, ``not-allowed`` cursor, the
   tooltip, values still readable — and NOT the neutral "unknown" look;
5. long column titles must not ellipsise.

All of it runs in the real page inside WebView2, because every one of these was
a layout/DOM defect that a unit test of the builders could not see. Skipped when
pywebview or the WebView2 runtime is missing, like the other UI tests here.
"""

from __future__ import annotations

import pathlib
import sys
import threading
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

try:
    import webview
except ImportError:  # pragma: no cover
    webview = None  # type: ignore

from bridge import PultBridge  # noqa: E402
from pult_test_support import temp_settings_path  # noqa: E402
from webview2_check import detect_webview2_runtime  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI = ROOT / "ui"

# CSS sizes from the report. pywebview sizes the window in physical pixels and
# the CSS viewport comes out smaller, so the page is resized until innerWidth /
# innerHeight match, rather than trusting the requested numbers.
SIZES = [(1424, 860), (1058, 641), (806, 493)]

GEOMETRY = r"""
(function(){
  function box(el){ if(!el) return null; var r=el.getBoundingClientRect();
    return {x:r.left,y:r.top,w:r.width,h:r.height,
            right:r.right,bottom:r.bottom,visible:r.width>0.5&&r.height>0.5}; }
  function ov(a,b){return !!(a&&b)&&!(a.right<=b.left||a.left>=b.right||
                                    a.bottom<=b.top||a.top>=b.bottom);}
  var strip=document.querySelector('section[data-strip="out"]');
  var fader=document.getElementById('volFader');
  var bal=document.getElementById('balSlider');
  var mute=document.getElementById('volMute');
  var fixed=strip?strip.querySelector('.out-fixed'):null;
  var list=strip?strip.querySelector('.plist'):null;
  var note=document.getElementById('modelNote');
  return {
    viewport:[window.innerWidth, window.innerHeight],
    strip: box(strip), fixed: box(fixed), list: box(list),
    fader: box(fader), bal: box(bal), mute: box(mute),
    balOverFader: ov(bal?bal.getBoundingClientRect():null,
                     fader?fader.getBoundingClientRect():null),
    muteOverFader: ov(mute?mute.getBoundingClientRect():null,
                      fader?fader.getBoundingClientRect():null),
    listOverFixed: ov(fixed?fixed.getBoundingClientRect():null,
                      list?list.getBoundingClientRect():null),
    note: note?{right:note.getBoundingClientRect().right,
                clientW:document.documentElement.clientWidth,
                text:note.textContent, title:note.title}:null,
    docScrollW: document.documentElement.scrollWidth,
  };
})()
"""

AFFORDANCE = r"""
(function(){
  var sliders=document.querySelectorAll('#strips .prow input[type=range]');
  var chips=document.querySelectorAll('#strips .prow .pchip');
  var row=document.querySelector('#strips .prow');
  var r=sliders.length?sliders[0]:null;
  var c=chips.length?chips[0]:null;
  var rs=r?getComputedStyle(r):null;
  var cs=c?getComputedStyle(c):null;
  return {
    sliders: sliders.length,
    disabled: document.querySelectorAll('#strips .prow input[type=range]:disabled').length,
    tabIndex: r?r.tabIndex:null,
    sliderCursor: rs?rs.cursor:null,
    sliderOpacity: rs?parseFloat(rs.opacity):null,
    chipCursor: cs?cs.cursor:null,
    chipOpacity: cs?parseFloat(cs.opacity):null,
    rowTitle: row?row.title:null,
    // The "unknown" look must NOT be used: those values are known.
    unknownRows: document.querySelectorAll('#strips .prow.unknown').length,
    // Values must stay readable: the value text is not dimmed with the control.
    valueOpacity: (function(){var v=document.querySelector('#strips .prow .pval');
      return v?parseFloat(getComputedStyle(v).opacity):null;})()
  };
})()
"""

PLACEHOLDERS = r"""
(function(){
  var strip=document.querySelector('section[data-strip="out"]');
  if(!strip) return null;
  var toggles=strip.querySelector('.out-toggles');
  var list=strip.querySelector('.plist');
  var ids={};
  strip.querySelectorAll('.prow').forEach(function(r){
    var id=r.dataset.id||''; ids[id]=(ids[id]||0)+1;
  });
  return {
    switches: strip.querySelectorAll('.out-toggles .sw').length,
    swaps: strip.querySelectorAll('.placeholder-swap').length,
    // A placeholder toggle and a model row for the same parameter would show it
    // twice; count both shapes for the three ids that have placeholders.
    normSwitches: toggles?toggles.querySelectorAll('.sw').length:0,
    groupedToggles: list?Array.from(list.querySelectorAll('.sg-output-group > .prow.placeholder-swap'), el=>el.dataset.id):[],
    duplicates: Object.keys(ids).filter(function(k){return ids[k]>1;}),
    toggleTexts: toggles?Array.prototype.map.call(toggles.children,
      function(c){return (c.textContent||'').trim();}):[]
  };
})()
"""

TITLES = r"""
(function(){
  var out=[];
  document.querySelectorAll('#strips .strip-h h2').forEach(function(h){
    var cs=getComputedStyle(h);
    out.push({text:h.textContent,
              sw:h.scrollWidth, cw:h.clientWidth,
              ellipsis: cs.textOverflow==='ellipsis',
              clipped: h.scrollWidth>h.clientWidth+1 && cs.textOverflow==='ellipsis'});
  });
  return out;
})()
"""


@unittest.skipUnless(webview is not None, "pywebview not installed")
class TestOutputColumnRegressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ok, _ = detect_webview2_runtime()
        if not ok:
            raise unittest.SkipTest("WebView2 Runtime missing")

    def _with_page(self, model_version: int, body, *, size=None, mono=True):
        """Open the page, wait for the model (or the v0 fallback), run `body`."""
        bridge = PultBridge(
            demo=True,
            demo_model_version=model_version,
            demo_mono=mono,
            settings_path=temp_settings_path(f"22b_{model_version}"),
        )
        results = {"error": None}

        def run():
            try:
                time.sleep(1.4)
                w = webview.windows[0]
                for _ in range(50):  # a slow start answers None until the page exists
                    if w.evaluate_js("window.innerWidth"):
                        break
                    time.sleep(0.1)
                if size is not None:
                    w_css, h_css = size
                    for _ in range(10):
                        vw, vh = w.evaluate_js("[window.innerWidth,window.innerHeight]")
                        dw, dh = w_css - int(vw), h_css - int(vh)
                        if abs(dw) <= 2 and abs(dh) <= 2:
                            break
                        w.resize(int(w.width) + dw, int(w.height) + dh)
                        time.sleep(0.35)
                for _ in range(150):
                    # v0 becomes visible after the startup model grace period.
                    ready = ("!!window.__pultModel" if model_version else
                             "document.querySelector('#strips.legacy #volFader')?.offsetWidth > 0")
                    if w.evaluate_js(ready):
                        break
                    time.sleep(0.1)
                time.sleep(0.6)
                body(w, results)
            except Exception as exc:
                results["error"] = repr(exc)
            finally:
                try:
                    webview.windows[0].destroy()
                except Exception:
                    pass

        bridge.start()
        webview.create_window(
            "SB16 2-2b verify", url=(UI / "index.html").as_uri(),
            js_api=bridge, width=1058, height=641,
        )
        webview.start(lambda: threading.Thread(target=run, daemon=True).start(),
                      gui="edgechromium")
        bridge.close()
        return results

    # ---- 1. the Output block keeps its step-4a geometry -------------------

    def test_output_block_at_every_size(self):
        """Block geometry at 1424x860, 1058x641, 806x493 (drawer both ways)."""
        for size in SIZES:
            for drawer in ("collapsed", "expanded"):
                with self.subTest(size=size, drawer=drawer):
                    results = self._with_page(
                        1, self._geometry_body(size, drawer), size=size
                    )
                    self.assertIsNone(results.get("error"), results)

    def test_output_without_mono_open_log(self):
        size = (806, 493)
        results = self._with_page(
            1, self._geometry_body(size, "expanded"), size=size, mono=False
        )
        self.assertIsNone(results.get("error"), results)

    def _geometry_body(self, size, drawer):
        def body(w, results):
            w.evaluate_js(
                "(function(){var d=document.getElementById('logDrawer');"
                "if(!d)return;var open=!d.classList.contains('collapsed');"
                "if(" + ("true" if drawer == "expanded" else "false") + "&&!open)"
                "{document.getElementById('logToggle').click();}"
                "if(" + ("false" if drawer == "expanded" else "true") + "&&open)"
                "{document.getElementById('logToggle').click();}})()"
            )
            time.sleep(0.35)
            dashboard = w.evaluate_js(GEOMETRY)
            results["dashboard"] = dashboard
            self.assertFalse(dashboard["balOverFader"], f"dashboard balance over fader at {size}")
            self.assertFalse(dashboard["muteOverFader"], f"dashboard mute over fader at {size}")
            self.assertGreaterEqual(dashboard["fader"]["h"], 36)
            self.assertGreaterEqual(dashboard["fixed"]["h"], 100)
            # Studio exposes the parameter list when the Output editor opens.
            w.evaluate_js("document.querySelector('[data-strip=out] .sg-open').click()")
            time.sleep(0.5)
            self.assertTrue(w.evaluate_js("!!document.querySelector('[data-strip=out].sg-editor')"))
            g = w.evaluate_js(GEOMETRY)
            results["g"] = g
            self.assertTrue(g["fader"] and g["fader"]["visible"], "fader missing")
            self.assertTrue(g["bal"] and g["bal"]["visible"], "balance missing")
            self.assertTrue(g["mute"] and g["mute"]["visible"], "Mute missing")
            self.assertFalse(g["balOverFader"], f"balance over fader at {size}")
            self.assertFalse(g["muteOverFader"], f"Mute over fader at {size}")
            self.assertFalse(g["listOverFixed"], f"list over block at {size}")
            # Step 4a gave the fader 36 px at the minimum window; it must stay
            # at least that tall, otherwise the list has eaten the block.
            self.assertGreaterEqual(
                g["fader"]["h"], 36.0, f"fader shrank to {g['fader']['h']} at {size}"
            )
            self.assertGreaterEqual(g["fixed"]["h"], 100.0)
            self.assertGreater(g["list"]["h"], 0.0, "parameter list is gone")

            # And the shared layout check must be clean of the new kinds too.
            chk = w.evaluate_js("window.__pult_layout_check()")
            bad = [
                i for i in chk["issues"]
                if i.get("kind") in (
                    "bal_overlaps_fader", "mute_overlaps_fader",
                    "plist_overlaps_volume_block", "volume_control_clipped",
                    "volume_control_invisible", "volume_fader_too_short",
                    "model_note_clipped", "title_ellipsis",
                )
            ]
            self.assertEqual(bad, [], f"layout issues at {size}/{drawer}")

        return body

    # ---- 2. the model note fits ------------------------------------------

    def test_model_note_fits_the_minimum_window(self):
        def body(w, results):
            g = w.evaluate_js(GEOMETRY)
            results["g"] = g
            self.assertIsNotNone(g["note"], "model note missing with a model")
            note = g["note"]
            self.assertLessEqual(
                note["right"], note["clientW"] + 1.0,
                f"note overflows: right={note['right']} > client={note['clientW']}",
            )
            # Short text, full details in the tooltip.
            self.assertIn("136", note["text"])
            self.assertIn("layout_fp", note["title"])
            self.assertIn("0x4AA5483D", note["title"])

        results = self._with_page(1, body, size=(806, 493))
        self.assertIsNone(results.get("error"), results)

    # ---- 3. one control per parameter ------------------------------------

    def test_no_parameter_is_shown_twice(self):
        def body(w, results):
            p = w.evaluate_js(PLACEHOLDERS)
            results["p"] = p
            self.assertEqual(p["duplicates"], [], "a parameter rendered twice")
            # The three placeholder toggles became model controls in place.
            self.assertEqual(p["switches"], 0, "placeholder toggle left next to the model control")
            self.assertEqual(p["swaps"], 3)
            # All three toggles move to their processing groups, once each.
            self.assertCountEqual(p["groupedToggles"], ["out.norm_on", "out.loud_on", "out.night_on"])

        results = self._with_page(1, body)
        self.assertIsNone(results.get("error"), results)

    def test_placeholders_come_back_when_the_model_goes(self):
        """A reconnect to a v0 module restores the step-4a toggles, not nothing."""
        bridge = PultBridge(demo=True, demo_model_version=1,
                            settings_path=temp_settings_path("22b_drop"))
        results = {"error": None}

        def run():
            try:
                time.sleep(1.4)
                w = webview.windows[0]
                for _ in range(150):
                    if w.evaluate_js("!!window.__pultModel"):
                        break
                    time.sleep(0.1)
                time.sleep(0.5)
                results["with_model"] = w.evaluate_js(PLACEHOLDERS)
                with bridge._lock:
                    bridge._state["model"] = None
                    bridge._model = None
                    bridge._model_epoch = -1
                    bridge._model_columns = None
                for _ in range(120):
                    if not w.evaluate_js("!!window.__pultModel"):
                        break
                    time.sleep(0.1)
                time.sleep(0.6)
                results["after"] = w.evaluate_js(PLACEHOLDERS)
                results["strips"] = w.evaluate_js(
                    "Array.prototype.map.call("
                    "document.querySelectorAll('#strips > section'),"
                    "function(s){return s.dataset.strip;})"
                )
            except Exception as exc:
                results["error"] = repr(exc)
            finally:
                try:
                    webview.windows[0].destroy()
                except Exception:
                    pass

        bridge.start()
        webview.create_window(
            "SB16 2-2b drop", url=(UI / "index.html").as_uri(),
            js_api=bridge, width=1058, height=641,
        )
        webview.start(lambda: threading.Thread(target=run, daemon=True).start(),
                      gui="edgechromium")
        bridge.close()
        self.assertIsNone(results.get("error"), results)
        self.assertEqual(results["with_model"]["switches"], 0)
        self.assertEqual(results["after"]["switches"], 3, "placeholders not restored")
        self.assertEqual(results["after"]["swaps"], 0)
        self.assertEqual(results["strips"], ["eq", "agc2", "mb", "lim", "out"])
        # The restored toggles must carry their step-4a labels again.
        self.assertEqual(
            results["after"]["toggleTexts"],
            ["Нормализация", "Тонкомпенсация", "Ночной режим"],
        )

    # ---- 4. read-only is visible -----------------------------------------

    def test_read_only_is_visible_not_only_labelled(self):
        def body(w, results):
            a = w.evaluate_js(AFFORDANCE)
            results["a"] = a
            self.assertGreater(a["sliders"], 0, "no model sliders rendered")
            self.assertEqual(a["disabled"], a["sliders"], "an operable slider exists")
            self.assertEqual(a["tabIndex"], -1, "a read-only slider is focusable")
            self.assertEqual(a["sliderCursor"], "not-allowed")
            self.assertLess(a["sliderOpacity"], 0.9, "slider is not visually dimmed")
            self.assertEqual(a["chipCursor"], "not-allowed")
            self.assertLess(a["chipOpacity"], 0.9, "chip is not visually dimmed")
            # The tooltip says why, not just "read only".
            self.assertIn("Только чтение", a["rowTitle"])
            self.assertIn("не отправляет", a["rowTitle"])
            # And it is NOT the neutral look: those values are known.
            self.assertEqual(a["unknownRows"], 0, "known values shown as 'unknown'")
            # Values stay readable: not dimmed together with the control.
            self.assertGreaterEqual(a["valueOpacity"], 0.95)

        results = self._with_page(1, body)
        self.assertIsNone(results.get("error"), results)

    # ---- 5. titles must not ellipsise ------------------------------------

    def test_column_titles_are_not_ellipsised(self):
        def body(w, results):
            titles = w.evaluate_js(TITLES)
            results["titles"] = titles
            by_text = {t["text"]: t for t in titles}
            self.assertIn("Мультибенд", by_text, f"titles: {list(by_text)}")
            for t in titles:
                self.assertFalse(
                    t["clipped"],
                    f"title {t['text']!r} is clipped ({t['sw']} > {t['cw']})",
                )

        results = self._with_page(1, body, size=(806, 493))
        self.assertIsNone(results.get("error"), results)

    # ---- v0 must stay exactly as step 4a ---------------------------------

    def test_v0_layout_is_unchanged(self):
        def body(w, results):
            g = w.evaluate_js(GEOMETRY)
            p = w.evaluate_js(PLACEHOLDERS)
            titles = w.evaluate_js(TITLES)
            results.update({"g": g, "p": p, "titles": titles})
            # No model → no note, no model columns, the placeholders are there.
            self.assertIsNone(g["note"])
            self.assertEqual(p["switches"], 3)
            self.assertEqual(p["swaps"], 0)
            # The Output block still has a real fader and balance.
            self.assertTrue(g["fader"] and g["fader"]["visible"])
            self.assertFalse(g["balOverFader"])
            self.assertGreaterEqual(g["fader"]["h"], 36.0)

        results = self._with_page(0, body, size=(806, 493))
        self.assertIsNone(results.get("error"), results)


if __name__ == "__main__":
    unittest.main()
