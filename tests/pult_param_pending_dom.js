"use strict";

const { bootApp } = require("./pult_d164_meter_display_dom.js");

function fail(msg) {
  console.error("FAIL " + msg);
  process.exitCode = 1;
}

function assert(cond, msg) {
  if (!cond) {
    fail(msg);
    throw new Error(msg);
  }
}

function approx(a, b, eps) {
  return Math.abs(Number(a) - Number(b)) <= (eps || 1e-4);
}

bootApp();
const ui = window.__pultUi;

ui.renderModel({
  epoch: 1,
  proto: 1,
  layout_fp: 1,
  param_count: 1,
  slot_count: 1,
  read_only: false,
  columns: [{
    slot: 0,
    slot_name: "tone",
    title: "tone",
    known: true,
    params: [{
      id: "tone.ls_gain",
      name: "Усиление низкой полосы",
      has_label: true,
      advanced: false,
      value: 0,
      text: "0.00",
      type: 0,
      scale: 0,
      min: -15,
      max: 15,
      step: 0.5,
      unit: "дБ",
      read_only: false,
    }],
    expected: [],
    advanced_count: 0,
    read_only: false,
    block: { can_disable: true, enabled: true },
  }],
});

const row = document.querySelector('.prow[data-id="tone.ls_gain"]');
assert(row, "ls_gain row");
let input = null;
const pctl = row.querySelector(".pctl");
if (pctl) {
  const kids = pctl.children || [];
  for (let i = 0; i < kids.length; i++) {
    if (kids[i].type === "range") input = kids[i];
  }
}
assert(input, "range control");

const item = {
  value: 0,
  pending: 6,
  status: "pending",
  text: "0.00",
  error_text: "",
};
input.value = String(ui.paramScale.sliderPositionFromValue(6, {
  min: -15, max: 15, step: 0.5, scale: 0,
}));
ui.paintParamValueCell(row, item, true, 6);

assert(row.classList.contains("param-pending"), "row marked pending");
assert(approx(input.value, 6), "slider at pending 6.0, not center 0");
const pmeta = row.querySelector(".pmeta");
assert(pmeta, "pmeta second line");
assert(pmeta.querySelector(".ppend"), "pending label on pmeta");
assert(pmeta.querySelector(".pconf"), "confirmed hint on pmeta");
const metaText = pmeta.textContent;
assert(metaText.indexOf("ждём запись") >= 0, "pending label text");
assert(metaText.indexOf("в модуле") >= 0 && metaText.indexOf("0.00") >= 0, "module value");
const valText = row.querySelector(".pval").textContent;
assert(valText.indexOf("6.0") >= 0, "pval shows pending ~6 dB");
assert(valText.indexOf("ждём") < 0, "pval no longer clips pending label");

console.log("OK pult param pending dom");