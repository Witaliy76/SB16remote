"use strict";

/**
 * Deterministic DOM regression for global bypass and the EQ caption.
 * Loads the real ui/app.js and drives applyState + clicks.
 * node --check is not this test.
 */

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const APP = process.env.PULT_APP_JS
  || path.join(__dirname, "..", "ui", "app.js");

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

class ClassList {
  constructor(el) {
    this.el = el;
  }
  _parts() {
    return String(this.el.className || "").split(/\s+/).filter(Boolean);
  }
  _write(parts) {
    this.el.className = parts.join(" ");
  }
  add() {
    const s = new Set(this._parts());
    for (let i = 0; i < arguments.length; i++) s.add(arguments[i]);
    this._write(Array.from(s));
  }
  remove() {
    const drop = new Set();
    for (let i = 0; i < arguments.length; i++) drop.add(arguments[i]);
    this._write(this._parts().filter(function (n) { return !drop.has(n); }));
  }
  toggle(name, force) {
    const has = this.contains(name);
    const on = force === undefined ? !has : !!force;
    if (on) this.add(name);
    else this.remove(name);
    return on;
  }
  contains(name) {
    return this._parts().indexOf(name) !== -1;
  }
}

class El {
  constructor(tag) {
    this.tagName = String(tag || "div").toUpperCase();
    this.id = "";
    this.className = "";
    this.classList = new ClassList(this);
    this.children = [];
    this.parent = null;
    this.dataset = {};
    this._attr = {};
    this._text = "";
    this._listeners = {};
    this.style = {};
    const self = this;
    this.style.setProperty = function (k, v) { self.style[k] = v; };
    this.disabled = false;
    this.title = "";
    this.value = "";
    this.type = "";
    this.tabIndex = 0;
    this.scrollHeight = 0;
    this.scrollTop = 0;
    this.clientHeight = 0;
  }
  set textContent(v) {
    this._text = v == null ? "" : String(v);
    this.children = [];
  }
  get textContent() {
    if (this.children.length) {
      return this.children.map(function (c) { return c.textContent; }).join("");
    }
    return this._text;
  }
  set innerHTML(v) {
    if (v === "" || v == null) {
      this.children = [];
      this._text = "";
    }
  }
  get innerHTML() { return ""; }
  get options() {
    return this.children.filter(function (c) { return c.tagName === "OPTION"; });
  }
  setAttribute(name, value) {
    this._attr[name] = String(value);
    const m = /^data-(.+)$/.exec(name);
    if (m) this.dataset[m[1].replace(/-([a-z])/g, function (_a, c) { return c.toUpperCase(); })] = String(value);
  }
  getAttribute(name) { return this._attr[name]; }
  addEventListener(type, fn) {
    (this._listeners[type] || (this._listeners[type] = [])).push(fn);
  }
  removeEventListener() {}
  closest(selector) {
    for (let node=this; node; node=node.parent) if (matches(node,selector)) return node;
    return null;
  }
  appendChild(child) {
    if (child.parent && child.parent.removeChild) child.parent.removeChild(child);
    child.parent = this;
    this.children.push(child);
    return child;
  }
  removeChild(child) {
    const i = this.children.indexOf(child);
    if (i >= 0) this.children.splice(i, 1);
    if (child.parent === this) child.parent = null;
    return child;
  }
  remove() { if (this.parent) this.parent.removeChild(this); }
  querySelector(sel) {
    const all = this.querySelectorAll(sel);
    return all[0] || null;
  }
  querySelectorAll(sel) {
    const out = [];
    walk(this, function (el) {
      if (el !== this && matches(el, sel)) out.push(el);
    }.bind(this));
    return out;
  }
  click() {
    const list = (this._listeners.click || []).slice();
    for (let i = 0; i < list.length; i++) list[i].call(this, { target: this, preventDefault: function () {} });
  }
}

function matches(el, sel) {
  if (!sel) return false;
  const chunks = sel.split(",").map(function (s) { return s.trim(); });
  return chunks.some(function (one) { return matchOne(el, one); });
}

