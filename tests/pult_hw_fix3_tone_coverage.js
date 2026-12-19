"use strict";

/** Every tone.* param must appear in the EQ panel (swapped) or in .plist. */

const { bootApp } = require("./pult_d164_meter_display_dom.js");

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

function toneParams() {
  const ids = [];
  const addBand = function (key) {
    ["_gain", "_on", "_freq", "_q"].forEach(function (s) {
      ids.push("tone." + key + s);
    });
  };
  ["ls", "p1", "p2", "p3", "p4", "p5", "p6", "hs"].forEach(addBand);
  ids.push(
    "tone.hpf_on", "tone.hpf_freq", "tone.hpf_slope",
    "tone.lpf_on", "tone.lpf_freq", "tone.lpf_slope",
    "tone.tilt_on", "tone.tilt_gain", "tone.tilt_freq",
  );
  return ids.map(function (id) {
    return {
      id: id,
      name: id,
      has_label: true,
      advanced: id.indexOf("_q") >= 0 || id === "tone.tilt_freq",
      type: id.indexOf("_on") >= 0 ? 2 : 0,
      scale: id.indexOf("_freq") >= 0 ? 1 : 0,
      min: 0,
      max: 100,
      step: 0.1,
      value: 0,
      text: "0",
      read_only: false,
    };
  });
}

function main() {
  bootApp();
  const ui = window.__pultUi;
  ui.renderModel({
    epoch: 3,
    columns: [{
      slot: 0, slot_name: "tone", title: "Тон", known: true, read_only: false,
      advanced_count: 8, params: toneParams(),
    }],
  });
  const section = document.querySelector('section[data-strip="tone"]');
  assert(section, "tone section");
  const swapped = ui.toneEqSwappedIds(section);
  const plistIds = [];
  section.querySelectorAll(".plist .prow").forEach(function (row) {
    if (row.dataset.id) plistIds.push(row.dataset.id);
  });
  const reachable = swapped.concat(plistIds);
  const missing = toneParams().map(function (p) { return p.id; }).filter(function (id) {
    return reachable.indexOf(id) < 0;
  });
  assert(!missing.length, "tone params unreachable: " + missing.join(", "));
  console.log("OK hw-fix3 tone coverage", reachable.length);
}

try {
  main();
} catch (err) {
  console.error("FAIL", err.message || err);
  process.exit(1);
}