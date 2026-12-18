"use strict";

const { bootApp } = require("./pult_d164_meter_display_dom.js");
const { runParamFix2Scenarios } = require("./pult_param_fix2_scenarios.js");

bootApp();

runParamFix2Scenarios({ softFail: false }).then(function () {
  console.log("OK pult param fix2 dom");
}).catch(function (e) {
  console.error("FAIL", e.message);
  process.exit(1);
});