"use strict";

/**
 * Deterministic DOM regression for block toggles.
 * Loads the real ui/app.js (not a copy) and drives renderModel + applyState.
 * node --check is not this test.
 */

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const APP = path.join(__dirname, "..", "ui", "app.js");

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
  get innerHTML() {
    return "";
  }
  get options() {
    return this.children.filter(function (c) { return c.tagName === "OPTION"; });
  }
  setAttribute(name, value) {
    this._attr[name] = String(value);
  }
  addEventListener(type, fn) {
    (this._listeners[type] || (this._listeners[type] = [])).push(fn);
  }
  removeEventListener(type, fn) {
    const list = this._listeners[type];
    if (!list) return;
    const i = list.indexOf(fn);
    if (i >= 0) list.splice(i, 1);
  }
  closest(selector) {
    for (let node=this; node; node=node.parent) if (matches(node,selector)) return node;
    return null;
  }
  append(...nodes) { for (const node of nodes) this.appendChild(node); }
  prepend(...nodes) { const first = this.children[0] || null; for (const node of nodes) this.insertBefore(node, first); }
  insertBefore(child, next) {
    if (child === next) return child;
    this.appendChild(child);
    const i = next ? this.children.indexOf(next) : -1;
    if (i >= 0) { this.children.pop(); this.children.splice(i, 0, child); }
    return child;
  }
  before(...nodes) { for (const node of nodes) this.parent.insertBefore(node, this); }
  after(...nodes) { const next = this.nextSibling; for (const node of nodes) this.parent.insertBefore(node, next); }
  get nextSibling() { return this.parent ? this.parent.children[this.parent.children.indexOf(this) + 1] || null : null; }
  get firstChild() { return this.children[0] || null; }
  get parentNode() { return this.parent; }
  getContext() { return new Proxy({}, { get: function (o, k) { return k in o ? o[k] : function () { return { addColorStop() {} }; }; }, set: function (o, k, v) { o[k] = v; return true; } }); }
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
  remove() {
    if (this.parent) this.parent.removeChild(this);
  }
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
}

function matches(el, sel) {
  if (!sel || sel.indexOf(":scope") !== -1) return false;
  const chunks = sel.split(",").map(function (s) { return s.trim(); });
  return chunks.some(function (one) { return matchOne(el, one); });
}

function matchOne(el, sel) {
  if (!sel) return false;
  if (sel.charAt(0) === "#") return el.id === sel.slice(1);
  let rest = sel;
  const tag = (rest.match(/^[A-Za-z][A-Za-z0-9]*/) || [""])[0];
  if (tag && el.tagName !== tag.toUpperCase()) return false;
  rest = rest.slice(tag.length);
  const classes = [];
  let attr = "";
  while (rest.length) {
    if (rest.charAt(0) === ".") {
      const m = rest.match(/^\.([A-Za-z0-9_-]+)/);
      if (!m) return false;
      classes.push(m[1]);
      rest = rest.slice(m[0].length);
    } else if (rest.charAt(0) === "[") {
      const m = rest.match(/^\[data-([A-Za-z0-9_-]+)(?:=["']?([^"'\]]*)["']?)?\]/);
      if (!m) return false;
      if (m[2] !== undefined && String(el.dataset[m[1]]) !== m[2]) return false;
      attr = m[1];
      rest = rest.slice(m[0].length);
    } else {
      return false;
    }
  }
  for (let i = 0; i < classes.length; i++) {
    if (!el.classList.contains(classes[i])) return false;
  }
  if (attr && (el.dataset[attr] === undefined || el.dataset[attr] === "")) return false;
  return !!tag || classes.length > 0 || !!attr;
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
  removeEventListener: function () {},
  dispatchEvent: function () {},
  createTextNode: function (s) { const e = new El("text"); e.textContent = s; return e; },
};

function listen() {}
global.addEventListener = listen;
global.removeEventListener = listen;
global.window = global;
global.document = document;
global.HTMLElement = El;

require("./ui_languages.js")(global, (src, opt) => vm.runInThisContext(src, opt));
vm.runInThisContext(fs.readFileSync(APP, "utf8"), { filename: APP });

if (!global.__pultUi || typeof global.__pultUi.renderModel !== "function") {
  fail("window.__pultUi.renderModel missing");
  process.exit(1);
}

const column = function (name, title) {
  return {
    slot: name === "tone" ? 0 : 1,
    slot_name: name,
    title: title,
    known: true,
    params: [{
      id: name + ".gain",
      name: "Gain",
      has_label: true,
      advanced: false,
      value: 0,
      text: "0",
      type: 0,
      min: -15,
      max: 15,
      step: 0.1,
      read_only: false,
    }],
    expected: [],
    advanced_count: 0,
    read_only: false,
  };
};

global.__pultUi.renderModel({
  epoch: 4,
  proto: 1,
  layout_fp: 1,
  param_count: 2,
  slot_count: 2,
  read_only: false,
  columns: [column("tone", "Тембр"), column("agc2", "AGC")],
});

