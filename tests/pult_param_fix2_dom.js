"use strict";

const { bootApp } = require("./pult_d164_meter_display_dom.js");
const { runParamFix2Scenarios, SCENARIO_IDS } = require("./pult_param_fix2_scenarios.js");

bootApp();

runParamFix2Scenarios({ softFail: false }).then(function (results) {
  const fails = results.filter(function (r) { return r.outcome !== "pass"; });
  if (fails.length) {
    console.error("FAIL", fails.map(function (f) { return f.id + ": " + f.detail; }).join("; "));
    process.exit(1);
  }
  console.log("GREEN per-scenario on HEAD:");
  SCENARIO_IDS.forEach(function (id) {
    console.log("  " + id + ": PASS");
  });
  console.log("OK pult param fix2 dom");
  process.exit(0);
}).catch(function (e) {
  console.error("FAIL", e.message);
  process.exit(1);
});