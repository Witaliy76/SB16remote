"use strict";

/** Run scenarios against base app.js (d921e901) — must report failures (RED). */

const fs = require("fs");
const path = require("path");
const { execSync } = require("child_process");
const { bootApp } = require("./pult_d164_meter_display_dom.js");
const { runParamFix2Scenarios } = require("./pult_param_fix2_scenarios.js");

const tmpApp = path.join(__dirname, "_tmp_d921_app.js");
const repoRoot = path.join(__dirname, "..");
const baseSha = "d921e9011bda1dc7c46ab60287cc36c0727daf1c";

const src = execSync(
  'git -C "' + repoRoot + '" show ' + baseSha + ":ui/app.js",
  { encoding: "utf8" },
);
fs.writeFileSync(tmpApp, src, "utf8");

bootApp(tmpApp);

process.on("unhandledRejection", function () { /* d921 sendParam may not catch API errors */ });

runParamFix2Scenarios({ softFail: true, skipApiException: true }).then(function (failures) {
  const n = failures.length;
  console.log("RED probe failures on " + baseSha + ": " + n);
  failures.forEach(function (f, i) {
    console.log("  " + (i + 1) + ". " + f);
  });
  if (n < 4) {
    console.error("FAIL expected at least 4 RED failures on base, got " + n);
    process.exit(1);
  }
  console.log("OK red probe");
}).catch(function (e) {
  console.error("FAIL red probe crashed:", e.message);
  process.exit(1);
}).finally(function () {
  try { fs.unlinkSync(tmpApp); } catch (_e) { /* ignore */ }
});