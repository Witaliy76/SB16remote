"use strict";

/** HW-FIX-3: EQ params appear once (panel), not again in plist. */

const { bootApp } = require("./pult_d164_meter_display_dom.js");

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

function main() {
  window.pywebview = {
    api: {
      get_state: function () { return Promise.resolve(null); },
    },
  };
  bootApp();
  const ui = window.__pultUi;
  assert(ui && ui.renderModel, "need renderModel");

  const toneBand = function (n) {
    return [
      { id: "tone.p" + n + "_gain", name: "P" + n, has_label: true, advanced: false, type: 0, scale: 0, min: -15, max: 15, step: 0.1, value: 0, text: "0.0", read_only: false },
      { id: "tone.p" + n + "_on", name: "P" + n, has_label: true, advanced: false, type: 2, scale: 0, min: 0, max: 1, step: 1, value: 1, text: "вкл", read_only: false },
      { id: "tone.p" + n + "_freq", name: "F", has_label: true, advanced: false, type: 0, scale: 1, min: 20, max: 20000, step: 0, value: 200, text: "200 Hz", read_only: false },
    ];
  };
  const params = [
    { id: "tone.ls_gain", name: "LS", has_label: true, advanced: false, type: 0, scale: 0, min: -15, max: 15, step: 0.1, value: 2, text: "2.0", read_only: false },
    { id: "tone.ls_on", name: "LS", has_label: true, advanced: false, type: 2, scale: 0, min: 0, max: 1, step: 1, value: 1, text: "вкл", read_only: false },
    { id: "tone.ls_freq", name: "LF", has_label: true, advanced: false, type: 0, scale: 1, min: 20, max: 1000, step: 0, value: 100, text: "100 Hz", read_only: false },
    { id: "tone.hs_gain", name: "HS", has_label: true, advanced: false, type: 0, scale: 0, min: -15, max: 15, step: 0.1, value: -1, text: "-1.0", read_only: false },
    { id: "tone.hs_on", name: "HS", has_label: true, advanced: false, type: 2, scale: 0, min: 0, max: 1, step: 1, value: 1, text: "вкл", read_only: false },
    { id: "tone.hpf_on", name: "HPF", has_label: true, advanced: false, type: 2, scale: 0, min: 0, max: 1, step: 1, value: 1, text: "вкл", read_only: false },
    { id: "tone.hpf_freq", name: "HF", has_label: true, advanced: false, type: 0, scale: 1, min: 10, max: 500, step: 0, value: 32, text: "32 Hz", read_only: false },
  ];
  for (let n = 1; n <= 6; n++) params.push.apply(params, toneBand(n));

  ui.renderModel({
    epoch: 7,
    columns: [{
      slot: 0, slot_name: "tone", title: "Тон / EQ", known: true, read_only: false,
      advanced_count: 0, params: params,
    }],
  });

  const sec = document.querySelector('section[data-strip="tone"]');
  assert(sec && sec.querySelector(".eq-fixed"), "eq-fixed");
  assert(sec.querySelectorAll('.plist .prow[data-id="tone.ls_gain"]').length === 0,
    "no ls_gain in plist");
  assert(sec.querySelectorAll('.prow[data-id="tone.ls_gain"]').length === 1,
    "single ls_gain row in panel");
  assert(sec.querySelectorAll(".eq-f-col").length === 8, "eight fader columns");

  console.log("OK hw-fix3 tone no dup dom");
}

try {
  main();
} catch (err) {
  console.error("FAIL", err.message || err);
  process.exit(1);
}