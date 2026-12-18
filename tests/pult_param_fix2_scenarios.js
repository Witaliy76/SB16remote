"use strict";

async function runParamFix2Scenarios(opts) {
  opts = opts || {};
  const soft = !!opts.softFail;
  const failures = [];

  function hardFail(msg) {
    if (soft) {
      failures.push(msg);
      return;
    }
    throw new Error(msg);
  }

  function assert(cond, msg) {
    if (!cond) hardFail(msg);
  }

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  async function step(_name, fn) {
    try {
      await fn();
    } catch (e) {
      if (soft) failures.push(String(e.message || e));
      else throw e;
    }
  }

  const ui = window.__pultUi;

  function paramState(byId, extra) {
    extra = extra || {};
    return Object.assign({
      model: { epoch: 1, param_count: 1, slot_count: 1, layout_fp: 1, proto: 1 },
      param_live: { epoch: 1, layout_fp: 1, by_id: byId },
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

  window.pywebview = {
    api: {
      set_param: function (id, v) { return setParamImpl(id, v); },
      get_state: function () { return stateImpl(); },
    },
  };

  await step("range_sequence", async function () {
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

  await step("bool_late_first_set_param", async function () {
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
      epoch: 2, proto: 1, layout_fp: 1, param_count: 1, slot_count: 1,
      read_only: false, columns: [boolColumn()],
    });
    ui.applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "live", generation: 1, error_text: "",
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
    ui.applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "pending", pending: 1, generation: 1,
        error_text: "",
      },
    }));
    assert(chip.classList.contains("off") && chip.textContent === "выкл",
      "stale snapshot must not restore first operation");
  });

  await step("enum_change_pending_reject", async function () {
    document.getElementById("strips").innerHTML = "";
    setCalls.length = 0;
    setParamImpl = function (_id, v) {
      setCalls.push(v);
      return Promise.resolve({ ok: true, generation: setCalls.length });
    };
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
    ui.applyState(paramState({
      "tone.mode": {
        value: 0, text: "A", status: "pending", pending: 1, generation: 2,
        error_text: "",
      },
    }));
    assert(sel.value === "1", "pending shows target index");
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
    await sleep(30);
    ui.applyState(paramState({
      "tone.mode": {
        value: 0, text: "A", status: "rejected", generation: 4,
        error_text: "нет связи", error: "offline",
      },
    }));
    assert(sel.value === "0", "rollback to confirmed");
    assert(enumRow.querySelector(".perr").textContent.indexOf("нет связи") >= 0,
      "refusal reason visible");
  });

  await step("refuse_exception_noresp", async function () {
    if (opts.skipApiException) return;
    document.getElementById("strips").innerHTML = "";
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
    stateImpl = function () {
      return Promise.resolve(paramState({
        "tone.hpf_on": {
          value: 0, text: "выкл", status: "rejected", generation: 5,
          error_text: "нет связи", error: "offline",
        },
      }));
    };
    setParamImpl = function () {
      return Promise.resolve({ ok: false, reason: "offline" });
    };
    chip.click();
    await sleep(30);
    assert(chip.textContent === "выкл" && chip.classList.contains("off"),
      "immediate refuse rolls back text/class");
    assert(row.querySelector(".perr"), "refusal visible");

    setParamImpl = function () { return Promise.reject(new Error("api")); };
    chip.click();
    await sleep(20);
    ui.applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "rejected", generation: 6,
        error_text: "ошибка API", error: "exception",
      },
    }));
    assert(chip.classList.contains("off"), "exception path not stuck ON");

    setParamImpl = function () { return new Promise(function () {}); };
    chip.click();
    await sleep(10);
    ui.applyState(paramState({
      "tone.hpf_on": {
        value: 0, text: "выкл", status: "rejected", generation: 7,
        error_text: "таймаут", error: "unconfirmed",
      },
    }));
    assert(!row.classList.contains("param-pending"), "no-response does not hang pending");
  });

  await step("disconnect_reconnect_late_result", async function () {
    document.getElementById("strips").innerHTML = "";
    setCalls.length = 0;
    setParamImpl = function (_id, v) {
      setCalls.push(v);
      return Promise.resolve({ ok: true, generation: setCalls.length });
    };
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
    ui.applyState(paramState({
      "tone.ls_gain": {
        value: 0, text: "0.00", status: "pending", pending: 6, generation: 1,
        error_text: "",
      },
    }));
    assert(Number(inp.value) === 4, "late reconnect result must not overwrite new preview");
    assert(setCalls.length === n1, "stale must not trigger new set_param");
    ui.applyState(paramState({
      "tone.ls_gain": {
        value: 4, text: "4.00", status: "live", generation: 4, error_text: "",
      },
    }));
    assert(rRow.querySelector(".pval").textContent.indexOf("4.00") >= 0,
      "authoritative device value wins");
  });

  return failures;
}

module.exports = { runParamFix2Scenarios };