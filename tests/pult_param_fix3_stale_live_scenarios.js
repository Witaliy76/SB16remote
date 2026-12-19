"use strict";

const { bootApp } = require("./pult_d164_meter_display_dom.js");

const SCENARIO_IDS = [
  "stale_bool_before_bridge_reply",
  "stale_range_after_gesture_end",
  "stale_enum_after_change",
  "stale_then_confirm_clears",
  "stale_then_reject",
  "stale_second_sequential",
  "stale_disconnect_reconnect",
  "stale_ignore_foreign_confirm_until_resolve",
  "ui_set_param_generation_matches_live",
];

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
      bootApp(opts.appPath);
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

  function ui() {
    return window.__pultUi;
  }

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
        epoch: epoch, param_count: 4, slot_count: 4, layout_fp: 1, proto: 1,
      },
      param_live: { epoch: epoch, layout_fp: 1, by_id: withCtx },
      link: { session_id: sessionId, can_write: true, role: 3 },
      port_open: extra.port_open !== false,
      link_status: extra.link_status || "online",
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

  function enumColumn() {
    return {
      slot: 2, slot_name: "mode", title: "mode", known: true,
      params: [{
        id: "tone.mode", name: "Mode", has_label: true, advanced: false,
        value: 0, text: "A", type: 3, scale: 0, min: 0, max: 2, step: 1,
        enum: ["A", "B", "C"], read_only: false,
      }],
      expected: [], advanced_count: 0, read_only: false,
      block: { can_disable: true, enabled: true },
    };
  }

  const setCalls = [];
  let setParamImpl = function (_id, v) {
    setCalls.push(v);
    return new Promise(function () {});
  };

  window.pywebview = {
    api: {
      set_param: function (id, v) { return setParamImpl(id, v); },
      get_state: function () { return Promise.resolve({}); },
    },
  };

  await runScenario("stale_bool_before_bridge_reply", async function () {
    setParamImpl = function () { return new Promise(function () {}); };
    ui().renderModel({
      epoch: 1, proto: 1, layout_fp: 1, param_count: 3, slot_count: 3,
      read_only: false, columns: [boolColumn(), floatColumn(), enumColumn()],
    });
    ui().applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "live", generation: 1, error_text: "",
      },
    }));
    const chip = document.querySelector("#strips .prow[data-id='tone.hpf_on'] .pchip:not(.enum)");
    chip.click();
    await sleep(5);
    ui().applyState(paramState({
      "tone.hpf_on": { value: 0, text: "выкл", status: "live", error_text: "" },
    }));
    assert(chip.classList.contains("on") && chip.textContent === "вкл",
      "stale live generation=null must not return BOOL to OFF before bridge reply");
  });

  await runScenario("stale_range_after_gesture_end", async function () {
    setParamImpl = function () { return new Promise(function () {}); };
    ui().renderModel({
      epoch: 1, proto: 1, layout_fp: 1, param_count: 2, slot_count: 2,
      read_only: false, columns: [boolColumn(), floatColumn()],
    });
    ui().applyState(paramState({
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "live", generation: 1, error_text: "",
      },
    }));
    const row = document.querySelector("#strips .prow[data-id='tone.ls_gain']");
    const inp = row.querySelector("input[type=range]");
    inp.dispatchEvent({ type: "pointerdown" });
    inp.value = String(6);
    inp.dispatchEvent({ type: "input" });
    await sleep(5);
    inp.dispatchEvent({ type: "pointerup" });
    await sleep(5);
    ui().applyState(paramState({
      "tone.ls_gain": { value: 0, text: "0.00", status: "live", error_text: "" },
    }));
    assert(row.querySelector(".pval").textContent.indexOf("6") >= 0,
      "after gesture end, stale live generation=null must not clear RANGE preview");
  });

  await runScenario("stale_enum_after_change", async function () {
    setParamImpl = function () { return new Promise(function () {}); };
    ui().renderModel({
      epoch: 1, proto: 1, layout_fp: 1, param_count: 1, slot_count: 1,
      read_only: false, columns: [enumColumn()],
    });
    ui().applyState(paramState({
      "tone.mode": {
        value: 0, text: "A", status: "live", generation: 1, error_text: "",
      },
    }));
    const row = document.querySelector("#strips .prow[data-id='tone.mode']");
    const sel = row.querySelector("select");
    sel.value = "1";
    sel.dispatchEvent(new Event("change", { bubbles: true }));
    await sleep(5);
    ui().applyState(paramState({
      "tone.mode": { value: 0, text: "A", status: "live", error_text: "" },
    }));
    assert(sel.value === "1",
      "stale live generation=null must not revert ENUM user choice before bridge reply");
  });

  await runScenario("stale_then_confirm_clears", async function () {
    let resolveSet;
    setParamImpl = function () {
      return new Promise(function (r) { resolveSet = r; });
    };
    ui().renderModel({
      epoch: 1, proto: 1, layout_fp: 1, param_count: 1, slot_count: 1,
      read_only: false, columns: [boolColumn()],
    });
    ui().applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "live", generation: 1, error_text: "",
      },
    }));
    const row = document.querySelector("#strips .prow[data-id='tone.hpf_on']");
    const chip = row.querySelector(".pchip:not(.enum)");
    chip.click();
    await sleep(5);
    ui().applyState(paramState({
      "tone.hpf_on": { value: 0, text: "выкл", status: "live", error_text: "" },
    }));
    assert(chip.classList.contains("on"), "preview held through stale snapshot");
    resolveSet({ ok: true, generation: 2 });
    await sleep(5);
    ui().applyState(paramState({
      "tone.hpf_on": {
        value: 1, text: "вкл", status: "confirmed", generation: 2, error_text: "",
      },
    }));
    assert(chip.textContent === "вкл" && !row.classList.contains("param-preview"),
      "confirm must clear preview without focus shift");
  });

  await runScenario("stale_then_reject", async function () {
    let resolveSet;
    setParamImpl = function () {
      return new Promise(function (r) { resolveSet = r; });
    };
    ui().renderModel({
      epoch: 1, proto: 1, layout_fp: 1, param_count: 1, slot_count: 1,
      read_only: false, columns: [floatColumn()],
    });
    ui().applyState(paramState({
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "live", generation: 1, error_text: "",
      },
    }));
    const row = document.querySelector("#strips .prow[data-id='tone.ls_gain']");
    const inp = row.querySelector("input[type=range]");
    inp.dispatchEvent({ type: "pointerdown" });
    inp.value = String(6);
    inp.dispatchEvent({ type: "input" });
    inp.dispatchEvent({ type: "pointerup" });
    await sleep(5);
    ui().applyState(paramState({
      "tone.ls_gain": { value: 0, text: "0.00", status: "live", error_text: "" },
    }));
    assert(row.querySelector(".pval").textContent.indexOf("6") >= 0,
      "stale generation=null must keep RANGE preview before reject");
    resolveSet({ ok: true, generation: 2 });
    await sleep(5);
    ui().applyState(paramState({
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "rejected", generation: 2,
        error: "offline", error_text: "нет связи", pending: null,
      },
    }));
    assert(row.querySelector(".perr").textContent.indexOf("нет связи") >= 0,
      "reject shows refusal reason");
    assert(!row.classList.contains("param-preview"), "reject clears preview");
    assert(!row.classList.contains("param-pending"), "reject clears pending");
  });

  await runScenario("stale_second_sequential", async function () {
    setParamImpl = function () { return new Promise(function () {}); };
    ui().renderModel({
      epoch: 1, proto: 1, layout_fp: 1, param_count: 2, slot_count: 2,
      read_only: false, columns: [boolColumn(), floatColumn()],
    });
    ui().applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "live", generation: 1, error_text: "",
      },
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "live", generation: 1, error_text: "",
      },
    }));
    const chip = document.querySelector("#strips .prow[data-id='tone.hpf_on'] .pchip:not(.enum)");
    chip.click();
    await sleep(5);
    ui().applyState(paramState({
      "tone.hpf_on": { value: 0, text: "выкл", status: "live", error_text: "" },
    }));
    assert(chip.classList.contains("on"), "first op preview held");
    const row2 = document.querySelector("#strips .prow[data-id='tone.ls_gain']");
    const inp = row2.querySelector("input[type=range]");
    inp.dispatchEvent({ type: "pointerdown" });
    inp.value = String(4);
    inp.dispatchEvent({ type: "input" });
    inp.dispatchEvent({ type: "pointerup" });
    await sleep(5);
    ui().applyState(paramState({
      "tone.hpf_on": { value: 0, text: "выкл", status: "live", error_text: "" },
      "tone.ls_gain": { value: 0, text: "0.00", status: "live", error_text: "" },
    }));
    assert(chip.classList.contains("on"), "first BOOL preview survives second action stale snap");
    assert(row2.querySelector(".pval").textContent.indexOf("4") >= 0,
      "second RANGE preview survives stale snap");
  });

  await runScenario("stale_disconnect_reconnect", async function () {
    let resolveFirst;
    let resolveSecond;
    let callN = 0;
    setParamImpl = function () {
      callN += 1;
      if (callN === 1) {
        return new Promise(function (r) { resolveFirst = r; });
      }
      return new Promise(function (r) { resolveSecond = r; });
    };
    ui().renderModel({
      epoch: 1, proto: 1, layout_fp: 1, param_count: 1, slot_count: 1,
      read_only: false, columns: [boolColumn()],
    });
    ui().applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "live", generation: 1, error_text: "",
      },
    }));
    const chip = document.querySelector("#strips .prow[data-id='tone.hpf_on'] .pchip:not(.enum)");
    chip.click();
    await sleep(5);
    ui().applyState(paramState({
      "tone.hpf_on": { value: 0, text: "выкл", status: "live", error_text: "" },
    }));
    assert(chip.classList.contains("on"), "stale live holds BOOL preview while online");
    resolveFirst({ ok: true, generation: 2 });
    await sleep(10);
    ui().applyState(paramState({
      "tone.hpf_on": { value: 0, text: "выкл", status: "live", generation: 1, error_text: "" },
    }, { port_open: false, link_status: "offline" }));
    await sleep(5);
    assert(!ui().getParamLocal("tone.hpf_on"), "offline clears local preview per applyState");
    ui().applyState(paramState({
      "tone.hpf_on": { value: 0, text: "выкл", status: "live", generation: 1, error_text: "" },
    }, { port_open: true, link_status: "online" }));
    chip.click();
    await sleep(5);
    assert(chip.classList.contains("on"), "newer choice ON after reconnect");
    ui().applyState(paramState({
      "tone.hpf_on": { value: 0, text: "выкл", status: "live", error_text: "" },
    }));
    assert(chip.classList.contains("on"),
      "late stale OFF of old write must not replace newer ON choice");
    resolveSecond({ ok: true, generation: 3 });
    await sleep(10);
    ui().applyState(paramState({
      "tone.hpf_on": {
        value: 1, text: "вкл", status: "confirmed", generation: 3, error_text: "",
      },
    }));
    assert(chip.textContent === "вкл" && chip.classList.contains("on"),
      "authoritative confirmed ON for newer operation");
  });

  await runScenario("stale_ignore_foreign_confirm_until_resolve", async function () {
    let resolveSet;
    setParamImpl = function () {
      return new Promise(function (r) { resolveSet = r; });
    };
    ui().renderModel({
      epoch: 1, proto: 1, layout_fp: 1, param_count: 1, slot_count: 1,
      read_only: false, columns: [boolColumn()],
    });
    ui().applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "live", generation: 1, error_text: "",
      },
    }));
    const row = document.querySelector("#strips .prow[data-id='tone.hpf_on']");
    const chip = row.querySelector(".pchip:not(.enum)");
    chip.click();
    await sleep(5);
    ui().applyState(paramState({
      "tone.hpf_on": { value: 0, text: "выкл", status: "live", error_text: "" },
    }));
    ui().applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "confirmed", generation: 5, error_text: "",
      },
    }));
    assert(chip.classList.contains("on"), "foreign confirmed must not beat in-flight user ON");
    resolveSet({ ok: true, generation: 2 });
    await sleep(5);
    ui().applyState(paramState({
      "tone.hpf_on": {
        value: 1, text: "вкл", status: "confirmed", generation: 2, error_text: "",
      },
    }));
    assert(chip.textContent === "вкл" && !row.classList.contains("param-preview"),
      "operation confirm wins and clears preview");
  });

  await runScenario("ui_set_param_generation_matches_live", async function () {
    let resolveSet;
    setParamImpl = function () {
      return new Promise(function (r) { resolveSet = r; });
    };
    ui().renderModel({
      epoch: 1, proto: 1, layout_fp: 1, param_count: 1, slot_count: 1,
      read_only: false, columns: [boolColumn()],
    });
    ui().applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "live", generation: 2, error_text: "",
      },
    }));
    const chip = document.querySelector("#strips .prow[data-id='tone.hpf_on'] .pchip:not(.enum)");
    chip.click();
    await sleep(5);
    ui().applyState(paramState({
      "tone.hpf_on": { value: 0, text: "выкл", status: "live", error_text: "" },
    }));
    assert(chip.classList.contains("on"), "preview until bridge generation arrives");
    resolveSet({ ok: true, generation: 3 });
    await sleep(10);
    const loc = ui().getParamLocal("tone.hpf_on");
    assert(loc && loc.gen === 3, "UI stores bridge generation 3 not optimistic 1");
    ui().applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "live", generation: 1, error_text: "",
      },
    }));
    assert(chip.classList.contains("on"), "stale gen 1 ignored while op gen is 3");
    ui().applyState(paramState({
      "tone.hpf_on": {
        value: 1, text: "вкл", status: "confirmed", generation: 3, error_text: "",
      },
    }));
    assert(chip.textContent === "вкл", "snapshot with bridge generation 3 confirms");
  });

  return results;
}

module.exports = { runParamFix3StaleLiveScenarios, SCENARIO_IDS };