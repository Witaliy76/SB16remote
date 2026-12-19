"use strict";

/**
 * HPF stale confirmedText: primes paramLocal via the real chip+set_param path
 * (no seedParamLocal). Fails on base 35001f15 before paramWriteSettled fix.
 */

const { bootApp } = require("./pult_d164_meter_display_dom.js");

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

function sleep(ms) {
  return new Promise(function (resolve) { setTimeout(resolve, ms); });
}

async function main() {
  const calls = [];
  window.call = function (method, id, value) {
    if (method === "set_param") {
      calls.push({ method: method, id: id, value: value });
      return Promise.resolve({ ok: true, generation: 2, value: value });
    }
    if (method === "get_state") {
      return Promise.resolve(null);
    }
    return Promise.resolve({ ok: true });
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
  await sleep(30);

  const loc = ui.getParamLocal("tone.hpf_on");
  assert(loc && loc.confirmedText === "выкл",
    "expected confirmedText from send-time live, got " + (loc && loc.confirmedText));
  assert(loc.preview === 1, "expected preview 1 after click");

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

  console.log("OK hw-fix1 param unchanged");
}

main().catch(function (err) {
  console.error("FAIL", err.message || err);
  process.exit(1);
});