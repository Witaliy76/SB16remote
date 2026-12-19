"use strict";

/**
 * HPF stale confirmedText: chip + set_param (no seedParamLocal).
 * RED on base 35001f15: paramLocal keeps confirmedText after unchanged readback.
 */

const { bootApp } = require("./pult_d164_meter_display_dom.js");

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

function sleep(ms) {
  return new Promise(function (resolve) { setTimeout(resolve, ms); });
}

async function main() {
  window.pywebview = {
    api: {
      set_param: function (_id, value) {
        return Promise.resolve({ ok: true, generation: 2, value: value });
      },
      get_state: function () { return Promise.resolve(null); },
    },
  };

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
          value: 0,
          text: "выкл",
          status: "live",
          generation: 1,
          epoch: 1,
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
  await sleep(20);
  chip.dispatchEvent({ type: "blur" });
  await sleep(5);

  const loc = ui.getParamLocal("tone.hpf_on");
  assert(loc && loc.gen === 2, "set_param generation expected");
  assert(loc.confirmedText === "выкл",
    "expected confirmedText from send-time live, got " + (loc && loc.confirmedText));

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

  const meta = row.querySelector(".pmeta");
  assert(chip.textContent === "вкл", "chip must follow readback, got " + chip.textContent);
  assert(!meta || meta.textContent.indexOf("выкл") === -1,
    "stale confirmedText in meta: " + (meta && meta.textContent));
  const locAfter = ui.getParamLocal("tone.hpf_on");
  assert(!locAfter || locAfter.confirmedText !== "выкл",
    "stale confirmedText still in paramLocal: " + (locAfter && locAfter.confirmedText));

  console.log("OK hw-fix1 param unchanged");
}

main().catch(function (err) {
  console.error("FAIL", err.message || err);
  process.exit(1);
});