"use strict";

/** HW-FIX-3: tone EQ panel layout + wrapMeterWidgetBlock node comparison guard. */

const fs = require("fs");
const path = require("path");

const STYLES = path.join(__dirname, "..", "ui", "styles.css");
const APP = path.join(__dirname, "..", "ui", "app.js");

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

function main() {
  const css = fs.readFileSync(STYLES, "utf8");
  const app = fs.readFileSync(APP, "utf8");

  assert(app.indexOf("ch === head || ch === sep") >= 0,
    "wrapMeterWidgetBlock must not use DOM nodes as object keys");
  assert(app.indexOf("function fillToneEqPanel") >= 0,
    "tone EQ must be wired in buildToneColumn");
  assert(app.indexOf("eq-fixed") >= 0 && css.indexOf(".eq-fixed") >= 0,
    "eq-fixed wrapper required for tone column");

  assert(
    css.indexOf('.strip.strip-model[data-strip="tone"] .eq-plot') >= 0
      && /min-height:\s*11[0-9]px/.test(css),
    "model tone eq-plot needs >=110px min-height",
  );
  assert(/\.eq-y[\s\S]*grid-template-columns:\s*28px/.test(css)
      || css.indexOf("grid-template-columns: 28px 1fr") >= 0,
    "eq-curve needs wider Y-axis gutter");
  assert(css.indexOf(".prow.eq-gain-row input") >= 0,
    "vertical gain slider styles required");

  assert(app.indexOf("TONE_EQ_FADER_BANDS") >= 0
      && app.indexOf("tone.ls_gain") >= 0
      && app.indexOf("tone.p6_gain") >= 0,
    "eight filter gain ids must map to faders");
  assert(app.indexOf("TONE_EQ_SPECIAL") >= 0,
    "HPF/LPF/Tilt chip row required");

  assert(!/function applyEqCurve[\s\S]*local.*curve/.test(app),
    "EQ curve must come from state only (no local synthesis in applyEqCurve)");

  console.log("OK hw-fix3 tone eq geometry");
}

try {
  main();
} catch (err) {
  console.error("FAIL", err.message || err);
  process.exit(1);
}