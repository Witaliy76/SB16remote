"use strict";

/** FIX3: stale live snapshot (generation=null) while set_param in flight. */

const SCENARIO_IDS = ["stale_live_before_bridge_reply"];

async function runParamFix3StaleLiveScenarios(opts) {
  opts = opts || {};
  const soft = !!opts.softFail;
  const results = [];

  function record(id, outcome, detail) {
    results.push({ id: id, outcome: outcome, detail: detail || "" });
  }

  function assert(cond, msg) {
    if (!cond) throw new Error(msg);
  }

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  async function runScenario(id, fn) {
    try {
      await fn();
      record(id, "pass", "");
    } catch (e) {
      const msg = String(e.message || e);
      if (soft) {
        const crash = e instanceof TypeError || e instanceof ReferenceError;
        record(id, crash ? "crash" : "fail", msg);
      } else throw e;
    }
  }

  const ui = window.__pultUi;

  function paramState(byId, extra) {
    extra = extra || {};
    const epoch = extra.epoch != null ? extra.epoch : 1;
    const sessionId = extra.session_id != null ? extra.session_id : 1;
    const withCtx = {};
    Object.keys(byId).forEach(function (k) {
      const v = Object.assign({}, byId[k]);
      if (v.epoch == null) v.epoch = epoch;
      if (v.session_id == null) v.session_id = sessionId;
      withCtx[k] = v;
    });
    return Object.assign({
      model: {
        epoch: epoch, param_count: 1, slot_count: 1, layout_fp: 1, proto: 1,
      },
      param_live: { epoch: epoch, layout_fp: 1, by_id: withCtx },
      link: { session_id: sessionId, can_write: true, role: 3 },
      port_open: true,
      link_status: "online",
    }, extra);
  }

  function boolColumn() {
    return {
      slot: 0, slot_name: "tone", title: "tone", known: true,
      params: [{
        id: "tone.hpf_on", name: "HPF", has_label: true, advanced: false,
        value: 0, text: "выкл", type: 2, scale: 0, min: 0, max: 1,
        step: 1, read_only: false,
      }],
      expected: [], advanced_count: 0, read_only: false,
      block: { can_disable: true, enabled: true },
    };
  }

  function floatColumn() {
    return {
      slot: 1, slot_name: "tone2", title: "tone2", known: true,
      params: [{
        id: "tone.ls_gain", name: "LS", has_label: true, advanced: false,
        value: 0, text: "0.00", type: 0, scale: 0, min: -15, max: 15,
        step: 0.5, unit: "дБ", read_only: false,
      }],
      expected: [], advanced_count: 0, read_only: false,
      block: { can_disable: true, enabled: true },
    };
  }

  window.pywebview = {
    api: {
      set_param: function () { return new Promise(function () {}); },
      get_state: function () { return Promise.resolve({}); },
    },
  };

  await runScenario("stale_live_before_bridge_reply", async function () {
    ui.renderModel({
      epoch: 1, proto: 1, layout_fp: 1, param_count: 2, slot_count: 2,
      read_only: false, columns: [boolColumn(), floatColumn()],
    });
    ui.applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "live", generation: 1, error_text: "",
      },
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "live", generation: 1, error_text: "",
      },
    }));
    const boolRow = document.querySelector("#strips .prow[data-id='tone.hpf_on']");
    const chip = boolRow.querySelector(".pchip:not(.enum)");
    chip.click();
    await sleep(5);
    assert(chip.classList.contains("on") || chip.textContent === "вкл", "user ON preview");

    ui.applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "live", error_text: "",
      },
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "live", generation: 1, error_text: "",
      },
    }));
    assert(chip.classList.contains("on") && chip.textContent === "вкл",
      "stale live generation=null must not return BOOL to OFF before bridge reply");

    const rangeRow = document.querySelector("#strips .prow[data-id='tone.ls_gain']");
    const inp = rangeRow.querySelector("input[type=range]");
    inp.dispatchEvent({ type: "pointerdown" });
    inp.value = String(6);
    inp.dispatchEvent({ type: "input" });
    await sleep(5);
    ui.applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "live", generation: 1, error_text: "",
      },
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "live", error_text: "",
      },
    }));
    assert(rangeRow.querySelector(".pval").textContent.indexOf("6") >= 0,
      "stale live must not clear RANGE preview before bridge reply");
  });

  return results;
}

module.exports = { runParamFix3StaleLiveScenarios, SCENARIO_IDS };