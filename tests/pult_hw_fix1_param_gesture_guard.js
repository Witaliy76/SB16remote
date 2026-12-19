"use strict";

/**
 * Review item 3: matching value in an old snapshot must not clear paramLocal during
 * a newer gesture or before ACK (loc.gen null).
 */

const { bootApp } = require("./pult_d164_meter_display_dom.js");

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

function sleep(ms) {
  return new Promise(function (resolve) { setTimeout(resolve, ms); });
}

function baseState(item) {
  return {
    demo: false,
    link_status: "online",
    port_open: true,
    model: { epoch: 4, read_only: false },
    link: { session_id: 4, can_write: true },
    param_live: { epoch: 4, by_id: { "tone.hpf_on": item } },
    block_live: { by_name: { tone: { present: true, enabled: true } } },
    console: { state: "off" },
  };
}

function columnModel() {
  return {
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
  };
}

async function testEarlyUnchangedBeforeAck() {
  let resolve;
  const pending = new Promise(function (r) { resolve = r; });
  window.pywebview = {
    api: {
      set_param: function () { return pending; },
      get_state: function () { return Promise.resolve(null); },
    },
  };
  bootApp();
  const ui = window.__pultUi;
  ui.renderModel(columnModel());
  ui.applyState(baseState({
    value: 0,
    text: "выкл",
    status: "live",
    generation: null,
    epoch: 4,
    session_id: 4,
  }));
  document.querySelector(".pchip").click();
  ui.applyState(baseState({
    value: 1,
    text: "вкл",
    status: "unchanged",
    generation: 7,
    epoch: 4,
    session_id: 4,
  }));
  const loc = ui.getParamLocal("tone.hpf_on");
  assert(loc && loc.preview === 1 && loc.gen == null,
    "early unchanged must not clear gesturing preview before ACK");
  resolve({ ok: true, generation: 7, value: 1 });
  await sleep(5);
}

async function testStaleUnchangedDuringNewPreview() {
  let gen = 6;
  let calls = 0;
  let offResolve;
  const offPending = new Promise(function (r) { offResolve = r; });
  window.pywebview = {
    api: {
      set_param: function (_id, value) {
        calls += 1;
        if (calls === 1) {
          gen += 1;
          return Promise.resolve({ ok: true, generation: gen, value: value });
        }
        return offPending;
      },
      get_state: function () { return Promise.resolve(null); },
    },
  };
  bootApp();
  const ui = window.__pultUi;
  ui.renderModel(columnModel());
  ui.applyState(baseState({
    value: 0,
    text: "выкл",
    status: "live",
    generation: null,
    epoch: 4,
    session_id: 4,
  }));
  const chip = document.querySelector(".pchip");
  chip.click();
  await sleep(20);
  const gOn = gen;
  ui.applyState(baseState({
    value: 1,
    text: "вкл",
    status: "unchanged",
    generation: gOn,
    epoch: 4,
    session_id: 4,
  }));
  assert(ui.getParamLocal("tone.hpf_on") == null,
    "setup: ON unchanged settle should clear local");
  chip.click();
  await sleep(5);
  const locBefore = ui.getParamLocal("tone.hpf_on");
  assert(locBefore && locBefore.preview === 0 && locBefore.gen == null,
    "new OFF gesture before ACK");
  ui.applyState(baseState({
    value: 1,
    text: "вкл",
    status: "unchanged",
    generation: gOn,
    epoch: 4,
    session_id: 4,
  }));
  const loc = ui.getParamLocal("tone.hpf_on");
  assert(loc && loc.preview === 0,
    "stale unchanged must not clear newer preview0 gesture");
  offResolve({ ok: true, generation: gen + 1, value: 0 });
  await sleep(5);
}

async function testStaleLiveDuringGesture() {
  window.pywebview = {
    api: {
      set_param: function () {
        return new Promise(function () { /* never */ });
      },
      get_state: function () { return Promise.resolve(null); },
    },
  };
  bootApp();
  const ui = window.__pultUi;
  ui.renderModel(columnModel());
  ui.applyState(baseState({
    value: 0,
    text: "выкл",
    status: "live",
    generation: null,
    epoch: 4,
    session_id: 4,
  }));
  document.querySelector(".pchip").click();
  await sleep(5);
  ui.applyState(baseState({
    value: 1,
    text: "вкл",
    status: "live",
    generation: 7,
    epoch: 4,
    session_id: 4,
  }));
  const loc = ui.getParamLocal("tone.hpf_on");
  assert(loc && loc.preview === 1 && loc.gen == null,
    "stale live matching value must not clear active gesture (no loc.gen yet)");
}

async function main() {
  await testEarlyUnchangedBeforeAck();
  await testStaleUnchangedDuringNewPreview();
  await testStaleLiveDuringGesture();
  console.log("OK hw-fix1 param gesture guard");
}

main().catch(function (err) {
  console.error("FAIL", err.message || err);
  process.exit(1);
});