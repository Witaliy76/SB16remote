"use strict";

/**
 * HW-05 HPF path: chip «вкл», readback unchanged value=1, paramLocal.confirmedText
 * still «выкл» after settle (after_on_settle in pult-hw-05-hpf-gui-evidence.json).
 * No seedParamLocal — chip click + pywebview set_param. RED on base 35001f15 app.js.
 */

const { bootApp } = require("./pult_d164_meter_display_dom.js");

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

function sleep(ms) {
  return new Promise(function (resolve) { setTimeout(resolve, ms); });
}

function assertNoStaleConfirmedText(ui, id, readbackText) {
  const loc = ui.getParamLocal(id);
  if (loc && loc.confirmedText != null && loc.confirmedText !== readbackText) {
    throw new Error(
      "stale confirmedText «" + loc.confirmedText + "» vs readback «" + readbackText + "»"
    );
  }
}

async function main() {
  window.pywebview = {
    api: {
      set_param: function (_id, value) {
        return Promise.resolve({ ok: true, generation: 7, value: value });
      },
      get_state: function () { return Promise.resolve(null); },
    },
  };

  bootApp();
  const ui = window.__pultUi;

  ui.renderModel({
    epoch: 4,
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

  ui.applyState({
    demo: false,
    link_status: "online",
    port_open: true,
    model: { epoch: 4, read_only: false },
    link: { session_id: 4, role: 2, can_write: true },
    bypass: { available: true, on: 0, transitioning: 0 },
    bypass_write: { status: "confirmed", pending: null },
    param_live: {
      epoch: 4,
      by_id: {
        "tone.hpf_on": {
          value: 0,
          text: "выкл",
          status: "live",
          generation: null,
          epoch: 4,
          session_id: 4,
        },
      },
    },
    block_live: { by_name: { tone: { present: true, enabled: true, effective: true } } },
    console: { state: "off" },
  });

  const row = document.querySelector('.prow[data-id="tone.hpf_on"]');
  const chip = row && row.querySelector(".pchip");
  assert(chip, "chip missing");
  chip.click();
  await sleep(30);

  const locMid = ui.getParamLocal("tone.hpf_on");
  assert(locMid && locMid.confirmedText === "выкл",
    "expected send-time confirmedText выкл");

  ui.applyState({
    demo: false,
    link_status: "online",
    port_open: true,
    model: { epoch: 4, read_only: false },
    link: { session_id: 4, role: 2, can_write: true },
    bypass: { available: true, on: 0, transitioning: 0 },
    bypass_write: { status: "confirmed", pending: null },
    param_live: {
      epoch: 4,
      by_id: {
        "tone.hpf_on": {
          value: 1,
          text: "вкл",
          status: "unchanged",
          generation: 7,
          epoch: 4,
          session_id: 4,
        },
      },
    },
    block_live: { by_name: { tone: { present: true, enabled: true, effective: true } } },
    console: { state: "off" },
  });

  assert(chip.textContent === "вкл",
    "chip must show readback вкл, got " + chip.textContent);
  assertNoStaleConfirmedText(ui, "tone.hpf_on", "вкл");

  console.log("OK hw-fix1 param unchanged");
}

main().catch(function (err) {
  console.error("FAIL", err.message || err);
  process.exit(1);
});