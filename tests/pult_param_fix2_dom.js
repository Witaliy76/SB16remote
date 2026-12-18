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

function paramState(byId) {
  return {
    model: { epoch: 1, param_count: 1, slot_count: 1, layout_fp: 1, proto: 1 },
    param_live: {
      epoch: 1,
      layout_fp: 1,
      by_id: byId,
    },
  };
}

function floatColumn(id, name, min, max, step, value, text) {
  return {
    slot: 0,
    slot_name: "custom",
    title: "custom",
    known: false,
    params: [{
      id: id,
      name: name,
      has_label: true,
      advanced: false,
      value: value,
      text: text,
      type: 0,
      scale: 0,
      min: min,
      max: max,
      step: step,
      unit: "дБ",
      read_only: false,
    }],
    expected: [],
    advanced_count: 0,
    read_only: false,
    block: { can_disable: true, enabled: true },
  };
}

function boolColumn() {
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

function enumColumn() {
  return {
    slot: 0,
    slot_name: "tone",
    title: "tone",
    known: true,
    params: [{
      id: "tone.mode",
      name: "Mode",
      has_label: true,
      advanced: false,
      value: 0,
      text: "A",
      type: 3,
      scale: 0,
      min: 0,
      max: 2,
      step: 1,
      enum: ["A", "B", "C"],
      read_only: false,
    }],
    expected: [],
    advanced_count: 0,
    read_only: false,
    block: { can_disable: true, enabled: true },
  };
}

let setParamImpl = function () { return Promise.resolve({ ok: true, generation: 1 }); };
let stateImpl = function () { return Promise.resolve({}); };
window.pywebview = {
  api: {
    set_param: function (id, v) { return setParamImpl(id, v); },
    get_state: function () { return stateImpl(); },
  },
};

// --- RANGE preview via applyState (authoritative path) ---
ui.renderModel({
  epoch: 1, proto: 1, layout_fp: 1, param_count: 1, slot_count: 1, read_only: false,
  columns: [floatColumn("tone.ls_gain", "LS", -15, 15, 0.5, 0, "0.00")],
});
ui.applyState(paramState({
  "tone.ls_gain": {
    value: 0, text: "0.00", status: "live", generation: 1, pending: null, error_text: "",
  },
}));
let rangeRow = document.querySelector(".prow[data-id='tone.ls_gain']");
if (!rangeRow) {
  const all = document.querySelectorAll(".prow");
  for (let i = 0; i < all.length; i++) {
    if (all[i].dataset.id === "tone.ls_gain") rangeRow = all[i];
  }
}
assert(rangeRow && document.getElementById("strips").contains(rangeRow),
  "range row under #strips, prows=" + document.querySelectorAll(".prow").length);
const rangeInp = rangeRow.querySelector("input[type=range]");
assert(rangeInp, "range input");
rangeInp.dispatchEvent({ type: "pointerdown" });
rangeInp.value = String(6);
rangeInp.dispatchEvent({ type: "input" });
const pval = rangeRow.querySelector(".pval");
assert(pval.textContent.indexOf("6.0") >= 0, "range drag updates numeric preview");
assert(rangeRow.querySelector(".pmeta .ppend"), "range preview meta line");
assert(rangeRow.classList.contains("param-preview"), "range preview class");

rangeInp.dispatchEvent({ type: "pointerup" });
ui.applyState(paramState({
  "tone.ls_gain": {
    value: 0, text: "0.00", status: "pending", pending: 6, generation: 2,
    error_text: "",
  },
}));
assert(rangeRow.querySelector(".pmeta .ppend").textContent.indexOf("ждём") >= 0,
  "pending meta after bridge pending");
assert(rangeRow.classList.contains("param-pending"), "pending class");

// --- BOOL text + stale generation ---
document.getElementById("strips").children.slice().forEach(function (c) { c.remove(); });
ui.renderModel({
  epoch: 2, proto: 1, layout_fp: 1, param_count: 1, slot_count: 1, read_only: false,
  columns: [boolColumn()],
});
ui.applyState(paramState({
  "tone.hpf_on": {
    value: 0, text: "выкл", status: "live", generation: 1, error_text: "",
  },
}));
const boolRow = document.querySelector("#strips .prow[data-id='tone.hpf_on']");
const chip = boolRow.querySelector(".pchip:not(.enum)");
assert(chip, "bool chip");
let calls = [];
setParamImpl = function (_id, v) {
  calls.push(v);
  return Promise.resolve({ ok: true, generation: calls.length });
};
chip.click();
assert(chip.textContent === "вкл", "bool preview text on");
chip.click();
assert(chip.textContent === "выкл", "bool second toggle text");
assert(calls.length === 2 && calls[0] === 1 && calls[1] === 0, "bool sends 1 then 0");

ui.applyState(paramState({
  "tone.hpf_on": {
    value: 0, text: "выкл", status: "pending", pending: 1, generation: 1,
    error_text: "",
  },
}));
assert(chip.classList.contains("off"),
  "stale pending gen 1 ignored — chip stays OFF");
ui.applyState(paramState({
  "tone.hpf_on": {
    value: 0, text: "выкл", status: "pending", pending: 1, generation: 3,
    error_text: "",
  },
}));
assert(chip.classList.contains("on"), "fresh pending gen 3 applies");

// --- immediate refuse ---
setParamImpl = function () {
  return Promise.resolve({ ok: false, reason: "offline" });
};
stateImpl = function () {
  return paramState({
    "tone.hpf_on": {
      value: 0, text: "выкл", status: "rejected", generation: 4,
      error_text: "нет связи", error: "offline",
    },
  });
};
chip.click();

function sleep(ms) {
  return new Promise(function (resolve) { setTimeout(resolve, ms); });
}

(async function finishAsync() {
  await sleep(30);
  assert(boolRow.querySelector(".perr"), "refusal shows error");
  assert(boolRow.classList.contains("param-bad"), "refusal row marked bad");

// --- ENUM reject ---
document.getElementById("strips").children.slice().forEach(function (c) { c.remove(); });
ui.renderModel({
  epoch: 3, proto: 1, layout_fp: 1, param_count: 1, slot_count: 1, read_only: false,
  columns: [enumColumn()],
});
ui.applyState(paramState({
  "tone.mode": {
    value: 0, text: "A", status: "live", generation: 1, error_text: "",
  },
}));
const enumRow = document.querySelector("#strips .prow[data-id='tone.mode']");
const sel = enumRow.querySelector("select");
assert(sel, "enum select");
ui.applyState(paramState({
  "tone.mode": {
    value: 0, text: "A", status: "rejected", generation: 2,
    error_text: "нет связи", error: "offline",
  },
}));
assert(enumRow.querySelector(".perr"), "enum reject error line");

  console.log("OK pult param fix2 dom");
})().catch(function (e) {
  fail(String(e && e.message ? e.message : e));
  throw e;
});