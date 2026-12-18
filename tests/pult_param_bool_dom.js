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

function columnBool() {
  return {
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
  };
}

ui.renderModel({
  epoch: 1,
  proto: 1,
  layout_fp: 1,
  param_count: 1,
  slot_count: 1,
  read_only: false,
  columns: [columnBool()],
});

const row = document.querySelector('.prow[data-id="tone.hpf_on"]');
assert(row, "BOOL row rendered");
const chip = row.querySelector(".pchip");
assert(chip && chip.classList.contains("off"), "chip starts off");

const sent = [];
window.pywebview = { api: {
  set_param: function (_id, v) {
    sent.push(v);
    return Promise.resolve({ ok: true });
  },
  get_state: function () { return Promise.resolve({}); },
} };

chip.click();
assert(chip.classList.contains("on"), "first click previews ON");
chip.click();
assert(chip.classList.contains("off"), "second click previews OFF before confirmation");
assert(sent.length === 2 && sent[0] === 1 && sent[1] === 0, "device gets physical 1 then 0, not stale 1");

sent.length = 0;
chip.classList.remove("on");
chip.classList.add("off");
chip.dispatchEvent({ type: "keydown", key: " ", preventDefault: function () {} });
assert(chip.classList.contains("on"), "Space toggles BOOL preview");
chip.dispatchEvent({ type: "keydown", key: "Enter", preventDefault: function () {} });
assert(chip.classList.contains("off"), "Enter toggles BOOL preview back");

console.log("OK pult param bool dom");