const epochAfterColumns = global.__pultModel && global.__pultModel.epoch;
assert(epochAfterColumns === 4, "columns did not render");
assert(!toneBtn(), "toggle existed before BLOCK_DESC");

function item(over) {
  const base = {
    slot: 0,
    is_block: true,
    present: true,
    enabled: true,
    can_disable: true,
    auto_off: false,
    persisted: true,
    effective: true,
    pending: null,
    status: "live",
    error: "",
    error_text: "",
  };
  const out = {};
  Object.keys(base).forEach(function (k) { out[k] = base[k]; });
  Object.keys(over || {}).forEach(function (k) { out[k] = over[k]; });
  return out;
}

function state(live, link) {
  return {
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
    model: { epoch: 4 },
    link: link || { role: 2, can_write: true },
    block_live: live,
  };
}

function toneBtn() {
  const sections = document.querySelectorAll(".strip-model[data-strip]");
  for (let i = 0; i < sections.length; i++) {
    if (sections[i].dataset.strip === "tone") return sections[i].querySelector(".block-toggle");
  }
  return null;
}

global.__pultUi.applyState(state({
  by_name: {
    tone: item({}),
    agc2: item({ slot: 1, enabled: false, effective: false }),
  },
}));

assert(global.__pultModel.epoch === 4, "BLOCK_DESC bumped the model epoch");
const btn = toneBtn();
assert(!!btn, "BLOCK_DESC after columns did not create a toggle");
assert(btn.textContent === "вкл", "manual enabled should read вкл, got " + btn.textContent);
assert(btn.classList.contains("on"), "confirmed on missing class on");
assert(!btn.disabled, "writable block stayed disabled");
assert(btn.dataset.blockState === "live", "confirmed state is " + btn.dataset.blockState);

const agc = document.querySelectorAll(".strip-model[data-strip]");
let agcBtn = null;
for (let i = 0; i < agc.length; i++) {
  if (agc[i].dataset.strip === "agc2") agcBtn = agc[i].querySelector(".block-toggle");
}
assert(agcBtn && agcBtn.textContent === "выкл", "second column toggle missing");

global.__pultUi.applyState(state({
  by_name: { tone: item({ auto_off: true, effective: false, enabled: true }) },
}));
assert(toneBtn().textContent === "вкл", "AUTO_OFF changed the manual ENABLED label");
assert(toneBtn().classList.contains("auto-off"), "AUTO_OFF is not marked");
assert(!toneBtn().classList.contains("off"), "AUTO_OFF forced the off class");

global.__pultUi.applyState(state({
  by_name: {
    tone: item({
      enabled: false,
      status: "pending",
      pending: 1,
      effective: false,
    }),
  },
}));
assert(toneBtn().dataset.blockState === "pending", "pending looked confirmed");
assert(toneBtn().textContent.indexOf("…") !== -1, "pending label is " + toneBtn().textContent);
assert(toneBtn().classList.contains("pending"), "pending class missing");
assert(!toneBtn().classList.contains("on"), "pending used the confirmed on style");

global.__pultUi.applyState(state({
  by_name: {
    tone: item({
      enabled: true,
      status: "rejected",
      pending: null,
      error: "bad_arg",
      error_text: "отклонено",
    }),
  },
}));
assert(toneBtn().dataset.blockState === "rejected", "rejection not surfaced");
assert(toneBtn().title === "отклонено", "rejection title is " + toneBtn().title);
assert(toneBtn().textContent === "вкл", "rejection replaced the confirmed label");

global.__pultUi.applyState(state({
  by_name: { tone: item({ can_disable: false, enabled: true }) },
}));
assert(toneBtn().disabled, "mandatory block stayed operable");
assert(toneBtn().dataset.blockState === "mandatory", "mandatory state is " + toneBtn().dataset.blockState);

global.__pultUi.applyState(state({
  by_name: { tone: item({ present: false, enabled: false, effective: false }) },
}));
assert(toneBtn().dataset.blockState === "absent", "absent state is " + toneBtn().dataset.blockState);
assert(toneBtn().textContent === "нет", "absent label is " + toneBtn().textContent);
assert(toneBtn().disabled, "absent block stayed operable");

global.__pultUi.applyState(state(
  { by_name: { tone: item({}) } },
  { role: 1, can_write: false },
));
assert(toneBtn().disabled, "observer toggle stayed enabled");
assert(toneBtn().dataset.blockState === "unavailable", "auth failure state is " + toneBtn().dataset.blockState);

global.__pultUi.applyState(state(null));
assert(toneBtn().disabled, "missing catalog left the toggle operable");
assert(toneBtn().dataset.blockState === "unavailable", "catalog loss state is " + toneBtn().dataset.blockState);

if (process.exitCode) process.exit(process.exitCode);
console.log("OK block ui dom");
