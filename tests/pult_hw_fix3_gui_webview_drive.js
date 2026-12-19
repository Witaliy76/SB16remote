/** HW-FIX-3 GUI drive helpers (evaluated in WebView2). Return {ok, ...}. */

function __hwFix3ReadPval(pid) {
  var row = document.querySelector('.prow[data-id="' + pid + '"]');
  if (!row) return "";
  var p = row.querySelector(".pval");
  return p ? p.textContent : "";
}

function __hwFix3SetGainViaGui(pid, value) {
  var ui = window.__pultUi;
  var row = document.querySelector('.prow.eq-gain-row[data-id="' + pid + '"]');
  if (!ui || !row) return { ok: false, reason: "no_gain_row" };
  var inp = row.querySelector('input[type="range"]');
  if (!inp) return { ok: false, reason: "no_slider" };
  var meta = {
    min: parseFloat(row.dataset.min),
    max: parseFloat(row.dataset.max),
    step: parseFloat(row.dataset.step),
    scale: parseInt(row.dataset.scale, 10) || 0,
  };
  var pos = ui.paramScale.sliderPositionFromValue(Number(value), meta);
  inp.value = String(pos);
  inp.dispatchEvent(new Event("input", { bubbles: true }));
  return { ok: true, pid: pid, value: value, pos: pos };
}

function __hwFix3SetFreqViaGui(pid, hz) {
  var ui = window.__pultUi;
  var row = document.querySelector('.eq-detail-body .prow[data-id="' + pid + '"]')
    || document.querySelector('.prow[data-id="' + pid + '"]');
  if (!ui || !row) return { ok: false, reason: "no_freq_row" };
  var inp = row.querySelector('input[type="range"]');
  if (!inp) return { ok: false, reason: "no_slider" };
  var meta = {
    min: parseFloat(row.dataset.min),
    max: parseFloat(row.dataset.max),
    step: parseFloat(row.dataset.step),
    scale: parseInt(row.dataset.scale, 10) || 0,
  };
  var pos = ui.paramScale.sliderPositionFromValue(Number(hz), meta);
  inp.value = String(pos);
  inp.dispatchEvent(new Event("input", { bubbles: true }));
  return { ok: true, pid: pid, hz: hz };
}

function __hwFix3ClickBool(pid) {
  var chip = document.querySelector('.prow[data-id="' + pid + '"] .pchip');
  if (!chip) return { ok: false, reason: "no_chip" };
  chip.click();
  return { ok: true, pid: pid };
}