"use strict";

/* ui/index.html loads i18n.js before app.js; the DOM tests must do the same.
 * const at the top of i18n.js belongs to an IIFE, so a second load is harmless,
 * but the catalogs would be lost: load it once per context. */
const fs = require("fs");
const path = require("path");

const I18N = path.join(__dirname, "..", "ui", "i18n.js");

module.exports = function loadLanguages(target, run) {
  if (!target.languages) run(fs.readFileSync(I18N, "utf8"), { filename: I18N });
};
