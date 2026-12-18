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
      id: "tone.hpf_on",
      name: "HPF",
      has_label: true,
      advanced: false,
      value: 0,
      text: "выкл",
      type: 2,
      scale: 0,
      min: 0,
      max: 1,
      step: 1,
      read_only: false,
    }],
    expected: [],
    advanced_count: 0,
    read_only: false,
    block: { can_disable: true, enabled: true },
  }],
});

window.pywebview = { api: {
  set_param: function () { return Promise.resolve({ ok: true }); },
  get_state: function () { return Promise.resolve({}); },
} };

const row = document.querySelector('.prow[data-id="tone.hpf_on"]');
const chip = row && row.querySelector(".pchip");
assert(chip, "BOOL chip must exist");
chip.click();
assert(ui.getParamGesture() === chip, "gesture active after click");

ui.applyState({
  demo: false,
  port_open: false,
  link_status: "offline",
  param_live: null,
  volume_ui: null,
});

assert(ui.getParamGesture() === null, "offline applyState clears paramGesture");

console.log("OK pult param link loss dom");