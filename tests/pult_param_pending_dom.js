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

function lsGainColumn() {
  return {
    slot: 0,
    slot_name: "custom",
    title: "custom",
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
    block: { can_disable: false, enabled: true },
  };
}

// generic column (buildColumn) — full float range row in headless DOM

ui.renderModel({
  epoch: 1,
  proto: 1,
  layout_fp: 1,
  param_count: 1,
  slot_count: 1,
  read_only: false,
  columns: [lsGainColumn()],
});

const row = document.querySelector('.prow[data-id="tone.ls_gain"]');
assert(row, "ls_gain row");
const input = row.querySelector(".pctl input");
assert(input && input.type === "range", "range control");

ui.applyAuthoritativeParams({
  param_live: {
    by_id: {
      "tone.ls_gain": {
        value: 0,
        pending: 6,
        status: "pending",
        text: "0.00",
        error_text: "",
      },
    },
  },
});

assert(row.classList.contains("param-pending"), "row marked pending");
assert(approx(input.value, 6), "slider at pending 6.0, not center 0");
assert(row.querySelector(".ppend"), "pending label visible");
assert(row.querySelector(".pconf"), "confirmed hint visible");
const valText = row.querySelector(".pval").textContent;
assert(valText.indexOf("6.00") >= 0, "pval shows pending 6.00");
assert(valText.indexOf("0.00") >= 0, "pval still mentions confirmed 0.00");

console.log("OK pult param pending dom");