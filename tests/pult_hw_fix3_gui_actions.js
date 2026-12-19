"use strict";

/**
 * HW-FIX-3 packet item 8: exercise param gestures on tone EQ (harness + pywebview stub).
 */

const { bootApp } = require("./pult_d164_meter_display_dom.js");

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

function sleep(ms) {
  return new Promise(function (resolve) { setTimeout(resolve, ms); });
}

function toneParams() {
  const rows = [];
  const addBand = function (key, label) {
    rows.push(
      { id: "tone." + key + "_gain", name: label, has_label: true, advanced: false, type: 0, scale: 0, min: -15, max: 15, step: 0.1, value: 0, text: "0.0", read_only: false },
      { id: "tone." + key + "_on", name: label, has_label: true, advanced: false, type: 2, scale: 0, min: 0, max: 1, step: 1, value: 1, text: "вкл", read_only: false },
      { id: "tone." + key + "_freq", name: label + " F", has_label: true, advanced: false, type: 0, scale: 1, min: 20, max: 20000, step: 0, value: 200, text: "200 Hz", read_only: false },
      { id: "tone." + key + "_q", name: label + " Q", has_label: true, advanced: true, type: 0, scale: 1, min: 0.1, max: 10, step: 0, value: 1.2, text: "1.2", read_only: false },
    );
  };
  ["ls", "p1", "p2", "p3", "p4", "p5", "p6", "hs"].forEach(function (k) {
    addBand(k, k.toUpperCase());
  });
  rows.push(
    { id: "tone.hpf_on", name: "HPF", has_label: true, advanced: false, type: 2, scale: 0, min: 0, max: 1, step: 1, value: 1, text: "вкл", read_only: false },
    { id: "tone.hpf_freq", name: "HPF F", has_label: true, advanced: false, type: 0, scale: 1, min: 10, max: 500, step: 0, value: 32, text: "32 Hz", read_only: false },
    { id: "tone.hpf_slope", name: "HPF S", has_label: true, advanced: false, type: 3, scale: 0, min: 0, max: 1, step: 1, value: 0, text: "12", read_only: false, enum: ["12", "24"] },
    { id: "tone.lpf_on", name: "LPF", has_label: true, advanced: false, type: 2, scale: 0, min: 0, max: 1, step: 1, value: 0, text: "выкл", read_only: false },
    { id: "tone.tilt_on", name: "Tilt", has_label: true, advanced: false, type: 2, scale: 0, min: 0, max: 1, step: 1, value: 0, text: "выкл", read_only: false },
    { id: "tone.tilt_gain", name: "Tilt G", has_label: true, advanced: false, type: 0, scale: 0, min: -6, max: 6, step: 0.1, value: 0, text: "0.0", read_only: false },
  );
  return rows;
}

async function main() {
  let gen = 1;
  const writes = [];
  window.pywebview = {
    api: {
      set_param: function (id, value) {
        writes.push({ id: id, value: value, gen: gen });
        gen += 1;
        if (id === "tone.ls_gain" && value === 99) {
          return Promise.resolve({ ok: false, reason: "rejected", generation: gen });
        }
        return Promise.resolve({ ok: true, generation: gen, value: value });
      },
      get_state: function () {
        return Promise.resolve({
          link: { session_id: 3, role: 3, can_write: true },
          param_live: { epoch: 1, by_id: {} },
        });
      },
    },
  };

  bootApp();
  const ui = window.__pultUi;
  ui.renderModel({
    epoch: 3,
    columns: [{
      slot: 0, slot_name: "tone", title: "Тон", known: true, read_only: false,
      advanced_count: 8, params: toneParams(),
    }],
  });

  const gainInp = document.querySelector('.prow.eq-gain-row[data-id="tone.ls_gain"] input');
  const gainRow = document.querySelector('.prow.eq-gain-row[data-id="tone.ls_gain"]');
  assert(gainInp && gainRow, "ls_gain vertical control");

  ui.applyAuthoritativeParams({
    param_live: {
      epoch: 1,
      by_id: {
        "tone.ls_gain": { value: 3.5, text: "3.5", status: "live", generation: 5 },
      },
    },
  });
  const pval = gainRow.querySelector(".pval");
  const ptxt = pval ? pval.textContent : "";
  assert(ptxt.indexOf("3.5") >= 0, "confirmed gain readable got " + ptxt);

  gainInp.value = "0.5";
  gainInp.dispatchEvent(new Event("input", { bubbles: true }));
  assert(writes.length >= 1 && writes[0].id === "tone.ls_gain", "gain sendParam");

  ui.selectToneEq("p3");
  const freqRow = document.querySelector('.eq-detail-body .prow[data-id="tone.p3_freq"]');
  assert(freqRow, "selected band freq row");
  const fq = freqRow.querySelector("input[type=range]");
  fq.value = "0.6";
  fq.dispatchEvent(new Event("input", { bubbles: true }));
  assert(writes.some(function (w) { return w.id === "tone.p3_freq"; }), "freq write");

  const hpfChip = document.querySelector('.prow[data-id="tone.hpf_on"] .pchip');
  assert(hpfChip, "hpf bool");
  hpfChip.click();
  assert(writes.some(function (w) { return w.id === "tone.hpf_on"; }), "bool write");

  gainInp.value = "0.9";
  gainInp.dispatchEvent(new Event("input", { bubbles: true }));
  await sleep(5);
  ui.applyAuthoritativeParams({
    param_live: {
      by_id: {
        "tone.ls_gain": { value: 3.5, text: "3.5", status: "rejected", error_text: "fail", generation: 9 },
      },
    },
  });
  assert(gainRow.classList.contains("param-bad"), "reject surfaces");

  assert(typeof ui.applyState === "function", "applyState for eq_curve refresh hook");

  for (let r = 0; r < 3; r++) {
    gainInp.value = String(0.2 + r * 0.1);
    gainInp.dispatchEvent(new Event("input", { bubbles: true }));
  }
  assert(writes.filter(function (w) { return w.id === "tone.ls_gain"; }).length >= 3, "rapid gain");

  ui.renderModel({ epoch: 4, columns: [{ slot: 0, slot_name: "tone", title: "Тон", known: true, read_only: false, advanced_count: 0, params: toneParams() }] });
  assert(document.querySelector('section[data-strip="tone"] .eq-fixed'), "reconnect keeps EQ panel");

  console.log("OK hw-fix3 gui actions");
}

main().catch(function (err) {
  console.error("FAIL", err.message || err);
  process.exit(1);
});