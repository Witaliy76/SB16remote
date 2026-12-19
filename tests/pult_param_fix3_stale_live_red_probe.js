"use strict";

const fs = require("fs");
const path = require("path");
const { execSync } = require("child_process");
const { bootApp } = require("./pult_d164_meter_display_dom.js");
const { runParamFix3StaleLiveScenarios, SCENARIO_IDS } = require("./pult_param_fix3_stale_live_scenarios.js");

const baseSha = "b99a4796541b361eb1df4be96695c69a4fd726a6";
const repoRoot = path.join(__dirname, "..");
const tmpApp = path.join(__dirname, "_tmp_b99a_app.js");

const src = execSync(
  'git -C "' + repoRoot + '" show ' + baseSha + ":ui/app.js",
  { encoding: "utf8" },
);
fs.writeFileSync(tmpApp, src, "utf8");
bootApp(tmpApp);

runParamFix3StaleLiveScenarios({ softFail: true }).then(function (results) {
  console.log("FIX3 stale-live RED on " + baseSha + ":");
  results.forEach(function (r) {
    if (r.outcome === "pass") {
      console.log("  " + r.id + ": PASS (unexpected on base)");
    } else {
      console.log("  " + r.id + ": FAIL — " + r.detail);
    }
  });
  const failed = results.filter(function (r) { return r.outcome === "fail"; });
  if (!failed.length) {
    console.error("FAIL expected RED failure on base");
    process.exit(1);
  }
  console.log("OK fix3 stale-live red probe");
}).finally(function () {
  try { fs.unlinkSync(tmpApp); } catch (_e) { /* ignore */ }
});