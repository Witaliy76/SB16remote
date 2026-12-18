"use strict";

const SCENARIO_IDS = [
  "range_sequence",
  "bool_late_first_set_param",
  "enum_change_pending_reject",
  "refuse_immediate_ok_false",
  "refuse_api_exception",
  "freshness_epoch_session",
  "disconnect_reconnect_late_result",
];

/**
 * @param {{ softFail?: boolean }} opts
 * @returns {Promise<Array<{ id: string, outcome: 'pass'|'fail'|'crash', detail: string }>>}
 */
async function runParamFix2Scenarios(opts) {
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
      port_open: extra.port_open !== false,
      link_status: extra.link_status || "online",
    }, extra);
  }

  function prow(id) {
    const sel = "#strips .prow[data-id='" + id + "']";
    const row = document.querySelector(sel);
    assert(row, "production selector must match: " + sel);
    return row;
  }

  function floatColumn() {
    return {
      slot: 0, slot_name: "custom", title: "custom", known: false,
      params: [{
        id: "tone.ls_gain", name: "LS", has_label: true, advanced: false,
        value: 0, text: "0.00", type: 0, scale: 0, min: -15, max: 15,
        step: 0.5, unit: "дБ", read_only: false,
      }],
      expected: [], advanced_count: 0, read_only: false,
      block: { can_disable: true, enabled: true },
    };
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

  function enumColumn() {
    return {
      slot: 0, slot_name: "tone", title: "tone", known: true,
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
    return Promise.resolve({ ok: true, generation: setCalls.length });
  };
  let stateImpl = function () { return Promise.resolve({}); };
  let stateClock = 0;

  window.pywebview = {
    api: {
      set_param: function (id, v) { return setParamImpl(id, v); },
      get_state: function () {
        stateClock += 1;
        return stateImpl(stateClock);
      },
    },
  };

  await runScenario("range_sequence", async function () {
    setCalls.length = 0;
    ui.renderModel({
      epoch: 1, proto: 1, layout_fp: 1, param_count: 1, slot_count: 1,
      read_only: false, columns: [floatColumn()],
    });
    ui.applyState(paramState({
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "live", generation: 1,
        pending: null, error_text: "",
      },
    }));
    const rangeRow = prow("tone.ls_gain");
    const rangeInp = rangeRow.querySelector("input[type=range]");
    assert(rangeInp, "range input");

    rangeInp.dispatchEvent({ type: "pointerdown" });
    rangeInp.value = String(6);
    rangeInp.dispatchEvent({ type: "input" });
    await sleep(5);
    assert(setCalls.length === 1 && setCalls[0] === 6, "drag calls set_param(6)");
    assert(rangeRow.querySelector(".pval").textContent.indexOf("6.0") >= 0,
      "preview physical value");
    assert(rangeRow.classList.contains("param-preview"), "preview mark");
    assert(rangeRow.querySelector(".pmeta .pconf").textContent.indexOf("0.00") >= 0,
      "confirmed separate in pmeta");

    ui.applyState(paramState({
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "live", generation: 99,
        pending: null, error_text: "",
      },
    }));
    assert(Number(rangeInp.value) === 6, "stale during gesture: no jump");

    rangeInp.dispatchEvent({ type: "pointerup" });
    ui.applyState(paramState({
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "pending", pending: 6, generation: 2,
        error_text: "",
      },
    }));
    assert(rangeRow.classList.contains("param-pending"), "pending snapshot");
    assert(rangeRow.querySelector(".pmeta .ppend").textContent.indexOf("ждём") >= 0,
      "pending label");

    ui.applyState(paramState({
      "tone.ls_gain": {
        value: 6, text: "6.00", status: "live", generation: 3,
        pending: null, error_text: "",
      },
    }));
    const cv = rangeRow.querySelector(".pval").textContent;
    assert(cv.indexOf("6.0") >= 0, "confirmed readout got: " + cv);
    assert(!rangeRow.classList.contains("param-pending"), "confirmed clears pending");
  });

  await runScenario("bool_late_first_set_param", async function () {
    setCalls.length = 0;
    document.getElementById("strips").innerHTML = "";
    let resolveFirst;
    const firstHang = new Promise(function (r) { resolveFirst = r; });
    let n = 0;
    setParamImpl = function (_id, v) {
      setCalls.push(v);
      n += 1;
      if (n === 1) return firstHang;
      return Promise.resolve({ ok: true, generation: 2 });
    };
    ui.renderModel({
      epoch: 2, proto: 1, layout_fp: 1, param_count: 2, slot_count: 2,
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
    const boolRow = prow("tone.hpf_on");
    const chip = boolRow.querySelector(".pchip:not(.enum)");
    chip.click();
    chip.click();
    assert(setCalls[0] === 1 && setCalls[1] === 0, "OFF→ON→OFF wire order");
    assert(ui.getParamGesture() === chip, "second gesture survives first in flight");
    assert(chip.classList.contains("off") && chip.textContent === "выкл", "OFF preview");

    resolveFirst({ ok: true, generation: 1 });
    await sleep(25);
    const dismissInp = prow("tone.ls_gain").querySelector("input[type=range]");
    assert(dismissInp, "dismiss range control");
    dismissInp.dispatchEvent({ type: "pointerdown" });
    dismissInp.dispatchEvent({ type: "pointerup" });
    assert(ui.getParamGesture() === null,
      "range pointerdown/pointerup ends gesture (production on d921)");

    ui.applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "pending", pending: 0, generation: 2,
        error_text: "",
      },
    }, { session_id: 1 }));
    assert(chip.classList.contains("off") && chip.textContent === "выкл",
      "second operation still OFF before stale gen1");

    ui.applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "pending", pending: 1, generation: 1,
        error_text: "",
      },
    }));
    assert(chip.classList.contains("off") && chip.textContent === "выкл",
      "stale gen1 must not restore first operation after late first response");
    assert(!chip.classList.contains("on") && chip.textContent !== "вкл",
      "stale gen1 must not repaint ON from first in-flight write");
    assert(boolRow.classList.contains("param-pending") || chip.textContent === "выкл",
      "pending/confirmed must stay on second operation after stale gen1");
  });

  await runScenario("enum_change_pending_reject", async function () {
    document.getElementById("strips").innerHTML = "";
    setCalls.length = 0;
    setParamImpl = function (_id, v) {
      setCalls.push(v);
      return Promise.resolve({ ok: true, generation: setCalls.length });
    };
    stateImpl = function () { return Promise.resolve({}); };
    ui.renderModel({
      epoch: 3, proto: 1, layout_fp: 1, param_count: 1, slot_count: 1,
      read_only: false, columns: [enumColumn()],
    });
    ui.applyState(paramState({
      "tone.mode": {
        value: 0, text: "A", status: "live", generation: 1, error_text: "",
      },
    }));
    const enumRow = prow("tone.mode");
    const sel = enumRow.querySelector("select");
    sel.value = "1";
    sel.dispatchEvent({ type: "change" });
    await sleep(10);
    assert(setCalls.length === 1, "enum user change calls set_param");
    assert(sel.value === "1", "select shows target before bridge snapshot");
    assert(enumRow.classList.contains("param-preview"), "enum preview mark before snapshot");
    const prevLbl = enumRow.querySelector(".pmeta .ppend");
    assert(prevLbl && prevLbl.textContent.indexOf("предпросмотр") >= 0,
      "enum preview/pending text before snapshot");
    const confLbl = enumRow.querySelector(".pmeta .pconf");
    assert(confLbl && confLbl.textContent.indexOf("A") >= 0,
      "confirmed value separate before snapshot");
    ui.applyState(paramState({
      "tone.mode": {
        value: 0, text: "A", status: "pending", pending: 1, generation: 2,
        error_text: "",
      },
    }));
    assert(sel.value === "1", "pending shows target index");
    assert(enumRow.classList.contains("param-pending"), "enum pending row mark");
    const pendLbl = enumRow.querySelector(".pmeta .ppend");
    assert(pendLbl && pendLbl.textContent.indexOf("ждём") >= 0,
      "enum pending indication");

    setParamImpl = function () {
      return Promise.resolve({ ok: false, reason: "offline" });
    };
    stateImpl = function () {
      return Promise.resolve(paramState({
        "tone.mode": {
          value: 0, text: "A", status: "rejected", generation: 3,
          error_text: "нет связи", error: "offline",
        },
      }));
    };
    sel.value = "2";
    sel.dispatchEvent({ type: "change" });
    await sleep(40);
    assert(sel.value === "0", "rollback to confirmed");
    assert(enumRow.querySelector(".perr").textContent.indexOf("нет связи") >= 0,
      "refusal reason visible");
    assert(!enumRow.classList.contains("param-pending"), "reject clears pending");
  });

  await runScenario("refuse_immediate_ok_false", async function () {
    document.getElementById("strips").innerHTML = "";
    setParamImpl = function () {
      return Promise.resolve({ ok: false, reason: "offline" });
    };
    stateImpl = function () {
      return Promise.resolve(paramState({
        "tone.hpf_on": {
          value: 0, text: "выкл", status: "rejected", generation: 2,
          error_text: "нет связи", error: "offline",
        },
      }));
    };
    ui.renderModel({
      epoch: 4, proto: 1, layout_fp: 1, param_count: 1, slot_count: 1,
      read_only: false, columns: [boolColumn()],
    });
    ui.applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "live", generation: 1, error_text: "",
      },
    }));
    const row = prow("tone.hpf_on");
    const chip = row.querySelector(".pchip:not(.enum)");
    chip.click();
    await sleep(40);
    assert(chip.textContent === "выкл" && chip.classList.contains("off"),
      "immediate refuse rolls back text/class before any test snapshot");
    assert(row.querySelector(".perr").textContent.indexOf("нет связи") >= 0,
      "refusal reason visible");
    assert(row.classList.contains("param-bad"), "param-bad on refuse");
  });

  await runScenario("refuse_api_exception", async function () {
    document.getElementById("strips").innerHTML = "";
    setParamImpl = function () { return Promise.reject(new Error("api")); };
    stateImpl = function () {
      return Promise.resolve(paramState({
        "tone.hpf_on": {
          value: 0, text: "выкл", status: "live", generation: 1, error_text: "",
        },
      }));
    };
    ui.renderModel({
      epoch: 4, proto: 1, layout_fp: 1, param_count: 1, slot_count: 1,
      read_only: false, columns: [boolColumn()],
    });
    ui.applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "live", generation: 1, error_text: "",
      },
    }));
    const row = prow("tone.hpf_on");
    const chip = row.querySelector(".pchip:not(.enum)");
    chip.click();
    await sleep(40);
    assert(chip.textContent === "выкл" && chip.classList.contains("off"),
      "exception rolls back text/class");
    assert(row.querySelector(".perr").textContent.indexOf("ошибка вызова") >= 0,
      "visible refusal from UI path");
    assert(!row.classList.contains("param-pending"), "exception does not hang pending");
  });

  await runScenario("freshness_epoch_session", async function () {
    document.getElementById("strips").innerHTML = "";
    setCalls.length = 0;
    setParamImpl = function (_id, v) {
      setCalls.push(v);
      return Promise.resolve({ ok: true, generation: 2 });
    };
    stateImpl = function () { return Promise.resolve({}); };
    ui.renderModel({
      epoch: 10, proto: 1, layout_fp: 1, param_count: 1, slot_count: 1,
      read_only: false, columns: [floatColumn()],
    });
    ui.applyState(paramState({
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "live", generation: 1, error_text: "",
      },
    }, { epoch: 10, session_id: 100 }));
    const row = prow("tone.ls_gain");
    const inp = row.querySelector("input[type=range]");
    inp.dispatchEvent({ type: "pointerdown" });
    inp.value = String(6);
    inp.dispatchEvent({ type: "input" });
    await sleep(10);
    inp.dispatchEvent({ type: "pointerup" });
    assert(ui.getParamGesture() === null, "gesture ended before foreign snapshot");
    ui.applyState(paramState({
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "pending", pending: 6, generation: 2,
        error_text: "",
      },
    }, { epoch: 10, session_id: 100 }));
    assert(row.classList.contains("param-pending"), "operation pending before foreign snapshot");
    const pendingSliderPos = Number(inp.value);
    const pendingReadout = row.querySelector(".pval").textContent;
    assert(pendingReadout.indexOf("6") >= 0, "readout shows pending target 6 before foreign");

    const foreignEpoch = paramState({
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "live", generation: 99,
        error_text: "", epoch: 11, session_id: 100,
      },
    }, { epoch: 11, session_id: 100 });
    delete foreignEpoch.model;
    ui.applyState(foreignEpoch);
    assert(Number(inp.value) === pendingSliderPos,
      "foreign epoch: slider must stay at pending target 6");
    assert(row.querySelector(".pval").textContent.indexOf("6") >= 0,
      "foreign epoch: readout must still show 6");
    assert(row.classList.contains("param-pending") || row.classList.contains("param-preview"),
      "foreign epoch: pending mark must remain");

    const foreignSession = paramState({
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "live", generation: 99,
        error_text: "", epoch: 10, session_id: 200,
      },
    }, { epoch: 10, session_id: 200 });
    delete foreignSession.model;
    ui.applyState(foreignSession);
    assert(Number(inp.value) === pendingSliderPos,
      "foreign session: slider must stay at pending target 6");
    assert(row.querySelector(".pval").textContent.indexOf("6") >= 0,
      "foreign session: readout must still show 6");
    assert(row.classList.contains("param-pending") || row.classList.contains("param-preview"),
      "foreign session: pending mark must remain");
  });

  await runScenario("disconnect_reconnect_late_result", async function () {
    document.getElementById("strips").innerHTML = "";
    setCalls.length = 0;
    setParamImpl = function (_id, v) {
      setCalls.push(v);
      return Promise.resolve({ ok: true, generation: setCalls.length });
    };
    stateImpl = function () { return Promise.resolve({}); };
    ui.renderModel({
      epoch: 5, proto: 1, layout_fp: 1, param_count: 1, slot_count: 1,
      read_only: false, columns: [floatColumn()],
    });
    ui.applyState(paramState({
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "live", generation: 1, error_text: "",
      },
    }));
    const rRow = prow("tone.ls_gain");
    const inp = rRow.querySelector("input[type=range]");
    inp.dispatchEvent({ type: "pointerdown" });
    inp.value = String(6);
    inp.dispatchEvent({ type: "input" });
    await sleep(5);
    const n0 = setCalls.length;
    ui.applyState(paramState({
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "live", generation: 1, error_text: "",
      },
    }, { port_open: false, link_status: "offline" }));
    assert(ui.getParamGesture() === null, "disconnect clears gesture");
    assert(setCalls.length === n0, "no repeat write on disconnect");

    ui.applyState(paramState({
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "live", generation: 1, error_text: "",
      },
    }, { port_open: true, link_status: "online" }));

    inp.dispatchEvent({ type: "pointerdown" });
    inp.value = String(4);
    inp.dispatchEvent({ type: "input" });
    await sleep(5);
    const n1 = setCalls.length;
    inp.dispatchEvent({ type: "pointerup" });
    assert(ui.getParamGesture() === null, "second drag ended before late disconnect snapshot");
    ui.applyState(paramState({
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "pending", pending: 4, generation: 2,
        error_text: "",
      },
    }));
    const newerSliderPos = Number(inp.value);
    const newerReadout = rRow.querySelector(".pval").textContent;
    assert(newerReadout.indexOf("4") >= 0, "newer operation pending at 4 before late result");

    ui.applyState(paramState({
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "pending", pending: 6, generation: 1,
        error_text: "",
      },
    }));
    assert(Number(inp.value) === newerSliderPos,
      "late disconnect write must not return slider to 6");
    assert(rRow.querySelector(".pval").textContent.indexOf("4") >= 0,
      "late disconnect write must not overwrite newer preview/pending at 4");
    assert(rRow.querySelector(".pval").textContent.indexOf("6") < 0,
      "late disconnect write must not show stale target 6 in readout");
    assert(rRow.classList.contains("param-pending") || rRow.classList.contains("param-preview"),
      "late disconnect write must not finish newer operation");
    assert(setCalls.length === n1, "late disconnect result must not call set_param again");

    ui.applyState(paramState({
      "tone.ls_gain": {
        value: 4, text: "4.00", status: "live", generation: 4, error_text: "",
      },
    }));
    const shown = rRow.querySelector(".pval").textContent;
    assert(shown.indexOf("4.00") >= 0,
      "authoritative device value wins, got: " + shown);
  });

  return results;
}

module.exports = { runParamFix2Scenarios, SCENARIO_IDS };