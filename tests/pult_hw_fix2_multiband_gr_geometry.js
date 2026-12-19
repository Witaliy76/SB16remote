"use strict";

/**
 * HW-FIX-2: multiband GR layout guard (meter-fixed + bar track) + setBarDb math.
 * Visible bar heights are asserted in test_pult_hw_fix2_multiband_gr.py (WebView2).
 */

const fs = require("fs");
const path = require("path");

const STYLES = path.join(__dirname, "..", "ui", "styles.css");
const APP = path.join(__dirname, "..", "ui", "app.js");
const MB_GR_MAX_DB = 24;

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

function assertMeterFixedLayoutRules() {
  const css = fs.readFileSync(STYLES, "utf8");
  const app = fs.readFileSync(APP, "utf8");
  assert(
    css.indexOf(".strip.strip-model .meter-fixed") >= 0
      && css.indexOf("flex: 0 0 auto") >= 0,
    "styles.css missing non-shrinking .meter-fixed block",
  );
  assert(
    /\.meter-fixed[\s\S]*\.gr-body[\s\S]*min-height:\s*48px/.test(css)
      && /\.gr-body \.seg-bar[\s\S]*min-height:\s*40px/.test(css),
    "styles.css missing gr-body / seg-bar track minimum",
  );
  const scaleBlock = /\.m-scale\.abs\s*\{[^}]*\}/.exec(css);
  assert(scaleBlock && !/flex:\s*1\s+1\s+0/.test(scaleBlock[0]), "m-scale.abs must not flex-grow in gr-body row");
  assert(
    /\.gr-body \.seg-bar[\s\S]*flex:\s*0\s+0\s+auto/.test(css),
    "gr-body seg-bar must keep fixed width beside scale labels",
  );
  assert(
    css.indexOf(".mb-meters.mb-six-bands") >= 0,
    "styles.css needs mb-six-bands compact layout for HQ",
  );
  assert(
    app.indexOf('classList.toggle("mb-six-bands"') >= 0,
    "applyMultiband must toggle mb-six-bands when active_bands >= 6",
  );
  assert(
    app.indexOf("function wrapMeterWidgetBlock") >= 0
      && app.indexOf('wrap.className = "meter-fixed"') >= 0
      && /wrapMeterWidgetBlock\(node\)/.test(app),
    "app.js must wrap meter widgets before plist in buildMeterStripColumn",
  );
  assert(
    app.indexOf("ch === head || ch === sep") >= 0,
    "wrapMeterWidgetBlock must compare child nodes with ===, not object keys",
  );
  assert(
    app.indexOf("eq-fixed") >= 0 && app.indexOf("buildToneColumn") >= 0,
    "app.js must build tone EQ panel in eq-fixed wrapper",
  );
}

function setBarDb(el, db, zero, span) {
  if (db === null || db === undefined || !isFinite(db)) {
    el.style.setProperty("--fill", "0%");
    return;
  }
  var pct = ((zero - db) / span) * 100;
  if (!isFinite(pct)) pct = 0;
  el.style.setProperty("--fill", Math.max(0, Math.min(100, pct)) + "%");
}

function parseFillPct(bar) {
  const raw = bar.style.getPropertyValue
    ? bar.style.getPropertyValue("--fill")
    : bar.style["--fill"];
  const m = /^([\d.]+)%$/.exec(String(raw || "").trim());
  return m ? Number(m[1]) : 0;
}

function fakeBar() {
  const bar = { style: {} };
  bar.style.setProperty = function (k, v) { this[k] = v; };
  bar.style.getPropertyValue = function (k) { return this[k] || ""; };
  return bar;
}

function main() {
  assertMeterFixedLayoutRules();

  const bar = fakeBar();
  setBarDb(bar, null, 0, MB_GR_MAX_DB);
  assert(parseFillPct(bar) <= 1, "null GR clears fill");

  setBarDb(bar, 0, 0, MB_GR_MAX_DB);
  assert(parseFillPct(bar) <= 1, "zero GR fill");

  setBarDb(bar, -12, 0, MB_GR_MAX_DB);
  assert(parseFillPct(bar) >= 49 && parseFillPct(bar) <= 51, "−12 dB → 50% fill");

  setBarDb(bar, -24, 0, MB_GR_MAX_DB);
  assert(parseFillPct(bar) >= 99, "−24 dB → full scale");

  setBarDb(bar, -8, 0, MB_GR_MAX_DB);
  const mid = parseFillPct(bar);
  setBarDb(bar, -4, 0, MB_GR_MAX_DB);
  const light = parseFillPct(bar);
  assert(mid > light, "stronger reduction → taller fill");

  console.log("OK hw-fix2 multiband gr geometry");
}

try {
  main();
} catch (err) {
  console.error("FAIL", err.message || err);
  process.exit(1);
}