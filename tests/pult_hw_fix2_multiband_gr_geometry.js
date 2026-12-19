"use strict";

/**
 * HW-FIX-2: multiband GR — CSS meter floor + fill (--fill) tracks telemetry.
 * DOM harness cannot parse innerHTML; structure checks run in WebView test.
 */

const fs = require("fs");
const path = require("path");

const STYLES = path.join(__dirname, "..", "ui", "styles.css");
const MB_GR_MAX_DB = 24;

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

function assertMbModelMinHeightRule() {
  const css = fs.readFileSync(STYLES, "utf8");
  assert(
    css.indexOf(".strip.strip-model .mb-meters") >= 0
      && css.indexOf("min-height: 52px") >= 0,
    "styles.css missing strip-model multiband meter floor",
  );
  assert(
    css.indexOf(".m-scale.abs") >= 0 && /\.m-scale\.abs[\s\S]*flex:\s*1\s+1\s+0/.test(css),
    "m-scale.abs must flex-grow with the GR bar column",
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
  assertMbModelMinHeightRule();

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