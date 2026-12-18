"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const APP = path.join(__dirname, "..", "ui", "app.js");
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

function approx(a, b, eps) {
  return Math.abs(a - b) <= (eps || 1e-4);
}

bootApp();

const ps = window.__pultUi && window.__pultUi.paramScale;
if (!ps) {
  fail("paramScale hooks missing");
  process.exit(1);
}

const p1 = { scale: 1, min: 20, max: 20000, step: 0 };
const lin = { scale: 0, min: -15, max: 15, step: 0.5 };

assert(ps.paramUsesLogScale(p1), "p1_freq uses log scale");
assert(!ps.paramUsesLogScale(lin), "linear scale unchanged");
assert(!ps.paramUsesLogScale({ scale: 1, min: -1, max: 10, step: 1 }), "invalid log bounds fall back");

assert(approx(ps.sliderPositionFromValue(20, p1), 0), "20 Hz -> 0%");
assert(approx(ps.sliderPositionFromValue(20000, p1), 1), "20 kHz -> 100%");
assert(approx(ps.sliderPositionFromValue(200, p1), 1 / 3), "200 Hz -> 33.33%");
assert(approx(ps.sliderPositionFromValue(2000, p1), 2 / 3), "2 kHz -> 66.67%");

assert(approx(ps.valueFromSliderPosition(0, p1), 20), "0% -> 20 Hz");
assert(approx(ps.valueFromSliderPosition(1, p1), 20000), "100% -> 20 kHz");
assert(approx(ps.valueFromSliderPosition(1 / 3, p1), 200, 1), "33.33% -> 200 Hz");

assert(approx(ps.quantizeParamValue(1.23, -6, 6, 0.5), 1.0), "quantize to step");
assert(approx(ps.sliderPositionFromValue(3.0, lin), 3.0), "linear position equals value");

console.log("OK pult param scale dom");