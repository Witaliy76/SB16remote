"use strict";

const { bootApp } = require("./pult_d164_meter_display_dom.js");
const { runParamFix3StaleLiveScenarios } = require("./pult_param_fix3_stale_live_scenarios.js");

bootApp();

runParamFix3StaleLiveScenarios({ softFail: false }).then(function () {
  console.log("OK fix3 stale-live green");
  process.exit(0);
}).catch(function (e) {
  console.error("FAIL", e.message);
  process.exit(1);
});