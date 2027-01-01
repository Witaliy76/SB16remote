"use strict";

/**
 * D-164: widget meters must update visible DOM after renderModel / reconnect.
 * Loads the real ui/app.js (not a copy).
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
  get firstElementChild() {
    return this.children[0] || null;
  }
  get lastElementChild() {
    return this.children.length ? this.children[this.children.length - 1] : null;
  }
  setAttribute(name, value) {
    this._attr[name] = String(value);
    const m = /^data-(.+)$/.exec(name);
    if (m) {
      this.dataset[m[1].replace(/-([a-z])/g, function (_a, c) { return c.toUpperCase(); })] = String(value);
    }
  }
  getAttribute(name) { return this._attr[name]; }
  addEventListener(type, fn) {
    if (!this._listeners[type]) this._listeners[type] = [];
    this._listeners[type].push(fn);
  }
  removeEventListener() {}
  click() {
    const fns = this._listeners.click || [];
    for (let i = 0; i < fns.length; i++) {
      fns[i]({ preventDefault: function () {}, key: "Enter" });
    }
  }
  blur() {
    const fns = this._listeners.blur || [];
    for (let i = 0; i < fns.length; i++) fns[i]({});
  }
  focus() {
    const fns = this._listeners.focus || [];
    for (let i = 0; i < fns.length; i++) fns[i]({});
  }
  dispatchEvent(ev) {
    const t = ev && ev.type ? ev.type : "event";
    const fns = this._listeners[t] || [];
    for (let i = 0; i < fns.length; i++) fns[i](ev || { preventDefault: function () {} });
    return true;
  }
  get parentNode() { return this.parent; }
  get parentElement() { return this.parent; }
  get childElementCount() { return this.children.length; }
  get options() { return this._options || this.children; }
  set options(v) { this._options=v; }
  cloneNode(deep) {
    const copy = new El(this.tagName);
    copy.className = this.className;
    copy.dataset = {...this.dataset};
    copy._text = this._text;
    if (deep) for (const child of this.children) copy.appendChild(child.cloneNode(true));
    return copy;
  }
  removeAttribute(name) {
    delete this._attr[name];
    if (name.startsWith("data-")) delete this.dataset[name.slice(5)];
  }
  append(...nodes) {
    for (const node of nodes) this.appendChild(typeof node==="string" ? Object.assign(new El("text"),{textContent:node}) : node);
  }
  prepend(node) { this.insertBefore(node,this.children[0]); }
  before(node) { this.parent.insertBefore(node,this); }
  after(node) { this.parent.insertBefore(node,this.nextSibling); }
  matches(sel) { return matches(this,sel); }
  getContext() { return new Proxy({}, { get: (o, k) => k in o ? o[k] : () => ({ addColorStop() {}, width: 0 }), set: (o, k, v) => { o[k] = v; return true; } }); }
  getBoundingClientRect() { return { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 }; }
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
  get nextSibling() {
    if (!this.parent) return null;
    const idx = this.parent.children.indexOf(this);
    return idx >= 0 && idx < this.parent.children.length - 1
      ? this.parent.children[idx + 1] : null;
  }
  insertBefore(newChild, refChild) {
    if (newChild.parent && newChild.parent.removeChild) newChild.parent.removeChild(newChild);
    if (!refChild) {
      this.appendChild(newChild);
      return newChild;
    }
    const idx = this.children.indexOf(refChild);
    if (idx < 0) {
      this.appendChild(newChild);
      return newChild;
    }
    newChild.parent = this;
    this.children.splice(idx, 0, newChild);
    return newChild;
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
  closest(sel) {
    let el = this;
    while (el) {
      if (matches(el, sel)) return el;
      el = el.parent;
    }
    return null;
  }
  contains(child) {
    if (child === this) return true;
  let hit = false;
    walk(this, function (el) {
      if (el === child) hit = true;
    });
    return hit;
  }
}

function matches(el, sel) {
  if (!sel) return false;
  const chunks = sel.split(",").map(function (s) { return s.trim(); });
  return chunks.some(function (one) { return matchSelector(el, one); });
}

function matchSelector(el, sel) {
  const parts = sel.trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return false;
  if (!matchOne(el, parts[parts.length - 1])) return false;
  if (parts.length === 1) return true;
  const ancestorSel = parts.slice(0, -1).join(" ");
  let anc = el.parent;
  while (anc) {
    if (matches(anc, ancestorSel)) return true;
    anc = anc.parent;
  }
  return false;
}

function matchOne(el, sel) {
  if (!sel || sel.indexOf(":scope") !== -1) return false;
  let rest = sel;
  const notM = rest.match(/:not\(\.([A-Za-z0-9_-]+)\)/);
  if (notM) {
    if (el.classList.contains(notM[1])) return false;
    rest = rest.replace(/:not\(\.[^)]+\)/g, "");
  }
  let tag = "";
  if (/^[A-Za-z]/.test(rest)) {
    const m = rest.match(/^([A-Za-z0-9-]+)/);
    if (!m) return false;
    tag = m[1].toUpperCase();
    rest = rest.slice(m[0].length);
  }
  const classes = [];
  while (rest.length) {
    if (rest.charAt(0) === ".") {
      const m = rest.match(/^\.([A-Za-z0-9_-]+)/);
      if (!m) return false;
      classes.push(m[1]);
      rest = rest.slice(m[0].length);
    } else if (rest.charAt(0) === "#") {
      if (el.id !== rest.slice(1)) return false;
      rest = "";
    } else if (rest.charAt(0) === "[") {
      const typeEq = rest.match(/^\[type=([A-Za-z0-9_-]+)\]/);
      if (typeEq) {
        if (String(el.type).toLowerCase() !== typeEq[1].toLowerCase()) return false;
        rest = rest.slice(typeEq[0].length);
      } else {
      const eq = rest.match(/^\[data-([A-Za-z0-9_-]+)=["']([^"']*)["']\]/);
      const bare = rest.match(/^\[data-([A-Za-z0-9_-]+)\]/);
      if (eq) {
        const camel = eq[1].replace(/-([a-z])/g, function (_a, c) { return c.toUpperCase(); });
        if (String(el.dataset[camel]) !== eq[2]) return false;
        rest = rest.slice(eq[0].length);
      } else if (bare) {
        const camel = bare[1].replace(/-([a-z])/g, function (_a, c) { return c.toUpperCase(); });
        if (el.dataset[camel] === undefined) return false;
        rest = rest.slice(bare[0].length);
      } else return false;
      }
    } else return false;
  }
  if (tag && el.tagName !== tag) return false;
  for (let i = 0; i < classes.length; i++) {
    if (!el.classList.contains(classes[i])) return false;
  }
  return !!(tag || classes.length || rest === "");
}

function walk(el, fn) {
  fn(el);
  const kids = el.children.slice();
  for (let i = 0; i < kids.length; i++) walk(kids[i], fn);
}

function isConnected(el) {
  let p = el;
  while (p) {
    if (p.id === "strips") return true;
    p = p.parent;
  }
  return false;
}

function agcCol(label) {
  const col = new El("div");
  col.className = "agc-col";
  const read = new El("div");
  read.className = "m-read";
  read.textContent = "—";
  col.appendChild(read);
  const body = new El("div");
  body.className = "agc-body";
  const bar = new El("div");
  bar.className = "bidir-bar";
  body.appendChild(bar);
  col.appendChild(body);
  const lab = new El("div");
  lab.className = "m-lab";
  lab.textContent = label;
  col.appendChild(lab);
  return col;
}

function addStep4aChrome(sec) {
  const head = sec.querySelector(".strip-h");
  const badge = new El("span");
  badge.className = "cpu-badge";
  badge.textContent = "—";
  head.appendChild(badge);
  const tog = new El("label");
  tog.className = "tog unknown";
  head.appendChild(tog);
  const gear = new El("button");
  gear.className = "gear";
  head.appendChild(gear);
  const need = new El("div");
  need.className = "need";
  need.textContent = "stub";
  sec.appendChild(need);
  const chips = new El("div");
  chips.className = "chip-row";
  sec.appendChild(chips);
  const slider = new El("label");
  slider.className = "hslider";
  sec.appendChild(slider);
}

function stripSection(stripKey, extras) {
  const section = new El("section");
  section.className = "strip disabled-block";
  section.dataset.strip = stripKey;
  section.setAttribute("data-strip", stripKey);
  const head = new El("header");
  head.className = "strip-h";
  section.appendChild(head);
  const sep = new El("div");
  sep.className = "strip-sep";
  section.appendChild(sep);
  addStep4aChrome(section);
  if (extras) extras(section);
  return section;
}

const byId = {};
const body = new El("body");

function reg(id, tag) {
  if (byId[id]) return byId[id];
  const el = new El(tag || "div");
  el.id = id;
  body.appendChild(el);
  byId[id] = el;
  return el;
}

function findById(id) {
  let found = null;
  walk(body, function (el) {
    if (el.id === id) found = el;
  });
  return found;
}

function getElementById(id) {
  const hit = findById(id);
  if (hit) return hit;
  return reg(id);
}

reg("consoleSelect", "select").options = [{ value: "all", text: "all" }];
reg("portSelect", "select");

const strips = getElementById("strips");
strips.tagName = "MAIN";
strips.className = "strips";

strips.appendChild(stripSection("eq", function (sec) {
  const curve = new El("div");
  curve.className = "eq-curve";
  const plot = new El("div");
  plot.className = "eq-plot";
  curve.appendChild(plot);
  sec.appendChild(curve);
}));
strips.appendChild(stripSection("agc2", function (sec) {
  const box = new El("div");
  box.id = "agcMeters";
  box.className = "agc-meters";
  box.appendChild(agcCol("НЧ"));
  box.appendChild(agcCol("ВЧ"));
  sec.appendChild(box);
}));
function grCol(n) {
  const col = new El("div");
  col.className = "gr-col";
  const read = new El("div");
  read.className = "m-read";
  read.textContent = "—";
  col.appendChild(read);
  const body = new El("div");
  body.className = "gr-body";
  const bar = new El("div");
  bar.className = "seg-bar empty";
  body.appendChild(bar);
  col.appendChild(body);
  const lab = new El("div");
  lab.className = "m-lab";
  lab.textContent = String(n);
  col.appendChild(lab);
  return col;
}

strips.appendChild(stripSection("mb", function (sec) {
  const box = new El("div");
  box.id = "mbMeters";
  box.className = "mb-meters";
  for (let i = 1; i <= 6; i++) box.appendChild(grCol(i));
  sec.appendChild(box);
}));
strips.appendChild(stripSection("lim", function (sec) {
  const ro = new El("div");
  ro.id = "limReadout";
  ro.className = "lim-readout";
  ro.textContent = "— dB";
  sec.appendChild(ro);
  const bar = new El("div");
  bar.id = "limBar";
  bar.className = "seg-bar lim-bar";
  sec.appendChild(bar);
  const clip = new El("div");
  clip.id = "clipBox";
  clip.className = "clip-box";
  clip.textContent = "Клип: —";
  sec.appendChild(clip);
}));
strips.appendChild(stripSection("out", function (sec) {
  const peakL = new El("div");
  peakL.id = "peakL";
  sec.appendChild(peakL);
  const peakR = new El("div");
  peakR.id = "peakR";
  sec.appendChild(peakR);
  const rmsL = new El("div");
  rmsL.id = "rmsL";
  sec.appendChild(rmsL);
  const rmsR = new El("div");
  rmsR.id = "rmsR";
  sec.appendChild(rmsR);
}));

const document = {
  body: body,
  documentElement: Object.assign(new El("html"), { lang: "ru" }),
  activeElement: null,
  getElementById: getElementById,
  createComment: function () { return new El("comment"); },
  createElementNS: function (_,tag) { return new El(tag); },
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

const global = globalThis;
function listen() {}
global.addEventListener = listen;
global.removeEventListener = listen;
global.window = global;
global.document = document;
global.HTMLElement = El;

function bootApp(appPath) {
  const p = appPath || process.env.PULT_APP_JS || APP;
  require("./ui_languages.js")(global, (src, opt) => vm.runInThisContext(src, opt));
  vm.runInThisContext(fs.readFileSync(p, "utf8"), { filename: p });
}

module.exports = { bootApp };

if (require.main !== module) {
  /* loaded as harness */
} else {

bootApp();

const ui = window.__pultUi;
if (!ui || typeof ui.renderModel !== "function" || typeof ui.applyMeters !== "function"
    || typeof ui.applyModelSummary !== "function") {
  fail("window.__pultUi hooks missing (renderModel / applyMeters / applyModelSummary)");
  process.exit(1);
}

function column(name) {
  return {
    slot: 1,
    slot_name: name,
    title: name,
    known: true,
    params: [{
      id: name + ".x",
      name: "X",
      has_label: true,
      advanced: false,
      value: 0,
      text: "0",
      type: 0,
      min: 0,
      max: 1,
      step: 0.1,
      read_only: false,
    }],
    expected: [],
    advanced_count: 0,
    read_only: false,
    block: { can_disable: true, enabled: true },
  };
}

const chain = ["tone", "agc2", "multiband", "limiter", "out"].map(column);

function model(epoch) {
  return {
    epoch: epoch,
    proto: 1,
    layout_fp: 1,
    param_count: 5,
    slot_count: 5,
    read_only: false,
    columns: chain,
  };
}

function sampleMeters() {
  return {
    out_peak_db: [-6, -8],
    out_rms_db: [-12, -14],
    widgets: {
      agc2: { gain_low_db: 2.5, gain_high_db: -1.0, gain_s_low_db: 0.5, gain_s_high_db: 0.25 },
      multiband: {
        active_bands: 3,
        bands: [
          { gr_db: -4.0, in_db: -10, out_db: -14, neutral: false },
          { gr_db: -3.0, in_db: -9, out_db: -12, neutral: false },
          { gr_db: -2.0, in_db: -8, out_db: -10, neutral: false },
          { gr_db: 0, in_db: -120, out_db: -120, neutral: true },
          { gr_db: 0, in_db: -120, out_db: -120, neutral: true },
          { gr_db: 0, in_db: -120, out_db: -120, neutral: true },
        ],
      },
      limiter: { gr_db: -5.5, clips_total: 42 },
    },
  };
}

function stripWith(name) {
  let sec = null;
  walk(body, function (el) {
    if (el.dataset && el.dataset.strip === name) sec = el;
  });
  return sec;
}

function visibleAgcRead() {
  const read = stripWith("agc2") && stripWith("agc2").querySelector(".m-read");
  return read ? read.textContent : null;
}

function visibleMbRead() {
  const sec = stripWith("multiband");
  if (!sec) return null;
  const cols = sec.querySelectorAll(".gr-col");
  if (!cols.length) return null;
  const read = cols[0].querySelector(".m-read");
  return read ? read.textContent : null;
}

function visibleLimRead() {
  const sec = stripWith("limiter");
  const ro = sec && sec.querySelector(".lim-readout");
  return ro ? ro.textContent : null;
}

function assertWidgetsLive() {
  assert(isConnected(document.getElementById("agcMeters")), "agcMeters must stay in #strips");
  assert(isConnected(document.getElementById("mbMeters")), "mbMeters must stay in #strips");
  assert(isConnected(document.getElementById("limReadout")), "limiter readout must stay in #strips");
  const agcSec = stripWith("agc2");
  const mbSec = stripWith("multiband");
  const limSec = stripWith("limiter");
  assert(agcSec && agcSec.querySelector(".agc-meters"), "AGC2 keeps bespoke meters");
  assert(mbSec && mbSec.querySelector(".mb-meters"), "multiband keeps bespoke meters");
  assert(limSec && limSec.querySelector(".lim-readout"), "limiter keeps bespoke meters");
}

function assertNoNeutralStubsInModel() {
  ["agc2", "multiband", "limiter", "tone"].forEach(function (name) {
    const sec = stripWith(name);
    if (!sec) return;
    assert(sec.querySelectorAll("label.hslider").length === 0, "no step-4a hslider in " + name);
    assert(sec.querySelectorAll(".chip-row").length === 0, "no chip-row stub in " + name);
    assert(sec.querySelectorAll(".need").length === 0, "no need stub in " + name);
  });
}

function neutralSectionsHaveStubs() {
  let eq = null;
  walk(body, function (el) {
    if (el.dataset && el.dataset.strip === "eq") eq = el;
  });
  assert(eq && eq.querySelectorAll("label.hslider").length > 0, "neutral eq regains hslider stub");
}

ui.renderModel(model(1));
assertWidgetsLive();
assertNoNeutralStubsInModel();
const toneSec = stripWith("tone");
assert(toneSec && toneSec.querySelector(".eq-plot"), "EQ curve widget preserved on tone column");
assert(stripWith("tone").querySelectorAll(".adv-toggle").length <= 1, "single Advanced toggle on tone");

ui.applyMeters(sampleMeters());
assert(visibleAgcRead() === "+2.5 dB", "visible AGC low readout did not update");
assert(visibleMbRead() === "-4.0", "visible multiband GR readout did not update");
assert(visibleLimRead() === "-5.5 dB", "visible limiter readout did not update");
assert(document.getElementById("clipBox").textContent === "Клип: 42", "clip counter on live node");

ui.applyMeters(null);
assert(visibleMbRead().indexOf("—") >= 0, "applyMeters(null) must clear multiband (not stale -4.0)");
assert(visibleAgcRead().indexOf("—") >= 0, "applyMeters(null) must clear AGC");
assert(visibleLimRead().indexOf("—") >= 0, "applyMeters(null) must clear limiter");

ui.applyMeters(sampleMeters());
ui.applyMeters({ out_peak_db: [-6, -8], widgets: { agc2: sampleMeters().widgets.agc2, limiter: sampleMeters().widgets.limiter } });
assert(visibleMbRead().indexOf("—") >= 0, "missing multiband block must blank widget");

ui.applyMeters({
  out_peak_db: [-6, -8],
  widgets: {
    agc2: { gain_low_db: 0, gain_high_db: 0, gain_s_low_db: 0, gain_s_high_db: 0 },
    multiband: {
      active_bands: 1,
      bands: [
        { gr_db: 0, in_db: -10, out_db: -10, neutral: false },
        { gr_db: 0, in_db: -120, out_db: -120, neutral: true },
        { gr_db: 0, in_db: -120, out_db: -120, neutral: true },
        { gr_db: 0, in_db: -120, out_db: -120, neutral: true },
        { gr_db: 0, in_db: -120, out_db: -120, neutral: true },
        { gr_db: 0, in_db: -120, out_db: -120, neutral: true },
      ],
    },
    limiter: { gr_db: 0, clips_total: 0 },
  },
});
assert(visibleMbRead() === "0.0", "real zero multiband GR must not become em dash");
assert(visibleLimRead().indexOf("0.0") >= 0, "real zero limiter GR must show 0.0");

for (let epoch = 2; epoch <= 5; epoch++) {
  ui.renderModel(model(epoch));
  assertWidgetsLive();
  assertNoNeutralStubsInModel();
  ui.applyMeters(sampleMeters());
  assert(visibleMbRead() === "-4.0", "multiband updates after consecutive rebuild epoch " + epoch);
}

if (typeof ui.applyWidgetMeters === "function") {
  ui.applyMeters(sampleMeters());
  ui.applyWidgetMeters(null);
  assert(visibleMbRead().indexOf("—") >= 0, "widget blank path must clear multiband");
}

ui.applyModelSummary(null);
assert(findById("agcMeters") && isConnected(findById("agcMeters")), "neutral restore keeps meter nodes");
neutralSectionsHaveStubs();

(function testRestoreChromeParents() {
  const eq = stripWith("eq");
  assert(eq && eq.classList.contains("disabled-block"), "neutral eq regains disabled-block");
  const head = eq.querySelector(".strip-h");
  assert(head && head.querySelector(".tog"), "strip header toggle restored in .strip-h");
  assert(eq.querySelector(".chip-row"), "chip-row restored as direct column child");
})();

async function runPollMetersTest() {
  if (typeof ui.pollMeters !== "function") {
    fail("pollMeters must be exported on __pultUi");
    return;
  }
  ui.renderModel(model(7));
  ui.applyMeters(sampleMeters());
  assert(visibleMbRead() === "-4.0", "precondition for pollMeters test");
  let metersReply = null;
  global.pywebview = global.pywebview || {};
  global.pywebview.api = global.pywebview.api || {};
  global.pywebview.api.get_meters = function () { return Promise.resolve(metersReply); };
  metersReply = null;
  await ui.pollMeters();
  assert(visibleMbRead().indexOf("—") >= 0, "pollMeters(null get_meters) clears widgets via applyMeters");
  assert(visibleAgcRead().indexOf("—") >= 0, "pollMeters clears AGC widgets");
  metersReply = sampleMeters();
  await ui.pollMeters();
  assert(visibleMbRead() === "-4.0", "pollMeters repaints after non-null get_meters");
  global.pywebview.api.get_meters = function () { return Promise.reject(new Error("net")); };
  await ui.pollMeters();
  assert(visibleMbRead().indexOf("—") >= 0, "pollMeters exception must applyMeters(null)");
}

runPollMetersTest().then(function () {
  ui.renderModel(model(8));
  assertWidgetsLive();
  ui.applyMeters(sampleMeters());
  assert(visibleAgcRead() === "+2.5 dB", "meters after disconnect/reconnect cycle");
  console.log("OK d164 meter display dom");
  process.exit(0);
}).catch(function (e) {
  fail(String(e));
  process.exit(1);
});

}