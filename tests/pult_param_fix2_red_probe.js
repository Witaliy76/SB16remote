"use strict";

/** Run mandatory scenarios against base app.js (d921e901) — per-scenario RED record. */

const fs = require("fs");
const path = require("path");
const { execSync } = require("child_process");
const { bootApp } = require("./pult_d164_meter_display_dom.js");
const { runParamFix2Scenarios, SCENARIO_IDS } = require("./pult_param_fix2_scenarios.js");

const tmpApp = path.join(__dirname, "_tmp_d921_app.js");
const repoRoot = path.join(__dirname, "..");
const baseSha = "d921e9011bda1dc7c46ab60287cc36c0727daf1c";

const src = execSync(
  'git -C "' + repoRoot + '" show ' + baseSha + ":ui/app.js",
  { encoding: "utf8" },
);
fs.writeFileSync(tmpApp, src, "utf8");

bootApp(tmpApp);

process.on("unhandledRejection", function () {
  /* d921 sendParam may not catch set_param rejections; scenario records CRASH/FAIL */
});

runParamFix2Scenarios({ softFail: true }).then(function (results) {
  const byId = {};
  results.forEach(function (r) { byId[r.id] = r; });

  let crashCount = 0;
  let failCount = 0;
  let passCount = 0;

  console.log("RED per-scenario on " + baseSha + ":");
  SCENARIO_IDS.forEach(function (id) {
    const r = byId[id];
    if (!r) {
      console.log("  " + id + ": CRASH — scenario did not run");
      crashCount += 1;
      return;
    }
    if (r.outcome === "pass") {
      console.log("  " + id + ": PASS (no bug on base)");
      passCount += 1;
    } else if (r.outcome === "fail") {
      console.log("  " + id + ": FAIL — " + r.detail);
      failCount += 1;
    } else if (r.outcome === "crash") {
      console.log("  " + id + ": CRASH — " + r.detail);
      crashCount += 1;
    } else {
      console.log("  " + id + ": CRASH — unknown outcome");
      crashCount += 1;
    }
  });

  console.log("RED summary: fail=" + failCount + " pass=" + passCount + " crash=" + crashCount);
  if (crashCount > 0) {
    console.error(
      "WARN red probe had " + crashCount + " crash(es) on base (harness/API; see per-scenario lines)",
    );
  }
  if (failCount < 1) {
    console.error("FAIL expected at least one RED fail on base");
    process.exit(1);
  }
  console.log("OK red probe");
}).catch(function (e) {
  console.error("FAIL red probe crashed:", e.message);
  process.exit(2);
}).finally(function () {
  try { fs.unlinkSync(tmpApp); } catch (_e) { /* ignore */ }
});