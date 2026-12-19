"use strict";

const { bootApp } = require("./pult_d164_meter_display_dom.js");

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

bootApp();

const ui = window.__pultUi;

ui.renderModel({
  epoch: 1,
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

ui.seedParamLocal("tone.hpf_on", {
  preview: 1,
  confirmedText: "выкл",
  epoch: 1,
  session_id: 4,
  gen: 2,
});

ui.applyState({
  demo: false,
  link_status: "online",
  port_open: true,
  opened_port: "COM9",
  model: { epoch: 1, read_only: false },
  link: { session_id: 4, role: 2, can_write: true },
  bypass: { available: true, on: 0, transitioning: 0 },
  bypass_write: { status: "confirmed", pending: null },
  param_live: {
    epoch: 1,
    by_id: {
      "tone.hpf_on": {
        value: 1,
        text: "вкл",
        status: "unchanged",
        generation: 2,
        epoch: 1,
        session_id: 4,
      },
    },
  },
  block_live: { by_name: { tone: { present: true, enabled: true, effective: true } } },
  console: { state: "off" },
});

const row = document.querySelector('.prow[data-id="tone.hpf_on"]');
assert(row, "row missing");
const chip = row.querySelector(".pchip");
const meta = row.querySelector(".pmeta");
assert(chip && chip.textContent === "вкл", "chip must follow readback, got " + (chip && chip.textContent));
assert(!meta || meta.textContent.indexOf("выкл") === -1,
  "stale confirmedText in meta: " + (meta && meta.textContent));

console.log("OK hw-fix1 param unchanged");