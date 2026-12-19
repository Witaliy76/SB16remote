"use strict";

const { bootApp } = require("./pult_d164_meter_display_dom.js");
const { runParamFix3StaleLiveScenarios, SCENARIO_IDS } = require("./pult_param_fix3_stale_live_scenarios.js");

bootApp();

runParamFix3StaleLiveScenarios({ softFail: false }).then(function (results) {
  const fails = results.filter(function (r) { return r.outcome !== "pass"; });
  if (fails.length) {
    console.error("FAIL", fails.map(function (f) { return f.id + ": " + f.detail; }).join("; "));
    process.exit(1);
  }
  console.log("GREEN FIX3 stale-live on HEAD:");
  SCENARIO_IDS.forEach(function (id) {
    console.log("  " + id + ": PASS");
  });
  console.log("OK fix3 stale-live green");
  process.exit(0);
}).catch(function (e) {
  console.error("FAIL", e.message);
  process.exit(1);
});