function matchOne(el, sel) {
  if (!sel || sel.indexOf(":scope") !== -1) return false;
  let rest = sel;
  let tag = "";
  if (/^[A-Za-z]/.test(rest)) {
    const m = rest.match(/^([A-Za-z0-9-]+)/);
    if (!m) return false;
    tag = m[1].toUpperCase();
    rest = rest.slice(m[0].length);
  }
  const classes = [];
  const attrs = [];
  while (rest.length) {
    if (rest.charAt(0) === ".") {
      const m = rest.match(/^\.([A-Za-z0-9_-]+)/);
      if (!m) return false;
      classes.push(m[1]);
      rest = rest.slice(m[0].length);
    } else if (rest.charAt(0) === "[") {
      const eq = rest.match(/^\[data-([A-Za-z0-9_-]+)="([^"]*)"\]/);
      const bare = rest.match(/^\[data-([A-Za-z0-9_-]+)\]/);
      if (eq) {
        attrs.push([eq[1], eq[2]]);
        rest = rest.slice(eq[0].length);
      } else if (bare) {
        attrs.push([bare[1], null]);
        rest = rest.slice(bare[0].length);
      } else return false;
    } else if (rest.charAt(0) === "#") {
      const m = rest.match(/^#([A-Za-z0-9_-]+)/);
      if (!m || el.id !== m[1]) return false;
      rest = rest.slice(m[0].length);
    } else return false;
  }
  if (tag && el.tagName !== tag) return false;
  for (let i = 0; i < classes.length; i++) {
    if (!el.classList.contains(classes[i])) return false;
  }
  for (let i = 0; i < attrs.length; i++) {
    const key = attrs[i][0];
    const camel = key.replace(/-([a-z])/g, function (_a, c) { return c.toUpperCase(); });
    const got = el.dataset[camel];
    if (got === undefined || got === "") return false;
    if (attrs[i][1] !== null && String(got) !== attrs[i][1]) return false;
  }
  return !!(tag || classes.length || attrs.length);
}

function walk(el, fn) {
  fn(el);
  const kids = el.children.slice();
  for (let i = 0; i < kids.length; i++) walk(kids[i], fn);
}

const byId = {};
const body = new El("body");
body.id = "body";

function getElementById(id) {
  if (!byId[id]) {
    const el = new El("div");
    el.id = id;
    body.appendChild(el);
    byId[id] = el;
  }
  return byId[id];
}

const document = {
  documentElement: { lang: "ru" },
  body: body,
  activeElement: null,
  getElementById: getElementById,
  createElement: function (tag) { return new El(tag); },
  createElementNS: function (_ns, tag) { return new El(tag); },
  querySelector: function (sel) {
    const all = document.querySelectorAll(sel);
    return all[0] || null;
  },
  querySelectorAll: function (sel) {
    const out = [];
    walk(body, function (el) {
      if (matches(el, sel)) out.push(el);
    });
    return out;
  },
  addEventListener: function () {},
};

const bypassBtn = new El("button");
bypassBtn.className = "btn bypass unknown";
bypassBtn.disabled = true;
body.appendChild(bypassBtn);

const tone = new El("section");
tone.dataset.strip = "tone";
tone.setAttribute("data-strip", "tone");
const plot = new El("div");
plot.className = "eq-plot";
tone.appendChild(plot);
body.appendChild(tone);

const calls = [];
let nextResult = { ok: true };
const confirmLog = [];
let confirmAnswer = true;

const global = {
  document: document,
  console: console,
  setTimeout: setTimeout,
  clearTimeout: clearTimeout,
  setInterval: setInterval,
  clearInterval: clearInterval,
  addEventListener: function () {},
  removeEventListener: function () {},
  confirm: function (msg) {
    confirmLog.push(String(msg));
    return confirmAnswer;
  },
  pywebview: {
    api: {
      set_bypass: function (on) {
        calls.push(on);
        return Promise.resolve(nextResult);
      },
    },
  },
};
global.window = global;
global.HTMLElement = El;
vm.createContext(global);
require("./ui_languages.js")(global, (src, opt) => vm.runInContext(src, global, opt));
vm.runInContext(fs.readFileSync(APP, "utf8"), global, { filename: APP });

if (!global.__pultUi || typeof global.__pultUi.applyState !== "function") {
  fail("window.__pultUi.applyState missing");
  process.exit(1);
}

function state(over) {
  const base = {
    demo: false,
    connected: true,
    link_status: "online",
    port_open: true,
    ports: [],
    port_mode: "auto",
    format: null,
    meters: null,
    volume: null,
    firmware: "",
    opened_port: "COM9",
    model: { epoch: 1, read_only: false },
    link: { role: 2, can_write: true },
    bypass: { available: true, on: 0, transitioning: 0, state_revision: 1 },
    bypass_write: { status: "confirmed", pending: null, error: "", error_text: "" },
    block_live: {
      by_name: {
        limiter: { present: true, enabled: true, effective: true },
        out: { present: true, enabled: true, effective: true },
      },
    },
    param_live: { by_id: { "out.loud_on": { value: 1, text: "1", status: "live" } } },
    volume_ui: {
      locked: false,
      fader_cdb: -1400,
      mute: 0,
      balance_db: 2,
      balance_thumb: 40,
      readout: "-14.0",
    },
    eq_curve: { count: 1, points: [{ x: 0.5, db: 1.5 }] },
    eq_curve_status: "live",
    console: { mode: "off", state: "off", ports: [] },
  };
  const st = Object.assign({}, base, over || {});
  if (over && over.bypass) st.bypass = Object.assign({}, base.bypass, over.bypass);
  if (over && over.bypass_write) st.bypass_write = Object.assign({}, base.bypass_write, over.bypass_write);
  if (over && over.volume_ui) st.volume_ui = Object.assign({}, base.volume_ui, over.volume_ui);
  return st;
}

function apply(st) { global.__pultUi.applyState(st); }
function btn() { return document.querySelector(".btn.bypass"); }
function eqPlot() {
  const section = document.querySelector('section[data-strip="tone"]');
  return section ? section.querySelector(".eq-plot") : null;
}

function flush() {
  return new Promise(function (resolve) { setImmediate(resolve); });
}

async function main() {
  const vol = global.document.getElementById("volFader");
  const mute = global.document.getElementById("volMute");
  const bal = global.document.getElementById("balSlider");

  apply(state({}));
  assert(btn().dataset.bypassState === "confirmed", "OFF confirmed state is " + btn().dataset.bypassState);
  assert(!btn().disabled, "confirmed OFF stayed disabled");
  const faderBefore = vol.value;
  const muteBefore = mute.textContent;
  const balBefore = bal.value;

  confirmAnswer = false;
  confirmLog.length = 0;
  calls.length = 0;
  btn().click();
  assert(confirmLog.length === 1, "enable did not warn, confirms=" + confirmLog.length);
  assert(confirmLog[0].indexOf("Limiter") !== -1,
    "limiter missing from warning: " + confirmLog[0]);
  assert(confirmLog[0].indexOf("Громкость") !== -1,
    "loudness-level warning missing: " + confirmLog[0]);
  assert(confirmLog[0].toLowerCase().indexOf("loudness") === -1,
    "confused with loudness feature: " + confirmLog[0]);
  assert(calls.length === 0, "cancel still transmitted " + JSON.stringify(calls));

  confirmAnswer = true;
  btn().click();
  assert(JSON.stringify(calls) === "[1]", "accept enable sent " + JSON.stringify(calls));

  apply(state({ bypass: { on: 1, transitioning: 0 } }));
  assert(btn().classList.contains("on"), "authoritative ON did not light the button");
  assert(btn().title.indexOf("Limiter") !== -1,
    "active bypass tooltip missing warning: " + btn().title);
  assert(eqPlot().dataset.eqMeaning === "configured",
    "bypass EQ label is " + (eqPlot() && eqPlot().dataset.eqMeaning));
  const confirmsAfterEnable = confirmLog.length;
  btn().click();
  assert(confirmLog.length === confirmsAfterEnable, "return to processed asked to enable again");
  assert(JSON.stringify(calls) === "[1,0]", "OFF→ON→click sent " + JSON.stringify(calls));
  assert(vol.value === faderBefore, "bypass click rewrote the fader");
  assert(mute.textContent === muteBefore, "bypass click rewrote mute");
  assert(bal.value === balBefore, "bypass click rewrote balance");

  apply(state({ bypass: { on: 0 } }));
  calls.length = 0;
  apply(state({ bypass: { on: 1, transitioning: 1 }, bypass_write: { status: "transitioning", pending: null } }));
  assert(btn().dataset.bypassState === "transitioning", "prolonged transition state is " + btn().dataset.bypassState);
  assert(!btn().disabled, "prolonged transition locked the button");
  const confirmsBeforeReturn = confirmLog.length;
  btn().click();
  assert(confirmLog.length === confirmsBeforeReturn, "return during transition showed the enable warning");
  assert(JSON.stringify(calls) === "[0]", "return during transition sent " + JSON.stringify(calls));
  apply(state({ bypass: { on: 0, transitioning: 0 }, bypass_write: { status: "confirmed" } }));
  assert(btn().dataset.bypassState === "confirmed", "processed after transition is " + btn().dataset.bypassState);
  assert(btn().classList.contains("off") || btn().textContent === "DSP", "processed label missing");
  assert(eqPlot().dataset.eqMeaning === "effective",
    "processed EQ label is " + eqPlot().dataset.eqMeaning);

  calls.length = 0;
  apply(state({ bypass: { on: 0 } }));
  apply(state({ bypass: { on: 1 } }));
  assert(btn().classList.contains("on"), "external ON did not move the button");
  const beforeExternalClick = confirmLog.length;
  btn().click();
  assert(confirmLog.length === beforeExternalClick, "external ON click warned as an enable");
  assert(JSON.stringify(calls) === "[0]", "external ON click sent " + JSON.stringify(calls));

  apply(state({
    bypass: { on: 0 },
    bypass_write: { status: "pending", pending: 1 },
  }));
  assert(btn().dataset.bypassState === "pending", "pending state is " + btn().dataset.bypassState);
  assert(btn().disabled, "pending stayed clickable");

  apply(state({
    bypass: { on: 0 },
    bypass_write: { status: "rejected", pending: null, error: "bad_arg", error_text: "отклонено" },
  }));
  assert(btn().dataset.bypassState === "rejected", "rejected state is " + btn().dataset.bypassState);
  assert(btn().title.indexOf("отклонено") !== -1, "device error title is " + btn().title);

  apply(state({ bypass: { available: false, on: 0 } }));
  assert(btn().dataset.bypassState === "unavailable", "unavailable state is " + btn().dataset.bypassState);
  assert(btn().disabled, "unavailable stayed enabled");

  apply(state({
    bypass: { on: 0, transitioning: 0 },
    bypass_write: {
      status: "confirmed", pending: null, on: 1, transitioning: 0,
      error: "", error_text: "",
    },
  }));
  assert(btn().classList.contains("on"),
    "confirmed bypass write ahead of BYPASS_STATE, class=" + btn().className);
  calls.length = 0;
  btn().click();
  assert(JSON.stringify(calls) === "[0]",
    "authoritative ON must map next click to OFF, got " + JSON.stringify(calls));

  apply(state({ bypass: { on: 0, available: true } }));
  nextResult = { ok: false, reason: "unauthorized" };
  calls.length = 0;
  confirmAnswer = true;
  btn().click();
  await flush();
  assert(btn().dataset.bypassState === "rejected", "bridge error state is " + btn().dataset.bypassState);
  assert(btn().title.indexOf("unauthorized") !== -1, "bridge error title is " + btn().title);

  if (process.exitCode) process.exit(process.exitCode);
  console.log("OK bypass ui dom");
}

main().catch(function (err) {
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
