/* SB16 Pult UI — local only. Driven by get_state() / get_meters() polling. */

(function () {
  "use strict";
  const localText = languages.translate;

  // Must match meter_scale.METER_MARKS_DB (piecewise-linear, equal label spacing).
  const METER_MARKS_DB = [0, -3, -6, -9, -12, -15, -18, -24, -30, -36, -42, -48];
  const STATE_MS = 250;
  /** Match bridge._PARAM_ERROR_TEXT for immediate UI refuse when state lags. */
  const PARAM_REASON_TEXT = {
    busy: "модуль занят",
    bad_arg: "отклонено",
    unauthorized: "нет права",
    conflict: "конфликт",
    rate_limited: "слишком часто",
    stale_layout: "модель устарела",
    stale_epoch: "модель устарела",
    stale_session: "сессия устарела",
    stale_boot: "модуль перезагрузился",
    read_only: "только чтение",
    hidden: "скрытый параметр",
    service: "служебный параметр",
    timeout: "нет ответа",
    unconfirmed: "нет подтверждения",
    ambiguous: "уточнение",
    not_sent: "не отправлено",
    unknown: "нет в модели",
    offline: "нет связи",
    failed: "ошибка модуля",
    unsupported: "не поддерживается",
    exception: "ошибка вызова",
    no_model: "нет модели",
  };
  const METERS_MS = 40; // ~25 Hz
  const DEVICE_PRESETS_MS = 1000;
  const LOG_DOM_KEEP = 2000;
  const LOG_H_MIN = 100;
  const LOG_MAIN_RESERVE = 360; // strips + volume usable at ~700px window

  /** Active slider/select/chip; pointer-down only — not focus. */
  let paramGesture = null;
  let paramGestureToken = 0;
  /** Latest user intent per param id (preview + generation from bridge). */
  const paramLocalById = {};

  const els = {
    demoBadge: document.getElementById("demoBadge"),
    demoPanel: document.getElementById("demoPanel"),
    portSelect: document.getElementById("portSelect"),
    btnRefresh: document.getElementById("btnRefreshPorts"),
    connStatus: document.getElementById("connStatus"),
    connLabel: document.getElementById("connLabel"),
    fwLabel: document.getElementById("fwLabel"),
    dspLoadBadge: document.getElementById("dspLoadBadge"),
    fmtBadge: document.getElementById("fmtBadge"),
    outScale: document.getElementById("outScale"),
    barsL: document.getElementById("barsL"),
    barsR: document.getElementById("barsR"),
    peakL: document.getElementById("peakL"),
    peakR: document.getElementById("peakR"),
    rmsL: document.getElementById("rmsL"),
    rmsR: document.getElementById("rmsR"),
  agcMeters: document.getElementById("agcMeters"),
  mbMeters: document.getElementById("mbMeters"),
  limReadout: document.getElementById("limReadout"),
  limBar: document.getElementById("limBar"),
  clipBox: document.getElementById("clipBox"),
  lufsBox: document.getElementById("lufsBox"),
  lufsM: document.getElementById("lufsM"),
  lufsS: document.getElementById("lufsS"),
  lufsStation: document.getElementById("lufsStation"),
    volReadout: document.getElementById("volReadout"),
    volHint: document.getElementById("volHint"),
    volBlock: document.getElementById("volBlock"),
    volFader: document.getElementById("volFader"),
    volPlus: document.getElementById("volPlus"),
    volMinus: document.getElementById("volMinus"),
    volMute: document.getElementById("volMute"),
    balRow: document.getElementById("balRow"),
    balSlider: document.getElementById("balSlider"),
    balReadout: document.getElementById("balReadout"),
    logDrawer: document.getElementById("logDrawer"),
    logToggle: document.getElementById("logToggle"),
    logChevron: document.getElementById("logChevron"),
    logBody: document.getElementById("logBody"),
    logTitle: document.getElementById("logTitle"),
    logPreview: document.getElementById("logPreview"),
    logResize: document.getElementById("logResize"),
    logCatToggles: document.getElementById("logCatToggles"),
    logConsoleMode: document.getElementById("logConsoleMode"),
    logConsoleModeWrap: document.getElementById("logConsoleModeWrap"),
    logConsoleHidden: document.getElementById("logConsoleHidden"),
    logConsoleNow: document.getElementById("logConsoleNow"),
    logLevel: document.getElementById("logLevel"),
    logSearch: document.getElementById("logSearch"),
    logPause: document.getElementById("logPause"),
    logPausedCount: document.getElementById("logPausedCount"),
    logEvicted: document.getElementById("logEvicted"),
    logClear: document.getElementById("logClear"),
    consoleSelect: document.getElementById("consoleSelect"),
    consoleConnect: document.getElementById("consoleConnect"),
    consoleDisconnect: document.getElementById("consoleDisconnect"),
    consoleStatus: document.getElementById("consoleStatus"),
    consoleModal: document.getElementById("consoleModal"),
    consoleModalOk: document.getElementById("consoleModalOk"),
    consoleModalCancel: document.getElementById("consoleModalCancel"),
    strips: document.getElementById("strips"),
    devicePresetsPanel: document.getElementById("devicePresetsPanel"),
    devicePresetsGate: document.getElementById("devicePresetsGate"),
    btnDevicePresetRefresh: document.getElementById("btnDevicePresetRefresh"),
    devicePresetSelect: document.getElementById("devicePresetSelect"),
    btnDevicePresetApply: document.getElementById("btnDevicePresetApply"),
    devicePresetPreview: document.getElementById("devicePresetPreview"),
    devicePresetStatus: document.getElementById("devicePresetStatus"),
    presetApplyModal: document.getElementById("presetApplyModal"),
    presetApplyModalText: document.getElementById("presetApplyModalText"),
    presetApplyModalOk: document.getElementById("presetApplyModalOk"),
    presetApplyModalCancel: document.getElementById("presetApplyModalCancel"),
  };

  let lastState = null;
  const about = document.getElementById("aboutDialog");
  const aboutButton = document.getElementById("studioAbout");
  if (about && aboutButton) {
    aboutButton.onclick = () => {
      refreshAbout();
      about.showModal();
    };
    about.addEventListener("keydown",event=>event.stopPropagation());
  }
  function refreshAbout() {
    const st = lastState;
    const value = st?.demo ? localText("Демомодель") : st?.connected ? st.firmware || localText("Нет данных") : localText("Нет подключения");
    const field = document.getElementById("aboutFirmware");
    if (field && field.textContent!==value) field.textContent=value;
  }
  let lastLogSeq = 0;
  let portsSig = null;
  let logFollow = true;
  let logPaused = false;
  let logPausedArrived = 0;
  let logPausedOverflow = 0;
  let logPausedQueue = [];
  let logPending = [];
  let logDomCount = 0;
  let logEvicted = 0;
  // Lines lost inside Python before this client fetched them (bridge log_meta.missed).
  let logMissed = 0;
  let logGeneration = 0;
  let logTitleText = "";
  let logHeightPx = 220;
  let logSettingsReady = false;
  const LOG_CATS = ["action", "link", "sound", "module", "console"];
  const LOG_CONSOLE_IMPORTANT_KINDS = { event: 1, settings: 1, problem: 1 };
  let logCatsOn = { action: true, link: true, sound: true, module: true, console: true };
  let logConsoleMode = "important";
  let volGesture = false;
  let balGesture = false;
  // Console selector state mirrored from the bridge.
  let consoleSig = null;
  let consoleChoice = "off";
  let consolePort = "";
  let consoleModalResolve = null;
  // pywebview 6.2.1 js_bridge_call runs each API call on its own Thread
  // (webview/util.py ~247–336) — serialize volume TX and ignore stale results.
  let actionSeq = 0;
  let volChain = Promise.resolve();

  function dbToMeterPct(db) {
    if (db === null || db === undefined || Number.isNaN(db)) return 0;
    const marks = METER_MARKS_DB;
    if (db >= marks[0]) return 100;
    if (db <= marks[marks.length - 1]) return 0;
    const n = marks.length - 1;
    for (let i = 0; i < n; i++) {
      const hi = marks[i];
      const lo = marks[i + 1];
      if (db <= hi && db >= lo) {
        const t = hi === lo ? 0 : (hi - db) / (hi - lo);
        const topFrac = (i + t) / n;
        return (1 - topFrac) * 100;
      }
    }
    return 0;
  }

  function buildScale() {
    els.outScale.innerHTML = "";
    const n = METER_MARKS_DB.length - 1;
    METER_MARKS_DB.forEach(function (db, i) {
      const span = document.createElement("span");
      span.textContent = String(db);
      span.style.top = (i / n) * 100 + "%";
      span.dataset.db = String(db);
      els.outScale.appendChild(span);
    });
  }
  buildScale();

  /** Measure label centers vs bar-fill tops for the given dB marks (DOM px). */
  window.__pult_measure_scale = function () {
    const bars = els.barsL;
    const scale = els.outScale;
    if (!bars || !scale) return { error: "missing" };
    const barRect = bars.getBoundingClientRect();
    const cs = getComputedStyle(bars);
    const bt = parseFloat(cs.borderTopWidth) || 0;
    const bb = parseFloat(cs.borderBottomWidth) || 0;
    const contentTop = barRect.top + bt;
    const contentH = barRect.height - bt - bb;
    const out = [];
    scale.querySelectorAll("span").forEach(function (span) {
      const db = parseFloat(span.dataset.db);
      const lr = span.getBoundingClientRect();
      const labelCenter = lr.top + lr.height / 2;
      const pct = dbToMeterPct(db);
      const fillTop = contentTop + contentH * (1 - pct / 100);
      out.push({
        db: db,
        labelCenter: labelCenter,
        fillTop: fillTop,
        delta: labelCenter - fillTop,
      });
    });
    return {
      contentTop: contentTop,
      contentH: contentH,
      barOuterH: barRect.height,
      scaleH: scale.getBoundingClientRect().height,
      marks: out,
      maxAbs: out.reduce(function (m, x) { return Math.max(m, Math.abs(x.delta)); }, 0),
    };
  };

  function rectsOverlap(a, b, pad) {
    pad = pad || 0;
    return !(
      a.right <= b.left + pad ||
      a.left >= b.right - pad ||
      a.bottom <= b.top + pad ||
      a.top >= b.bottom - pad
    );
  }

  /** DOM check: no top-bar intersections; no child beyond strip/topbar bounds. */
  window.__pult_layout_check = function () {
    const eps = 1.5;
    const issues = [];
    const viewport = {
      innerWidth: window.innerWidth,
      innerHeight: window.innerHeight,
      devicePixelRatio: window.devicePixelRatio,
    };

    const topbar = document.querySelector(".topbar");
    if (topbar) {
      const tb = topbar.getBoundingClientRect();
      const kids = Array.prototype.filter.call(topbar.children, function (el) {
        if (el.classList && el.classList.contains("tb-sep")) {
          const cs = getComputedStyle(el);
          if (cs.display === "none") return false;
        }
        if (el.classList && el.classList.contains("brand")) {
          // brand may hide text but mark stays
        }
        const r = el.getBoundingClientRect();
        return r.width > 0.5 && r.height > 0.5;
      });
      for (let i = 0; i < kids.length; i++) {
        const ri = kids[i].getBoundingClientRect();
        if (ri.left < tb.left - eps || ri.right > tb.right + eps ||
            ri.top < tb.top - eps || ri.bottom > tb.bottom + eps) {
          issues.push({
            kind: "topbar_clip",
            el: kids[i].id || kids[i].className,
            left: ri.left, right: ri.right, tbLeft: tb.left, tbRight: tb.right,
          });
        }
        for (let j = i + 1; j < kids.length; j++) {
          const rj = kids[j].getBoundingClientRect();
          if (rectsOverlap(ri, rj, 0.5)) {
            issues.push({
              kind: "topbar_overlap",
              a: kids[i].id || kids[i].className,
              b: kids[j].id || kids[j].className,
            });
          }
        }
      }
      // Required visible elements
      ["portSelect", "connStatus", "fmtBadge"].forEach(function (id) {
        const el = document.getElementById(id);
        if (!el) return;
        const r = el.getBoundingClientRect();
        if (r.width < 1 || r.height < 1) {
          issues.push({ kind: "missing_required", id: id });
        }
      });
      const bypass = topbar.querySelector(".btn.bypass");
      if (bypass) {
        const r = bypass.getBoundingClientRect();
        if (r.width < 1 || r.right > tb.right + eps) {
          issues.push({ kind: "bypass_clip", right: r.right, tbRight: tb.right });
        }
      }
    }

    document.querySelectorAll(".strip").forEach(function (strip) {
      const sr = strip.getBoundingClientRect();
      const must = strip.querySelectorAll(".strip-h h2, .cpu-badge, .tog, .gear");
      must.forEach(function (el) {
        const r = el.getBoundingClientRect();
        if (r.width < 0.5 || r.height < 0.5) {
          issues.push({ kind: "header_invisible", strip: strip.dataset.strip, el: el.className || el.tagName });
          return;
        }
        if (r.left < sr.left - eps || r.right > sr.right + eps ||
            r.top < sr.top - eps || r.bottom > sr.bottom + eps) {
          issues.push({
            kind: "strip_clip",
            strip: strip.dataset.strip,
            el: el.className || el.tagName,
            right: r.right, stripRight: sr.right,
          });
        }
      });
      strip.querySelectorAll(".hslider input[type=range]").forEach(function (inp) {
        const r = inp.getBoundingClientRect();
        if (r.width + 0.5 < 70) {
          issues.push({
            kind: "slider_narrow",
            strip: strip.dataset.strip,
            width: r.width,
          });
        }
      });
      const seg = strip.querySelector(".chip-seg");
      if (seg) {
        const r = seg.getBoundingClientRect();
        const cs = getComputedStyle(seg);
        if (cs.flexWrap === "wrap" || seg.scrollHeight > seg.clientHeight + 2) {
          issues.push({ kind: "chip_seg_wrap", strip: strip.dataset.strip });
        }
        // Both parts on one line: height roughly one chip
        if (r.height > 28) {
          issues.push({ kind: "chip_seg_tall", strip: strip.dataset.strip, height: r.height });
        }
      }
    });

    const bodyScroll =
      document.documentElement.scrollHeight > document.documentElement.clientHeight + 2 ||
      document.body.scrollHeight > document.body.clientHeight + 2;
    if (bodyScroll) issues.push({ kind: "page_scroll" });

    document.querySelectorAll(".strip, .strips").forEach(function (el) {
      // Studio can have several rows of cards. Only the outer grid may scroll vertically.
      const scrollableGrid = el === els.strips && el.classList.contains("studio") &&
        ["auto","scroll"].includes(getComputedStyle(el).overflowY);
      if ((!scrollableGrid && el.scrollHeight > el.clientHeight + 2) || el.scrollWidth > el.clientWidth + 2) {
        issues.push({
          kind: "column_scroll",
          el: el.className,
          sh: el.scrollHeight, ch: el.clientHeight,
          sw: el.scrollWidth, cw: el.clientWidth,
        });
      }
    });

    // Truncated <select> selected text (visible value wider than control).
    document.querySelectorAll("select").forEach(function (sel) {
      const opt = sel.options[sel.selectedIndex];
      if (!opt) return;
      const cs = getComputedStyle(sel);
      const canvas = document.createElement("canvas");
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      ctx.font = cs.font || (cs.fontSize + " " + cs.fontFamily);
      const textW = ctx.measureText(opt.text).width;
      const padL = parseFloat(cs.paddingLeft) || 0;
      const padR = parseFloat(cs.paddingRight) || 0;
      const arrow = 18; // native dropdown arrow
      if (textW + padL + padR + arrow > sel.clientWidth + 1) {
        issues.push({
          kind: "select_truncated",
          id: sel.id || "",
          text: opt.text,
          textW: textW,
          clientW: sel.clientWidth,
        });
      }
    });

    // No visible text below 9 px.
    const textNodes = [];
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, null);
    let node;
    while ((node = walker.nextNode())) {
      if (!node.nodeValue || !node.nodeValue.trim()) continue;
      const parent = node.parentElement;
      if (!parent) continue;
      const cs = getComputedStyle(parent);
      if (cs.display === "none" || cs.visibility === "hidden") continue;
      if (parseFloat(cs.opacity || "1") < 0.05) continue;
      const r = parent.getBoundingClientRect();
      if (r.width < 0.5 || r.height < 0.5) continue;
      const px = parseFloat(cs.fontSize);
      if (!Number.isNaN(px) && px + 0.05 < 9) {
        textNodes.push({
          kind: "font_too_small",
          fontSize: px,
          text: node.nodeValue.trim().slice(0, 40),
          el: parent.className || parent.tagName,
        });
      }
    }
    // Deduplicate by el+size
    const seen = {};
    textNodes.forEach(function (t) {
      const k = t.el + "|" + t.fontSize;
      if (!seen[k]) {
        seen[k] = true;
        issues.push(t);
      }
    });

    // Clipped scale / strip-header labels (e.g. meter 0/-48, «Мультибенд»).
    function pushIfClipped(el, kind, extra) {
      if (!el) return;
      const cs = getComputedStyle(el);
      if (cs.display === "none" || cs.visibility === "hidden") return;
      const r = el.getBoundingClientRect();
      if (r.width < 0.5 || r.height < 0.5) return;
      let parent = el.parentElement;
      while (parent && parent !== document.body) {
        const pcs = getComputedStyle(parent);
        const pr = parent.getBoundingClientRect();
        // Only real CSS clipping (not scrollHeight inflated by absolute labels).
        const clips =
          pcs.overflow === "hidden" ||
          pcs.overflow === "clip" ||
          pcs.overflowX === "hidden" ||
          pcs.overflowX === "clip" ||
          pcs.overflowY === "hidden" ||
          pcs.overflowY === "clip";
        if (clips) {
          const eps = 0.75;
          if (
            r.top < pr.top - eps ||
            r.bottom > pr.bottom + eps ||
            r.left < pr.left - eps ||
            r.right > pr.right + eps
          ) {
            const item = {
              kind: kind,
              el: el.className || el.tagName,
              text: (el.textContent || "").trim().slice(0, 40),
            };
            if (extra) Object.assign(item, extra);
            issues.push(item);
            return;
          }
        }
        parent = parent.parentElement;
      }
    }
    document.querySelectorAll(".out-meters .scale span").forEach(function (span) {
      pushIfClipped(span, "label_clipped", { db: span.dataset.db });
    });
    document.querySelectorAll(".strip-h h2").forEach(function (h2) {
      const cs = getComputedStyle(h2);
      if (cs.textOverflow === "ellipsis" && h2.scrollWidth > h2.clientWidth + 1) {
        issues.push({
          kind: "title_ellipsis",
          strip: (h2.closest(".strip") || {}).dataset
            ? h2.closest(".strip").dataset.strip
            : "",
          text: (h2.textContent || "").trim(),
        });
      }
      pushIfClipped(h2, "label_clipped");
    });

    // ---- step 2-2b regressions: the Output block and the model note --------
    //
    // These four checks exist because these exact defects shipped once: the
    // parameter list squeezed the meters block, the balance slider rode up over
    // the fader, Mute was covered, and the model note overflowed the window.
    const outStrip = document.querySelector('section[data-strip="out"]');
    if (outStrip) {
      const fader = document.getElementById("volFader");
      const bal = document.getElementById("balSlider");
      const mute = document.getElementById("volMute");
      const sr = outStrip.getBoundingClientRect();
      const gr = function (el) { return el ? el.getBoundingClientRect() : null; };
      const overlaps = function (a, b) {
        return !!(a && b) && !(
          a.right <= b.left || a.left >= b.right ||
          a.bottom <= b.top || a.top >= b.bottom
        );
      };
      if (overlaps(gr(bal), gr(fader))) {
        issues.push({ kind: "bal_overlaps_fader" });
      }
      if (overlaps(gr(mute), gr(fader))) {
        issues.push({ kind: "mute_overlaps_fader" });
      }
      // Only the vertical fader has a usable-height requirement; the balance
      // slider is horizontal and 16 px tall by design.
      [["volFader", fader], ["balSlider", bal], ["volMute", mute]].forEach(
        function (spec) {
          const r = gr(spec[1]);
          if (!r) {
            issues.push({ kind: "volume_control_missing", id: spec[0] });
            return;
          }
          if (r.width < 1 || r.height < 1) {
            issues.push({ kind: "volume_control_invisible", id: spec[0] });
          }
          if (r.right > sr.right + eps || r.bottom > sr.bottom + eps) {
            issues.push({
              kind: "volume_control_clipped",
              id: spec[0],
              right: r.right, stripRight: sr.right,
            });
          }
        }
      );
      const faderBox = gr(fader);
      // Step 4a gave the fader 36 px at this minimum window; anything below that
      // is the list having taken its space, which is the regression to catch.
      if (faderBox && faderBox.height > 0 && faderBox.height < 36) {
        issues.push({ kind: "volume_fader_too_short", id: "volFader", h: faderBox.height });
      }
      // A model column's parameter list must not take space from the block: the
      // list and .out-fixed must not overlap.
      const fixedBox = outStrip.querySelector(".out-fixed");
      const outList = outStrip.querySelector(".plist");
      if (fixedBox && outList && overlaps(gr(fixedBox), gr(outList))) {
        issues.push({ kind: "plist_overlaps_volume_block" });
      }
    }
    const modelNote = document.getElementById("modelNote");
    if (modelNote) {
      const nr = modelNote.getBoundingClientRect();
      if (nr.right > document.documentElement.clientWidth + eps ||
          nr.left < -eps) {
        issues.push({
          kind: "model_note_clipped",
          right: nr.right,
          clientWidth: document.documentElement.clientWidth,
        });
      }
      // A chip that fits the bar can still clip its own text (a max-width on the
      // chip did exactly that: "модель v1 · 13…" with room to spare).
      if (modelNote.scrollWidth > modelNote.clientWidth + 1) {
        issues.push({
          kind: "model_note_text_clipped",
          scrollW: modelNote.scrollWidth,
          clientW: modelNote.clientWidth,
          text: (modelNote.textContent || "").trim(),
        });
      }
    }

    return {
      viewport: viewport,
      ok: issues.length === 0,
      issues: issues,
    };
  };

  function setBar(el, db) {
    el.style.setProperty("--fill", dbToMeterPct(db) + "%");
  }

  function showOutputPeak(channel, db) {
    const read = document.getElementById("sgPeak" + channel);
    if (!read) return;
    const value = Number.isFinite(db) ? dbText(db) : "—";
    if (read.textContent !== value) read.textContent = value;
  }

  function blankMeters() {
    showOutputPeak("L", null);
    showOutputPeak("R", null);
    setBar(els.peakL, null);
    setBar(els.peakR, null);
    setBar(els.rmsL, null);
    setBar(els.rmsR, null);
  }

  function applyMeters(m) {
    if (!m) {
      blankMeters();
      applyWidgetMeters(null);
      return;
    }
    if (!m.out_peak_db) {
      blankMeters();
      applyWidgetMeters(m.widgets);
      return;
    }
    showOutputPeak("L", m.out_peak_db[0]);
    showOutputPeak("R", m.out_peak_db[1]);
    setBar(els.peakL, m.out_peak_db[0]);
    setBar(els.peakR, m.out_peak_db[1]);
    setBar(els.rmsL, m.out_rms_db ? m.out_rms_db[0] : null);
    setBar(els.rmsR, m.out_rms_db ? m.out_rms_db[1] : null);
    applyWidgetMeters(m.widgets);
  }


  // ---- §19.1 widget readings (BLOCK_METERS by published id) --------------
  //
  // AGC2, multiband, limiter and LUFS have no stream of their own: they arrive in
  // BLOCK_METERS, each under the id §19.1 fixes. The bridge already resolved the
  // numbers, so everything here is presentation. A null value is §20 "no data"
  // (NaN): block off, bypass, nothing measured — drawn as "—", never as zero.

  var MB_GR_MAX_DB = 24;   // §19.1: multiband reduction min..max is -24..0
  var LIM_GR_MAX_DB = 12;  // the limiter scale drawn in index.html

  function dbText(v, digits) {
    if (v === null || v === undefined || !isFinite(v)) return "—";
    var d = (digits === undefined) ? 1 : digits;
    return (v > 0 ? "+" : "") + v.toFixed(d);
  }

  function setBarDb(el, db, zero, span) {
    // Growth is downward from 0 at the top: a reduction of -24 dB fills the bar.
    if (!el) return;
    if (db === null || db === undefined || !isFinite(db)) {
      el.style.setProperty("--fill", "0%");
      return;
    }
    var pct = ((zero - db) / span) * 100;
    if (!isFinite(pct)) pct = 0;
    el.style.setProperty("--fill", Math.max(0, Math.min(100, pct)) + "%");
  }

  function setBidir(el, db, span) {
    // AGC2 gain is signed: positive grows up from the middle, negative down.
    if (!el) return;
    var up = 0;
    var down = 0;
    if (db !== null && db !== undefined && isFinite(db)) {
      var pct = (Math.abs(db) / span) * 50;
      pct = Math.max(0, Math.min(50, pct));
      if (db >= 0) up = pct; else down = pct;
    }
    el.style.setProperty("--up", up + "%");
    el.style.setProperty("--down", down + "%");
  }

  function applyAgc(w) {
    if (!els.agcMeters) return;
    var cols = els.agcMeters.querySelectorAll(".agc-col:not(.sg-side)");
    if (!cols.length) return;
    var pairs = [
      [w.gain_low_db, w.gain_s_low_db],
      [w.gain_high_db, w.gain_s_high_db]
    ];
    for (var i = 0; i < cols.length && i < pairs.length; i++) {
      var read = cols[i].querySelector(".m-read");
      var bar = cols[i].querySelector(".bidir-bar");
      var lr = pairs[i][0];
      var ms = pairs[i][1];
      let side = els.agcMeters.querySelector('[data-side="'+i+'"]');
      if (!side?.classList.contains("sg-side")) {
        side = cols[i].cloneNode(true);
        side.classList.add("sg-side");
        side.removeAttribute("data-agc");
        side.querySelector(".m-lab").textContent = cols[i].querySelector(".m-lab").textContent + " · Side";
        side.dataset.side = String(i);
        cols[i].style.order = String(i*2);
        side.style.order = String(i*2+1);
        els.agcMeters.append(side);
      }
      const sideRead = side.querySelector(".m-read");
      sideRead.textContent = dbText(ms) + " dB";
      sideRead.classList.toggle("live",ms != null);
      setBidir(side.querySelector(".bidir-bar"),ms,6);
      if (read) {
        read.textContent = dbText(lr) + " dB";
        read.classList.toggle("live", lr !== null && lr !== undefined);
      }
      if (bar) {
        setBidir(bar, lr, 6);
      }
    }
  }

  function renderMultibandBands(n) {
    if (!els.mbMeters) return;
    var have = els.mbMeters.querySelectorAll(".gr-col").length;
    for (var i = have; i < n; i++) {
      var col = document.createElement("div");
      col.className = "gr-col";
      col.innerHTML =
        '<div class="m-read">—</div>' +
        '<div class="gr-body">' +
          '<div class="m-scale abs">' +
            '<span style="top:0%">0</span>' +
            '<span style="top:50%">−12</span>' +
            '<span style="top:100%">−24</span>' +
          '</div>' +
          '<div class="seg-bar empty"></div>' +
        '</div>' +
        '<div class="m-lab">' + (i + 1) + '</div>';
      els.mbMeters.appendChild(col);
      els.strips._meterSize?.observe(col.querySelector(".gr-body"));
    }
    while (els.mbMeters.querySelectorAll(".gr-col").length > n) {
      els.mbMeters.removeChild(els.mbMeters.lastElementChild);
    }
  }

  function blankMultiband() {
    if (!els.mbMeters) return;
    var cols = els.mbMeters.querySelectorAll(".gr-col");
    for (var i = 0; i < cols.length; i++) {
      var read = cols[i].querySelector(".m-read");
      var bar = cols[i].querySelector(".seg-bar");
      if (read) {
        read.textContent = "—";
        read.title = "";
        read.classList.remove("live");
      }
      cols[i].classList.add("neutral");
      if (bar) {
        bar.classList.add("empty");
        setBarDb(bar, null, 0, MB_GR_MAX_DB);
      }
    }
  }

  function applyMultiband(w) {
    if (!els.mbMeters || !w || !w.bands) return;
    // §19.1: the list is always six; the tail past the active count is neutral.
    renderMultibandBands(w.bands.length);
    // Six .gr-col nodes always exist in the model column; compact layout avoids
    // horizontal clip/scroll at Eco/Normal/HQ (active count only dims readouts).
    const mbStrip = els.mbMeters.closest(".strip-model[data-strip=\"multiband\"]");
    const activeN = Number(w.active_bands);
    const compact = !!(mbStrip && activeN >= 6);
    els.mbMeters.classList.toggle("mb-six-bands", compact);
    var cols = els.mbMeters.querySelectorAll(".gr-col");
    for (var i = 0; i < cols.length && i < w.bands.length; i++) {
      var band = w.bands[i];
      var active = i < w.active_bands && !band.neutral;
      var read = cols[i].querySelector(".m-read");
      var bar = cols[i].querySelector(".seg-bar");
      if (read) {
        read.textContent = active ? dbText(band.gr_db) : "—";
        read.title = active
          ? (localText("вход ") + dbText(band.in_db) + localText(" / выход ") + dbText(band.out_db) + " dBFS")
          : localText("полоса выключена (§19.1)");
      }
      cols[i].classList.toggle("neutral", !active);
      if (bar) {
        bar.classList.toggle("empty", !active);
        setBarDb(bar, active ? band.gr_db : null, 0, MB_GR_MAX_DB);
      }
    }
  }

  function applyLimiter(w) {
    if (els.limReadout) {
      els.limReadout.textContent = dbText(w.gr_db) + " dB";
      els.limReadout.classList.toggle("live", w.gr_db !== null && w.gr_db !== undefined);
    }
    setBarDb(els.limBar, w.gr_db, 0, LIM_GR_MAX_DB);
    if (els.clipBox) {
      // §19.1: the widget counts with clips_total (u32), never safety_clips.
      var n = w.clips_total;
      els.clipBox.textContent = localText("Клип: ") + (n === null || n === undefined ? "—" : n);
      els.clipBox.classList.toggle("live", n !== null && n !== undefined);
      els.clipBox.title = localText("clips_total (§19.1), с момента подключения");
    }
  }

  function applyLufs(w) {
    if (els.lufsM) els.lufsM.textContent = dbText(w.m, 1);
    if (els.lufsS) els.lufsS.textContent = dbText(w.s, 1);
    if (els.lufsStation) {
      // §19.1: the station estimate is not integrated loudness, and the widget
      // says so by never labelling it "I".
      els.lufsStation.textContent = dbText(w.station, 1);
      els.lufsStation.title = w.station_valid
        ? localText("оценка станции достоверна")
        : localText("оценка станции ещё не достоверна");
    }
    if (els.lufsBox) els.lufsBox.classList.toggle("invalid", !w.station_valid);
  }

  var EMPTY_AGC = { gain_low_db: null, gain_high_db: null, gain_s_low_db: null, gain_s_high_db: null };
  var EMPTY_LIM = { gr_db: null, clips_total: null };
  var EMPTY_LUFS = { m: null, s: null, station: null, station_valid: false };

  // Optional model slot. Reuse normal parameter rows, gestures and readback.
  function setupAdaptive(card, col) {
    languages.bind(card.querySelector("h2"),"aeTitle",col.title);
    const list = card.querySelector(".plist");
    const make = (parent, tag, cls) => {
      const node = document.createElement(tag);
      node.className = cls;
      parent.appendChild(node);
      return node;
    };
    const panel = make(card, "div", "ae-panel");
    card.insertBefore(panel, list);
    const canvas = make(panel, "canvas", "ae-meter");
    canvas.dataset.aeHint = "aeMeter";
    const note = make(panel, "div", "ae-note");
    languages.bind(note, "aeNote");
    languages.bind(make(panel,"div","ae-legend"),"aeLegend");
    const extra = make(list, "div", "ae-extra");
    const targets = make(list, "div", "ae-targets");
    languages.bind(make(targets, "strong", "ae-label"), "aeTargets");
    const speed = [];
    for (const p of col.params) {
      const row = list.querySelector('[data-id="'+p.id+'"]');
      if (!row) continue;
      const key = p.id.split(".")[1];
      const target = key.startsWith("target_");
      const value = row.querySelector(".pval");
      const lab = row.querySelector(".plab");
      lab.ondblclick = e => {
        e.stopPropagation();
        const ctl = row.querySelector("select,input");
        if (ctl && !ctl.disabled && Number.isFinite(p.default)) sendParam(p.id,p.default,ctl);
      };
      const refreshHint = () => {
        const name = languages.t("ae_"+key,p.name);
        return parameterTooltip({...p,name})+"\n"+languages.t(row.dataset.aeHint);
      };
      row.makeTooltip = refreshHint;
      lab.classList.remove("no-label","adv-mark");
      languages.bind(lab, "ae_"+key, p.name);
      row.dataset.aeHint = target ? "aeTargetHelp" : "aeHelp_"+key;
      row.title = refreshHint();
      for (const el of row.querySelectorAll(".plab,input,select")) el.title = row.title;
      if (!p.advanced) {
        list.insertBefore(row,extra);
        if (key==="color_db") {
          const ctl=row.querySelector(".pctl");
          ctl.style.setProperty("--zero",(-p.min/(p.max-p.min)*100)+"%");
        }
        continue;
      }
      (target ? targets : extra).appendChild(row);
      const control = row.querySelector("select,input");
      if (!control) continue;
      function button(text, value) {
        const b = make(row,"button","ae-key");
        b.type="button";
        b.textContent=text;
        b.disabled=control.disabled;
        b.onclick=()=>{
          if (!control.disabled) sendParam(p.id,value(),control);
        };
        return b;
      }
      if (key==="speed") {
        p.enum.forEach((name,index)=>{
          const b=button(name,()=>index);
          languages.bind(b,"ae"+name,name);
          speed.push(b);
        });
      } else {
        // The bound range remains the only source of preview/confirmed state.
        const change = v => {
          if (!control.disabled && Number.isFinite(v))
            sendParam(p.id,quantizeParamValue(v,p.min,p.max,p.step),control);
        };
        const entry=make(row,"input","ae-edit");
        entry.type="number";
        entry.min=p.min;
        entry.max=p.max;
        entry.step=p.step;
        entry.hidden=true;
        value.tabIndex=0;
        value.setAttribute("role","button");
        function begin() {
          if(control.disabled) return;
          const v=quantizeParamValue(Number(control.value),p.min,p.max,p.step);
          entry.value=String(Number(v.toFixed(paramDecimals(p))));
          entry.hidden=false;
          value.hidden=true;
          entry.focus();
          entry.select();
        }
        value.onclick=begin;
        value.onkeydown=e=>{if(e.key==="Enter") begin();};
        function finish(apply) {
          if(entry.hidden) return;
          const v=entry.valueAsNumber;
          entry.hidden=true;
          value.hidden=false;
          if(apply && Number.isFinite(v)) change(Math.max(p.min,Math.min(p.max,v)));
        }
        entry.onblur=()=>finish(true);
        entry.onkeydown=e=>{
          if(e.key==="Escape" || e.key==="Enter"){
            e.preventDefault();
            e.stopPropagation();
            finish(e.key==="Enter");
          }
        };
        value.onwheel=e=>{
          if(document.activeElement!==value || !e.deltaY) return;
          e.preventDefault();
          change(Number(control.value)-Math.sign(e.deltaY)*p.step);
        };
        for (const dir of [-1,1]) {
          const b=button(dir<0?"−":"+",()=>quantizeParamValue(
            Number(control.value)+dir*p.step,p.min,p.max,p.step));
          if (dir<0) row.insertBefore(b,row.querySelector(".pval"));
        }
      }
    }
    // Keep DOM tab order and visual order identical, including the narrow editor.
    list.prepend(targets,note,panel.querySelector(".ae-legend"));
    card.syncAdaptive = items => {
      const mode=items["adaptive_eq.speed"]?.value;
      speed.forEach((b,i)=>b.setAttribute("aria-pressed",String(mode===i)));
      for(const row of list.querySelectorAll(".prow[data-advanced='1']")){
        const ctl=row.querySelector("input,select");
        for(const b of row.querySelectorAll(".ae-key"))
          b.disabled=!ctl || ctl.disabled || !Number.isFinite(items[row.dataset.id]?.value);
      }
    };
    const history=Array.from({length:5},()=>[]);
    let sampled=-Infinity;
    card.drawAdaptive = values => {
      const now=performance.now();
      const sample=now-sampled>=200;
      if(sample && values) sampled=now;
      const w=canvas.clientWidth,h=canvas.clientHeight;
      if(!w||!h) return;
      const scale=window.devicePixelRatio || 1;
      if(canvas.width!==Math.round(w*scale)||canvas.height!==Math.round(h*scale)){
        canvas.width=Math.round(w*scale);canvas.height=Math.round(h*scale);
      }
      const c=canvas.getContext("2d");
      c.setTransform(scale,0,0,scale,0,0);
      c.clearRect(0,0,w,h);
      const left=parseFloat(getComputedStyle(panel).getPropertyValue("--ae-axis")),dx=(w-left)/5,top=h<112?6:9,half=(h-(h<112?39:51))/2,zero=half+top;
      const y=v=>zero-half*v/6;
      c.textAlign="center";c.textBaseline="middle";
      c.font="11px Segoe UI, sans-serif";
      for(const v of (h<114?[-6,0,6]:[-6,-3,0,3,6])){
        c.fillStyle=v?"#2b393a":"#acbcbb";c.fillRect(left,y(v),w-left,1);
        c.fillStyle="#cadae0";c.fillText(v>0?"+"+v:String(v),10,y(v));
      }
      // CSS bars have a 1px border and 2px inset on each side.
      const track = card.classList.contains("sg-editor") ? 0 :
        parseFloat(els.strips.style.getPropertyValue("--studio-meter"));
      const bw = track ? Math.min(dx-3,track-6) : Math.min(dx*.52,45);
      const points=[];
      const ru=document.documentElement.lang==="ru";
      for(let i=0;i<5;i++){
        const g=values?.["adaptive_eq.gain_"+(i+1)+"_db"];
        const held=values?.["adaptive_eq.held_"+(i+1)+"_db"];
        const valid=Number.isFinite(g),x=left+(i+.5)*dx;
        const hist=history[i];
        while(hist.length && hist[0].at<now-300000) hist.shift();
        if(valid && sample) hist.push({at:now,v:g});
        if(sample || !hist.length){
          const a=hist.map(r=>r.v).sort((a,b)=>a-b);
          hist.mid=(a[Math.floor((a.length-1)/2)]+a[Math.floor(a.length/2)])/2;
        }
        const n=track ? Math.max(1,Math.floor((half+1)/6)) : Math.max(6,Math.floor(half/5)),step=track ? 6 : half/n;
        for(let k=0;k<2*n;k++){
          const up=k<n, pos=up?n-k-1:k-n;
          const lit=valid && pos<Math.round((up?g:-g)*n/6);
          const barY=Math.round(up ? zero-(pos+1)*step+1 : zero+pos*step+1);
          c.fillStyle=lit?(up?"#86ff36":"#ffba32"):"#172d29";
          c.fillRect(x-bw/2,barY,bw,step-2);
          if(valid && Number.isFinite(held) && held<=-.5 && k<Math.max(1,Math.round(-held*n/6))){
            c.fillStyle="#c1c8cc";c.fillRect(x-bw/2,barY,lit?bw*.3:bw,step-2);
          }
        }
        if(valid && Number.isFinite(hist.mid)) points[i]=[x,y(hist.mid)];
        c.fillStyle="#d2dfdc";c.font="11px Segoe UI,sans-serif";
        c.fillText(languages.t("ae_target_"+(i+1)+"_db").replace(/ (Гц|Hz)$/,""),x,h-(h<112?24:30),dx-3);
        c.fillStyle="#071416";c.fillRect(x-dx*.46,h-17,dx*.92,16);
        c.fillStyle="#5ff6fa";c.font="bold 13px Segoe UI,sans-serif";
        const rounded=valid ? Number(g.toFixed(1)) : 0;
        const text=rounded.toFixed(1);
        c.fillText(valid?(rounded>0?"+":"")+(ru?text.replace(".",","):text):"—",x,h-8,dx-2);
      }
      canvas.dataset.available=points.some(Boolean)?"yes":"no";
      c.strokeStyle="#39eeff";c.lineWidth=2;c.beginPath();
      points.forEach(([x,y])=>{
        c.moveTo(x-9,y);c.lineTo(x+9,y);
      });
      c.stroke();
    };
  }

  function setupMono(card) {
    for (const id of ["mono.mode", "mono.polarity"]) {
      const row = card.querySelector('.prow[data-id="'+id+'"]');
      const select = row?.querySelector("select");
      if (!select?.options.length) continue;
      row.classList.add("mono-choice");
      select.hidden = true;
      for (const option of select.options) {
        const button = document.createElement("button");
        button.type = "button";
        button.value = option.value;
        button.textContent = option.dataset.enumKey;
        button.dataset.monoHint = id === "mono.mode" ? "monoModeHelp" : "monoPolarityHelp";
        button.disabled = true;
        button.onclick = () => {
          if (select.disabled || button.getAttribute("aria-pressed") === "true") return;
          armParamGesture(select);
          select.value = button.value;
          select.dispatchEvent(new Event("change", {bubbles:true}));
          disarmParamGesture(select, select._paramGestureToken);
        };
        select.parentNode.append(button);
      }
    }
    const route = document.createElement("div");
    route.className = "mono-route";
    route.dataset.monoHint = "monoModeHelp";
    route.innerHTML = `
      <svg viewBox="0 0 640 120" role="img">
        <defs>
          <marker id="mono-arrow" markerWidth="7" markerHeight="7" refX="6" refY="3" orient="auto">
            <polygon points="0,0 6,3 0,6" fill="#55eded"/>
          </marker>
          <marker id="mono-out" markerWidth="7" markerHeight="7" refX="6" refY="3" orient="auto">
            <polygon points="0,0 6,3 0,6" fill="#94fa78"/>
          </marker>
        </defs>
        <text x="20" y="37">L</text><text x="20" y="97">R</text>
        <circle cx="48" cy="30" r="6"/><circle cx="48" cy="90" r="6"/>
        <g stroke="#55eded" marker-end="url(#mono-arrow)"><path/><path/></g>
        <g stroke="#94fa78" marker-end="url(#mono-out)"><path/><path/></g>
        <text class="phase" x="125" y="115"></text>
        <circle class="sum" cx="320" cy="60" r="48"/>
        <text class="formula" x="320" y="66"></text>
        <g stroke="#94fa78"><circle cx="592" cy="30" r="6"/><circle cx="592" cy="90" r="6"/></g>
        <text x="620" y="37">L</text><text x="620" y="97">R</text>
      </svg>`;
    addMonoMeters(card);
    const polarity = card.querySelector('[data-id="mono.polarity"]');
    if (polarity) polarity.before(route);
    else card.querySelector(".mono-meters").before(route);
    const source = document.createElement("div");
    source.className = "mono-source";
    languages.bind(source, "monoSource", "Совпадение L и R, последние 10 с");
    card.querySelector(".mono-meters").before(source);
    const flip = card.querySelector('[data-mono-meter="mono.flipped"]').parentElement;
    flip.className = "mono-flip";
    if (polarity) polarity.after(flip);
  }

  function syncMono(card, items) {
    if (!card) return;
    for (const row of card.querySelectorAll(".mono-choice")) {
      const select = row.querySelector("select");
      const item = items[row.dataset.id];
      for (const button of row.querySelectorAll("button[data-mono-hint]")) {
        button.disabled = select.disabled || item?.value == null || item.pending != null;
        const active = item?.value != null && Number(button.value) === Number(item.value);
        button.setAttribute("aria-pressed", String(active));
        button.classList.toggle("waiting", item?.pending != null && Number(item.pending) === Number(button.value));
      }
    }
    const mode = items["mono.mode"]?.value;
    const route = card.querySelector(".mono-route");
    if (!route || route.dataset.mode === String(mode)) return;
    route.dataset.mode = String(mode);
    updateRoute(route);
  }

  function updateRoute(route) {
    const card = route.closest("[data-strip]");
    const mode = Number(route.dataset.mode);
    const flipped = route.dataset.flip;
    const key = mode+"/"+flipped;
    if (route._drawn===key) return;
    route._drawn = key;
    const inv = flipped==="1", known = inv || flipped==="0";
    route.querySelector(".phase").textContent = mode===2 ? "" : inv ? "× −1" : known ? "" : "?";
    // v1 mode values identify the confirmed route. Names come from the model.
    const left = "M54 30H191L220 46H268";
    const right = "M54 90H191L220 74H268";
    const outL = "M366 46H420L449 30H581";
    const outR = "M366 74H420L449 90H581";
    const [a,b,c,d,label] = ({
      0:["M54 30H320","M54 90H320","M320 30H581","M320 90H581",""],
      1:[left,right,outL,outR,!known ? "—" : inv ? "(L−R)/2" : "(L+R)/2"],
      2:[left,"",outL,outR,"L"],
      3:["",right,outL,outR,!known ? "—" : inv ? "−R" : "R"]
    })[mode] || ["","","","","—"];
    route.querySelectorAll("path").forEach((path,i)=>path.setAttribute("d",[a,b,c,d][i]));
    route.querySelector(".sum").style.display = label ? "" : "none";
    route.querySelector(".formula").textContent = label;
    const select = card.querySelector('[data-id="mono.mode"] select');
    route.querySelector("svg").setAttribute("aria-label",select?.options[mode]?.dataset.enumKey || "—");
  }

  // Time axis follows UI meter polling. Break the trace on missing or delayed readings.
  function drawCorrelation(canvas, value) {
    const now = performance.now();
    const samples = canvas._history ||= [];
    while (samples.length && samples[0].time < now-10000) samples.shift();
    samples.push({time:now, value});
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    const scale = window.devicePixelRatio || 1;
    const width = Math.round(w*scale), height = Math.round(h*scale);
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(scale,0,0,scale,0,0);
    ctx.clearRect(0,0,w,h);
    const mid = h/2, span = mid-9;
    ctx.fillStyle = "#b2ccc3";
    ctx.font = "11px Segoe UI, sans-serif";
    for (const n of [-1,0,1]) {
      const y = mid-n*span;
      ctx.fillText(n===1?"+1":String(n),3,y+4);
      ctx.fillRect(22,y,w-24,0.6);
    }
    ctx.fillStyle = "#214538";
    for (let i=0;i<10;i++) ctx.fillRect(22+i*(w-26)/10,0,1,h);
    ctx.beginPath();
    let last = null;
    for (const point of samples) {
      if (!Number.isFinite(point.value)) { last=null; continue; }
      const x = w-4-(now-point.time)*(w-26)/10000;
      const y = mid-Math.max(-1,Math.min(1,point.value))*span;
      if (!last || point.time-last.time>350) ctx.moveTo(x,y);
      else ctx.lineTo(x,y);
      last = point;
    }
    const gradient = ctx.createLinearGradient(0,0,0,h);
    gradient.addColorStop(0.5,"#91ff57");
    gradient.addColorStop(0.5,"#ffc351");
    ctx.strokeStyle = gradient;
    ctx.lineWidth = 2;
    ctx.stroke();
  }

  // Demo and hardware have distinct data sources. Never synthesize missing pairs.
  function scopeAvailable() {
    return lastState?.demo ? !!(lastState.demo_scope_caps & (1 << 25)) : !!lastState?.scope_pair_available;
  }

  function setupScope(row) {
    const canvas=document.createElement("canvas");
    canvas.className="mono-scope";
    canvas.dataset.monoHint="scopeHelp";
    canvas.hidden=true;
    row.append(canvas);
  }

  function scopeVisible(canvas) {
    if (!scopeAvailable() || !lastState.port_open || lastState.link_status !== "online" ||
        document.hidden || !canvas.isConnected || canvas.hidden || canvas.closest("[inert]")) return false;
    const r = canvas.getBoundingClientRect(), grid = els.strips.getBoundingClientRect();
    return r.width>0 && r.height>0 && r.bottom>grid.top && r.top<grid.bottom;
  }

  let scopeRequest = null;
  let nextScope = 0;
  function refreshScope(card, valid) {
    const canvas=card.querySelector(".mono-scope");
    if(!canvas) return;
    canvas.hidden=!scopeAvailable();
    canvas.parentElement.querySelector("small").hidden=!canvas.hidden;
    const now = performance.now();
    if (!valid || !scopeVisible(canvas) || now-(canvas._stamp||0)>500) {
      if (canvas._frames?.length) canvas.getContext("2d").clearRect(0,0,canvas.width,canvas.height);
      canvas._frames = [];
      canvas._stamp = 0;
      if (!valid || !scopeVisible(canvas)) {
        scopeRequest = null;
        return;
      }
    }
    if (scopeRequest || now<nextScope || Object.values(lastState.param_live?.by_id || {}).some(item=>item?.pending != null)) return;
    nextScope = now+1000/15;
    const ticket = {};
    scopeRequest = ticket;
    const timeout = setTimeout(()=>{if(scopeRequest===ticket) scopeRequest=null;},500);
    call(lastState.demo ? "demo_scope_pair" : "scope_pair").then(data=>{
      if (scopeRequest!==ticket || !scopeVisible(canvas) || performance.now()-now>=500) return;
      if (!Array.isArray(data) || data.length!==128 ||
          !data.every(v=>Number.isInteger(v) && v>=-32768 && v<=32767)) return;
      paintScope(canvas,data);
    }).catch(()=>{}).finally(()=>{
      clearTimeout(timeout);
      if (scopeRequest===ticket) scopeRequest=null;
    });
  }

  function paintScope(canvas, data) {
    const w=canvas.clientWidth, h=canvas.clientHeight, dpi=window.devicePixelRatio || 1;
    const now=performance.now();
    canvas._stamp=now;
    const frames=(canvas._frames||[]).filter(f=>now-f.time<260);
    frames.push({time:now,data});
    canvas._frames=frames;
    canvas.width=Math.round(w*dpi);
    canvas.height=Math.round(h*dpi);
    const ctx=canvas.getContext("2d");
    ctx.setTransform(dpi,0,0,dpi,w*dpi/2,h*dpi/2);
    const r=Math.max(0,Math.min(w/2-15,h*.46));
    ctx.strokeStyle="#26564c";
    ctx.beginPath();
    ctx.arc(0,0,r,0,2*Math.PI);
    for (let i=0;i<4;i++) {
      const x=r*Math.cos(i*Math.PI/4), y=r*Math.sin(i*Math.PI/4);
      ctx.moveTo(-x,-y);
      ctx.lineTo(x,y);
    }
    ctx.stroke();
    ctx.fillStyle="#b1cdc4";
    ctx.font="11px sans-serif";
    ctx.fillText("L",-r-10,-r*.6);
    ctx.fillText("R",r+4,-r*.6);
    ctx.fillText("M",5,12-r);
    ctx.fillText("S",r+4,4);
    ctx.strokeStyle="#87ff66";
    ctx.fillStyle="#87ff66";
    ctx.shadowColor="#5aff66";
    ctx.shadowBlur=3;
    for (const f of frames) {
      ctx.globalAlpha=Math.exp((f.time-now)/105);
      ctx.beginPath();
      for (let i=0;i<128;i+=2) {
        const l=f.data[i]/32768, right=f.data[i+1]/32768;
        const x=(right-l)*r/2, y=-(right+l)*r/2;
        if (i===0) ctx.moveTo(x,y);
        else ctx.lineTo(x,y);
      }
      ctx.stroke();
      if (f.data.every(v=>v===0)) ctx.fillRect(-1,-1,2,2);
    }
  }

  function addMonoMeters(card) {
    const box = document.createElement("div");
    box.className = "mono-meters";
    for (const [id, key, fallback] of [
      ["mono.corr", "monoCorr", "Корреляция"],
      ["mono.loss_db", "monoLoss", "Потери в моно"],
      ["mono.flipped", "monoFlip", "Инверсия R"]
    ]) {
      const row = document.createElement("div");
      const label = document.createElement("span");
      languages.bind(label, key, fallback);
      const value = document.createElement("b");
      value.dataset.monoMeter = id;
      value.textContent = "—";
      row.append(label, value);
      row.dataset.monoHint = key+"Help";
      if (id === "mono.corr") {
        const canvas = document.createElement("canvas");
        row.append(canvas);
        setupScope(row);
      } else row.insertBefore(document.createElement("i"), value);
      box.append(row);
    }
    card.append(box);
  }

  function applyMono(values) {
    const card = els.strips?.querySelector('[data-strip="mono"]');
    if (!card) return;
    const canvas = card.querySelector(".mono-meters canvas");
    if (canvas) drawCorrelation(canvas,values?.["mono.corr"]);
    const route = card.querySelector(".mono-route");
    const flag = values?.["mono.flipped"];
    const source = card.querySelector(".mono-source");
    if (source) {
    const key="monoSource";
      languages.bind(source,key);
    }
    if (route) {
      route.dataset.flip = flag===1 ? "1" : flag===0 ? "0" : "?";
      updateRoute(route);
    }
    refreshScope(card,Number.isFinite(values?.["mono.corr"]));
    for (const el of card.querySelectorAll("[data-mono-meter]")) {
      const id = el.dataset.monoMeter;
      const v = values?.[id];
      if (id === "mono.loss_db") el.parentElement.style.setProperty("--loss",Number.isFinite(v) ? Math.min(100,Math.abs(v)*100/12)+"%" : "0%");
      if (id === "mono.flipped") el.parentElement.classList.toggle("inverted",v===1);
      let text = "—";
      if (Number.isFinite(v)) {
        if (id === "mono.flipped") {
          if (v === 0 || v === 1) text = localText(v ? "вкл" : "выкл");
        } else {
          text = (v > 0 ? "+" : "") + v.toFixed(2) + (id === "mono.loss_db" ? " dB" : "");
        }
      }
      if (el.textContent !== text) el.textContent = text;
    }
  }

  function applyWidgetMeters(w) {
    const ae = els.strips?.querySelector('[data-strip="adaptive_eq"]');
    if (ae) {
      const state=lastState?.block_live?.by_name?.adaptive_eq;
      const active=lastState?.port_open && state?.enabled && !state.auto_off &&
        authoritativeBypassOn(lastState)!==1 && !["offline","no_reply"].includes(lastState.link_status);
      ae.drawAdaptive?.(active ? w?.adaptive_eq : null);
    }
    applyMono(w?.mono);
    els.strips.paintCards?.(w);
    els.strips.paintPeaks?.(w);
    paintBandLevels(w?.multiband);
    applyAgc(w && w.agc2 ? w.agc2 : EMPTY_AGC);
    if (w && w.multiband) applyMultiband(w.multiband);
    else blankMultiband();
    applyLimiter(w && w.limiter ? w.limiter : EMPTY_LIM);
    applyLufs(w && w.lufs ? w.lufs : EMPTY_LUFS);
  }

  function formatBadge(fmt) {
    if (!fmt || !fmt.rate_hz) {
      els.fmtBadge.textContent = "—";
      return;
    }
    const khz = (fmt.rate_hz / 1000).toFixed(1);
    const bits = fmt.slot_bits != null ? fmt.slot_bits + " bit" : "? bit";
    els.fmtBadge.textContent = khz + " kHz · " + bits;
  }

  function fmtLoadPct(n) {
    var v = Math.round(Number(n) * 100) / 100;
    if (!isFinite(v)) return "—";
    var t = v.toFixed(2);
    if (t.charAt(t.length - 1) === "0") t = v.toFixed(1);
    return t;
  }

  var BYPASS_WARN_TEXT = localText("Полный обход DSP отключает обработку, включая Limiter. ")
    + localText("Громкость сравниваемых сигналов не выравнивается.");

  function bypassWarning(st) {
    return BYPASS_WARN_TEXT;
  }

  function authoritativeBypassOn(st) {
    const bp = st.bypass || {};
    const wr = st.bypass_write || {};
    if (!bp.available) return 0;
    const pending = wr.status === "pending" || wr.pending != null;
    const deviceRev = bp.state_revision != null ? Number(bp.state_revision) : null;
    const writeRev = wr.state_revision != null ? Number(wr.state_revision) : null;
    if (deviceRev != null && writeRev != null && deviceRev > writeRev
        && wr.on != null && Number(bp.on) !== Number(wr.on)) {
      return Number(bp.on) === 1 ? 1 : 0;
    }
    if (pending && wr.on != null) {
      return Number(wr.on) === 1 ? 1 : 0;
    }
    if (wr.on != null && !pending
        && (wr.status === "confirmed" || wr.status === "unchanged"
          || wr.status === "readback" || wr.status === "transitioning")) {
      if (bp.on == null || Number(bp.on) !== Number(wr.on)) {
        if (deviceRev != null && writeRev != null && deviceRev > writeRev) {
          return Number(bp.on) === 1 ? 1 : 0;
        }
        return Number(wr.on) === 1 ? 1 : 0;
      }
    }
    if (wr.on != null && !pending && wr.status === "confirmed"
        && Number(bp.transitioning) === 1 && Number(wr.transitioning) === 0) {
      return Number(wr.on) === 1 ? 1 : 0;
    }
    return Number(bp.on) === 1 ? 1 : 0;
  }

  function applyBypassUi(st) {
    const btn = document.querySelector(".btn.bypass");
    if (!btn) return;
    const bp = st.bypass || null;
    const wr = st.bypass_write || {};
    const offline = !st.port_open || st.link_status === "offline" || !bp || !bp.available;
    const pending = wr.status === "pending" || wr.pending != null;
    const rejected = wr.status === "rejected";
    const transitioning = !!(bp && Number(bp.transitioning) === 1)
      || wr.status === "transitioning";
    let phase = "confirmed";
    if (offline) phase = "unavailable";
    else if (pending) phase = "pending";
    else if (rejected) phase = "rejected";
    else if (transitioning) phase = "transitioning";
    const on = authoritativeBypassOn(st) === 1;
    btn.dataset.bypassState = phase;
    btn.disabled = phase === "unavailable" || phase === "pending"
      || !!(st.model && st.model.read_only === true);
    btn.className = "btn bypass " + (offline ? "unknown" : (on ? "on" : "off"))
      + (phase === "pending" ? " pending" : "");
    btn.textContent = on ? "BYPASS" : "DSP";
    if (phase === "unavailable") {
      btn.title = localText("нужен v1 link и CAPS bit 8 (BYPASS_RW)");
    } else if (phase === "rejected") {
      btn.title = String(localText(wr.error_text) || wr.error || localText("отклонено"));
    } else if (on) {
      btn.title = BYPASS_WARN_TEXT;
    } else {
      btn.title = localText("Обработка DSP включена");
    }
    if (phase === "transitioning") btn.title += "\n" + localText("Идёт плавный переход");
    if (!btn.dataset.bypassBound) {
      btn.dataset.bypassBound = "1";
      btn.addEventListener("click", function () {
        if (btn.disabled) return;
        const cur = lastState || {};
        const onNow = authoritativeBypassOn(cur);
        const next = onNow ? 0 : 1;
        // The warning is only before enabling. Returning to processed does not ask.
        if (next === 1 && !window.confirm(bypassWarning(cur))) return;
        const pendingCall = call("set_bypass", next);
        if (pendingCall && typeof pendingCall.then === "function") {
          pendingCall.then(function (res) {
            if (res && res.ok === false) {
              btn.dataset.bypassState = "rejected";
              btn.title = String(res.reason || res.error || "rejected");
            }
          }, function (err) {
            btn.dataset.bypassState = "rejected";
            btn.title = String((err && err.message) || err || "rejected");
          });
        }
      });
    }
  }

  function applyEqCurve(st) {
    const section = document.querySelector('section[data-strip="tone"]')
      || document.querySelector('section[data-strip="eq"]');
    if (!section) return;
    const plot = section.querySelector(".eq-plot");
    if (!plot) return;
    const bypassOn = !!(st.bypass && Number(st.bypass.on) === 1);
    plot.dataset.eqMeaning = bypassOn ? "configured" : "effective";
    let cap = plot.querySelector("span.eq-caption");
    if (!cap) {
      cap = document.createElement("span");
      cap.className = "eq-caption";
      plot.appendChild(cap);
    }
    cap.textContent = bypassOn
      ? localText("кривая настроек, не эффективная")
      : localText("эффективная АЧХ");
    const status = st.eq_curve_status || "";
    const diag = st.eq_curve_diag || {};
    plot.classList.toggle("eq-pending", status === "pending" || status === "waiting" || !!diag.outstanding);
    plot.classList.toggle("eq-stale", status === "stale" || status === "outdated");
    let svg = plot.querySelector("svg.eq-line");
    const curve = st.eq_curve;
    if (!curve || !curve.points || !curve.points.length) {
      if (svg) svg.remove();
      return;
    }
    if (!svg) {
      svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svg.classList.add("eq-line");
      svg.setAttribute("viewBox", "0 0 100 100");
      svg.setAttribute("preserveAspectRatio", "none");
      plot.appendChild(svg);
    }
    if (section._toneInModel && curve.f_min_hz>0 && curve.f_max_hz>curve.f_min_hz) {
      const lo = curve.f_min_hz, hi = curve.f_max_hz;
      section.querySelectorAll(".eq-x span").forEach((tick,i,all)=>{
        const hz = [lo,100,500,1000,5000,hi][i];
        tick.hidden = i>0 && i<all.length-1 && (hz<=lo || hz>=hi);
        if (!tick.hidden) {
          tick.style.left = 100*Math.log(hz/lo)/Math.log(hi/lo)+"%";
          const label = hz>=1000 ? hz/1000+"k" : String(hz);
          if (tick.textContent!==label) tick.textContent=label;
        }
      });
    }
    const coords = curve.points.map(function (p) {
      const x = Number(p.x) * 100;
      const y = 50 - (Number(p.db) / (section._toneInModel ? 15 : 12)) * 50;
      const clamped = Math.max(2, Math.min(98, y));
      return x.toFixed(1) + "," + clamped.toFixed(1);
    }).join(" ");
    let poly = svg.querySelector("polyline");
    if (!poly) {
      poly = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
      poly.setAttribute("fill", "none");
      poly.setAttribute("stroke", "#5eb8ff");
      poly.setAttribute("stroke-width", "1.5");
      svg.appendChild(poly);
    }
    poly.setAttribute("points", coords);
  }

  function applyLoadBadge(st) {
    const el = els.dspLoadBadge;
    if (!el) return;
    const load = st.load;
    const diag = st.load_diag || {};
    const status = st.load_status || "";
    const measured =
      load && load.measured !== false && Number(load.window_ms) > 0;
    if ((status === "live" || (!status && measured)) && load && load.mean_pct != null) {
      el.textContent = "DSP " + fmtLoadPct(load.mean_pct) + "%";
      el.classList.toggle("hot", Number(load.peak_cdeg) >= 10000);
      el.title =
        localText("пик ") + fmtLoadPct(load.peak_pct) + localText("%, перегрузок ")
        + (load.overload_count != null ? load.overload_count : "—")
        + localText(", окно ") + load.window_ms + localText(" мс");
      return;
    }
    if (status === "stale") {
      el.textContent = localText("DSP устар.");
      el.classList.remove("hot");
      el.title = localText("DSP LOAD: снимок устарел, это не «нет данных»");
      return;
    }
    if (status === "waiting" || (load && !measured)) {
      el.textContent = "DSP …";
      el.classList.remove("hot");
      el.title = load && load.overload_count != null
        ? (localText("DSP LOAD: ждём окно; перегрузок ") + load.overload_count)
        : localText("DSP LOAD: ждём первый ответ");
      return;
    }
    el.textContent = "DSP —";
    el.classList.remove("hot");
    el.title = diag.gate_reason
      ? (localText("DSP LOAD: недоступно — ") + diag.gate_reason)
      : localText("DSP LOAD: недоступно");
  }

  function setConnection(st) {
    const status = st.link_status || (st.connected ? "online" : (st.port_open ? "waiting" : "offline"));
    els.connStatus.classList.remove("online", "offline", "waiting", "no-reply");
    if (status === "online") {
      els.connStatus.classList.add("online");
      languages.bind(els.connLabel, "connected", "Подключено");
      els.fwLabel.textContent = st.demo && st.block_live?.by_name?.bass_punch ? "D-192" : st.firmware ? ("fw " + st.firmware) : "";
    } else if (status === "no_reply") {
      els.connStatus.classList.add("no-reply");
      languages.bind(els.connLabel, "silent", "Нет ответа");
      els.fwLabel.textContent = "";
    } else if (status === "waiting") {
      els.connStatus.classList.add("waiting");
      languages.bind(els.connLabel, "port", "Порт открыт…");
      els.fwLabel.textContent = "";
    } else {
      els.connStatus.classList.add("offline");
      languages.bind(els.connLabel, "offline", "Нет связи");
      els.fwLabel.textContent = "";
    }
  }

  function portsSignature(st) {
    const ports = st.ports || [];
    let s = (st.demo ? "1" : "0") + "|";
    for (let i = 0; i < ports.length; i++) {
      const p = ports[i];
      s += p.device + (p.is_esp32s3 ? "*" : "") + ";";
    }
    return s;
  }

  function fillPorts(st) {
    const sel = els.portSelect;
    const sig = portsSignature(st);
    const focused = document.activeElement === sel;
    if (sig !== portsSig) {
      portsSig = sig;
      const keep = sel.value;
      sel.innerHTML = "";
      const auto = document.createElement("option");
      auto.value = "auto";
      auto.textContent = st.demo ? localText("Авто (DEMO)") : localText("Авто (303A:1001)");
      sel.appendChild(auto);
      (st.ports || []).forEach(function (p) {
        const o = document.createElement("option");
        o.value = "manual:" + p.device;
        const mark = p.is_esp32s3 ? " ★" : "";
        o.textContent = p.device + mark;
        sel.appendChild(o);
      });
      if (focused && keep) sel.value = keep;
    }
    if (!focused) {
      if (st.port_mode === "manual" && st.port_manual) {
        sel.value = "manual:" + st.port_manual;
      } else {
        sel.value = "auto";
      }
    }
  }

  function nearLogBottom() {
    const body = els.logBody;
    return body.scrollHeight - body.scrollTop - body.clientHeight < 10;
  }

  function normalizeLogLevel(level) {
    const u = String(level || "").toUpperCase();
    if (u === "ERROR" || u === "ERR") return "ERROR";
    if (u === "WARN" || u === "WARNING") return "WARN";
    return u || "LOG";
  }

  function logEntryCat(entry) {
    if (entry && entry.cat) return String(entry.cat);
    const src = entry && entry.src ? String(entry.src).toUpperCase() : "";
    return src === "UART" ? "console" : "action";
  }

  function logEntryKind(entry) {
    if (entry && entry.kind) return String(entry.kind);
    if (entry && entry.raw && entry.raw.kind) return String(entry.raw.kind);
    return "";
  }

  function consoleLineVisible(kind, mode) {
    if (mode === "all") return true;
    return !!LOG_CONSOLE_IMPORTANT_KINDS[kind];
  }

  function logMatchesFilter(level, text, filterLevel, query, cat, catsOn, consoleMode, kind) {
    const lvl = normalizeLogLevel(level);
    if (filterLevel === "error") {
      if (lvl !== "ERROR") return false;
    } else if (filterLevel === "warn") {
      if (lvl !== "ERROR" && lvl !== "WARN") return false;
    }
    const c = cat || "action";
    if (catsOn && catsOn[c] === false) return false;
    if (c === "console" && !consoleLineVisible(kind || "", consoleMode || "important")) {
      return false;
    }
    if (query) {
      const hay = String(text || "").toLowerCase();
      if (hay.indexOf(query) < 0) return false;
    }
    return true;
  }

  function currentLogFilter() {
    return {
      level: (els.logLevel && els.logLevel.value) || "all",
      query: ((els.logSearch && els.logSearch.value) || "").trim().toLowerCase(),
      cats: logCatsOn,
      consoleMode: logConsoleMode,
    };
  }

  function updateConsoleHiddenLabel(hidden) {
    if (!els.logConsoleHidden) return;
    if (hidden > 0) {
      els.logConsoleHidden.textContent =
        localText("скрыто: ") + hidden;
      els.logConsoleHidden.classList.remove("hidden");
    } else {
      els.logConsoleHidden.textContent = "";
      els.logConsoleHidden.classList.add("hidden");
    }
  }

  function applyLogFilters() {
    const f = currentLogFilter();
    const kids = els.logBody.children;
    let consoleHidden = 0;
    for (let i = 0; i < kids.length; i++) {
      const line = kids[i];
      const ok = logMatchesFilter(
        line.dataset.level,
        line.dataset.text,
        f.level,
        f.query,
        line.dataset.cat,
        f.cats,
        f.consoleMode,
        line.dataset.kind
      );
      line.classList.toggle("hidden", !ok);
      if (line.dataset.cat === "console" && !ok) consoleHidden++;
    }
    updateConsoleHiddenLabel(consoleHidden);
  }

  function isPreviewWorthy(entry) {
    if (!entry) return false;
    const cat = logEntryCat(entry);
    if (cat !== "console") return true;
    const kind = logEntryKind(entry);
    return ["status", "periodic", "boot", "other"].indexOf(kind) < 0;
  }

  function formatLogPreview(entry) {
    if (!entry) return "—";
    const lvl = entry.level || "?";
    const text = entry.text || "";
    const tag = logEntryCat(entry) === "console" ? "[UART] " : "";
    return (entry.ts || "") + " " + tag + "[" + lvl + "] " + text;
  }

  function updateLogTitle(st) {
    if (!els.logTitle) return;
    let port = "";
    if (st) {
      if (st.demo) port = localText("демо");
      else if (st.opened_port) port = String(st.opened_port);
      else if (st.port_mode === "manual" && st.port_manual) port = String(st.port_manual);
      else port = localText("порт не открыт");
    }
    let title = languages.t("logs", "Логи") + (port ? " · " + port : "");
    const cons = st && st.console ? st.console : null;
    const cport = cons ? String(cons.connected_port || cons.port || "") : "";
    if (cons && cport && (cons.mode === "auto" || cons.mode === "manual") &&
        (cons.state === "open" || cons.state === "connecting" ||
         cons.state === "busy" || cons.state === "reconnect")) {
      title += localText(" · консоль ") + cport;
    }
    if (title !== logTitleText) {
      logTitleText = title;
      els.logTitle.textContent = title;
    }
  }

  function setLogPreviewFromEntry(entry) {
    if (entry && !isPreviewWorthy(entry)) return;
    if (els.logPreview) els.logPreview.textContent = formatLogPreview(entry);
  }

  function updateLogConsoleNow(st) {
    const bar = els.logConsoleNow;
    if (!bar) return;
    const cons = st && st.console ? st.console : null;
    const mode = cons ? String(cons.mode || "off") : "off";
    const active = cons && mode !== "off" &&
      ["open", "connecting", "busy", "reconnect"].indexOf(String(cons.state || "")) >= 0;
    if (!active) {
      bar.classList.add("hidden");
      bar.textContent = "";
      return;
    }
    const txt = (st && st.console_journal_now) || localText("нет свежих данных");
    bar.textContent = localText("Сейчас: ") + txt;
    bar.classList.remove("hidden");
  }

  /**
   * Lines dropped from the view (DOM trim + paused-queue overflow) plus the
   * lines Python lost before this client could fetch them (``logMissed``,
   * tracked by the bridge as unfetched evictions). Previously the latter were
   * lost silently when more than LOG_KEEP lines arrived between two polls.
   */
  function evictedTotal() {
    // While paused the overflow is reported next to "+N" instead.
    return logEvicted + logMissed + (logPaused ? 0 : logPausedOverflow);
  }

  function updateEvictedLabel() {
    if (!els.logEvicted) return;
    const n = evictedTotal();
    if (n > 0) {
      els.logEvicted.textContent = localText("вытеснено: ") + n;
      els.logEvicted.classList.remove("hidden");
    } else {
      els.logEvicted.textContent = "";
      els.logEvicted.classList.add("hidden");
    }
  }

  function makeLogLine(entry, filter) {
    const line = document.createElement("div");
    const cat = logEntryCat(entry);
    const isUart = cat === "console";
    line.className = isUart ? "log-line uart-line" : "log-line";
    line.dataset.seq = String(entry.seq || 0);
    line.dataset.level = normalizeLogLevel(entry.level);
    line.dataset.text = String(entry.text || "");
    line.dataset.src = isUart ? "uart" : "proto";
    line.dataset.cat = cat;
    line.dataset.kind = logEntryKind(entry);
    if (isUart) {
      const tag = document.createElement("span");
      tag.className = "src-tag";
      tag.textContent = "[UART] ";
      line.appendChild(tag);
    }
    const lvl = document.createElement("span");
    lvl.className = "lvl-" + normalizeLogLevel(entry.level);
    lvl.textContent = "[" + (entry.level || "?") + "] ";
    line.appendChild(document.createTextNode((entry.ts || "") + " "));
    line.appendChild(lvl);
    line.appendChild(document.createTextNode(entry.text || ""));
    if (!logMatchesFilter(
      line.dataset.level,
      line.dataset.text,
      filter.level,
      filter.query,
      line.dataset.cat,
      filter.cats,
      filter.consoleMode,
      line.dataset.kind
    )) {
      line.classList.add("hidden");
    }
    return line;
  }

  /** One fragment, one trim, one scroll write, one preview update per batch. */
  function renderLogBatch(batch) {
    if (!batch || !batch.length) return;
    const body = els.logBody;
    const f = currentLogFilter();
    const frag = document.createDocumentFragment();
    for (let i = 0; i < batch.length; i++) {
      frag.appendChild(makeLogLine(batch[i], f));
    }
    body.appendChild(frag);
    logDomCount += batch.length;
    const excess = logDomCount - LOG_DOM_KEEP;
    if (excess > 0) {
      for (let i = 0; i < excess; i++) body.removeChild(body.firstChild);
      logDomCount -= excess;
      logEvicted += excess;
    }
    for (let pi = batch.length - 1; pi >= 0; pi--) {
      if (isPreviewWorthy(batch[pi])) {
        setLogPreviewFromEntry(batch[pi]);
        break;
      }
    }
    updateEvictedLabel();
    applyLogFilters();
    // Single geometry read/write per batch.
    if (logFollow) body.scrollTop = body.scrollHeight;
  }

  function isLogCollapsed() {
    return !els.logDrawer || els.logDrawer.classList.contains("collapsed");
  }

  /** Collapsed: keep the newest window in memory only — DOM stays untouched. */
  function appendToBacklog(batch) {
    for (let i = 0; i < batch.length; i++) logPending.push(batch[i]);
    const excess = logPending.length - LOG_DOM_KEEP;
    if (excess > 0) {
      logPending.splice(0, excess);
      logEvicted += excess;
    }
    setLogPreviewFromEntry(batch[batch.length - 1]);
    updateEvictedLabel();
  }

  function enqueuePaused(entry) {
    logPausedQueue.push(entry);
    logPausedArrived += 1;
    if (logPausedQueue.length > LOG_DOM_KEEP) {
      const over = logPausedQueue.length - LOG_DOM_KEEP;
      logPausedQueue.splice(0, over);
      logPausedOverflow += over;
    }
    updatePausedCount();
  }

  /** Apply a get_logs reply, unless "Очистить" invalidated the request. */
  function applyLogReply(res, gen) {
    if (gen !== logGeneration) return false;
    if (!res || !res.lines) return false;
    if (typeof res.missed === "number") logMissed = res.missed;
    const lines = res.lines;
    if (!lines.length) {
      updateLogTitle(lastState);
      updateEvictedLabel();
      return false;
    }
    ingestLogLines(lines);
    return true;
  }

  async function fetchNewLogs() {
    const gen = logGeneration;
    const res = await call("get_logs", lastLogSeq);
    applyLogReply(res, gen);
  }

  function updatePausedCount() {
    if (!els.logPausedCount) return;
    if (logPaused && logPausedArrived > 0) {
      let txt = "+" + logPausedArrived;
      if (logPausedOverflow > 0) txt += " (+" + logPausedOverflow + localText(" вытеснено)");
      els.logPausedCount.textContent = txt;
      els.logPausedCount.classList.remove("hidden");
    } else {
      els.logPausedCount.textContent = "";
      els.logPausedCount.classList.add("hidden");
    }
  }

  function clampLogHeight(px) {
    const vh = window.innerHeight || 700;
    const maxByReserve = Math.max(LOG_H_MIN, vh - LOG_MAIN_RESERVE);
    const maxByFrac = Math.floor(vh * 0.4);
    const maxH = Math.max(LOG_H_MIN, Math.min(maxByReserve, maxByFrac));
    return Math.max(LOG_H_MIN, Math.min(maxH, Math.round(px)));
  }

  function applyLogHeight(px, persist) {
    logHeightPx = clampLogHeight(px);
    if (els.logDrawer) {
      els.logDrawer.style.setProperty("--log-h", logHeightPx + "px");
    }
    if (persist && logSettingsReady) {
      call("set_ui_settings", {
        log_drawer_height_px: logHeightPx,
        log_drawer_open: !els.logDrawer.classList.contains("collapsed"),
      });
    }
  }

  function setLogDrawerOpen(open, persist) {
    if (!els.logDrawer) return;
    els.logDrawer.classList.toggle("collapsed", !open);
    if (els.logChevron) els.logChevron.textContent = open ? "▾" : "▴";
    if (open) {
      applyLogHeight(logHeightPx, false);
      // Render whatever accumulated while collapsed — one batch, one layout.
      const backlog = logPending;
      logPending = [];
      if (backlog.length) {
        logDomCount = els.logBody.children.length;
        renderLogBatch(backlog);
      }
      if (!logPaused) {
        logFollow = true;
        els.logBody.scrollTop = els.logBody.scrollHeight;
      }
    }
    if (persist && logSettingsReady) {
      call("set_ui_settings", {
        log_drawer_open: !!open,
        log_drawer_height_px: logHeightPx,
      });
    }
  }

  let stereoPrefs=null;
  async function loadUiSettings() {
    try {
      const s = await call("get_ui_settings");
      stereoPrefs=s||{};
      languages.init(call, s?.language).catch(console.warn);
      if (s && typeof s.log_drawer_height_px === "number") {
        logHeightPx = clampLogHeight(s.log_drawer_height_px);
      }
      applyLogHeight(logHeightPx, false);
      if (s && s.log_drawer_open) setLogDrawerOpen(true, false);
      else setLogDrawerOpen(false, false);
      if (s && s.log_cats && typeof s.log_cats === "object") {
        for (let ci = 0; ci < LOG_CATS.length; ci++) {
          const ck = LOG_CATS[ci];
          if (typeof s.log_cats[ck] === "boolean") logCatsOn[ck] = s.log_cats[ck];
        }
        syncLogCatButtons();
      }
      if (s && (s.log_console_mode === "all" || s.log_console_mode === "important")) {
        logConsoleMode = s.log_console_mode;
        if (els.logConsoleMode) els.logConsoleMode.value = logConsoleMode;
      }
    } catch (e) { stereoPrefs ||= {}; }
    logSettingsReady = true;
  }

  function syncLogCatButtons() {
    const box = els.logCatToggles;
    if (!box) return;
    const kids = box.querySelectorAll(".log-cat");
    for (let i = 0; i < kids.length; i++) {
      const btn = kids[i];
      const cat = btn.getAttribute("data-cat");
      btn.classList.toggle("on", logCatsOn[cat] !== false);
    }
  }

  function persistLogUiSettings(extra) {
    if (!logSettingsReady) return;
    const payload = Object.assign({
      log_cats: logCatsOn,
      log_console_mode: logConsoleMode,
    }, extra || {});
    call("set_ui_settings", payload);
  }

  // ---- read-only console selector (step 4b) -----------------------------

  const CONSOLE_STATE_TEXT = {
    off: "",
    connecting: localText("подключение…"),
    open: localText("консоль подключена"),
    busy: localText("переподключение…"),
    reconnect: localText("переподключение…"),
    stopped: "",
  };

  function consolePortsSignature(cons) {
    const ports = cons && cons.ports ? cons.ports : [];
    let s = "";
    for (let i = 0; i < ports.length; i++) {
      const p = ports[i];
      s += p.device + ":" + (p.vid_pid || "") + ":" + (p.bridge || "") + ";";
    }
    return s + "|" + ((cons && cons.auto_port) || "") + "|" +
      ((cons && cons.auto_reason) || "");
  }

  function selectConsoleValue(cons) {
    const sel = els.consoleSelect;
    if (!sel) return;
    const mode = cons ? String(cons.mode || "off") : "off";
    const port = cons ? String(cons.port || "") : "";
    const autoPort = (cons && cons.auto_port) || "";
    if (mode === "auto" && autoPort) sel.value = "auto";
    else if (mode === "manual" && port) sel.value = "port:" + port;
    else sel.value = "off";
    if (!sel.value) sel.value = "off";
  }

  /** Fill "Выкл / Авто / COMx" — real port names only, no native port. */
  function fillConsoleSelect(cons, focused) {
    const sel = els.consoleSelect;
    if (!sel) return;
    const keep = focused ? sel.value : null;
    sel.innerHTML = "";
    const off = document.createElement("option");
    off.value = "off";
    off.textContent = localText("Выкл");
    sel.appendChild(off);

    const autoPort = (cons && cons.auto_port) || "";
    const auto = document.createElement("option");
    auto.value = "auto";
    if (autoPort) {
      auto.textContent = localText("Авто");
      auto.title = localText("USB-UART мост: ") + autoPort;
    } else {
      auto.textContent = localText("Авто недоступно");
      auto.setAttribute("disabled", "disabled");
      auto.title = (cons && cons.auto_reason) || localText("USB-UART мост не найден");
    }
    sel.appendChild(auto);

    ((cons && cons.ports) || []).forEach(function (p) {
      const o = document.createElement("option");
      o.value = "port:" + p.device;
      o.textContent = p.device;
      const bits = [];
      if (p.vid_pid) bits.push(p.vid_pid);
      if (p.bridge) bits.push(p.bridge);
      if (p.description) bits.push(p.description);
      o.title = bits.join(" · ");
      sel.appendChild(o);
    });

    if (keep) sel.value = keep;
    else selectConsoleValue(cons);
    if (!sel.value) sel.value = "off";
  }

  function updateConsoleUi(st) {
    const cons = st && st.console ? st.console : null;
    const focused = document.activeElement === els.consoleSelect;
    const sig = consolePortsSignature(cons);
    if (els.consoleSelect) {
      // Rebuild only when the real port list changed (keeps focus/selection).
      if (sig !== consoleSig || !els.consoleSelect.options.length) {
        consoleSig = sig;
        fillConsoleSelect(cons, focused);
      } else if (!focused) {
        selectConsoleValue(cons);
      }
    }
    if (cons) {
      consoleChoice = cons.mode || "off";
      consolePort = cons.port || "";
    }
    const state = cons ? String(cons.state || "off") : "off";
    const running = !!(cons && cons.mode !== "off" &&
      (state === "open" || state === "connecting" || state === "busy" ||
       state === "reconnect"));
    if (els.consoleConnect) {
      els.consoleConnect.classList.toggle("hidden", running);
      els.consoleConnect.disabled = !cons || cons.mode === "off";
    }
    if (els.consoleDisconnect) {
      els.consoleDisconnect.classList.toggle("hidden", !running);
    }
    if (els.consoleStatus) {
      let text = "";
      if (state === "busy") text = localText("порт занят · переподключение…");
      else if (state === "reconnect") text = localText("переподключение…");
      else if (state === "connecting") text = localText("подключение…");
      else if (state === "open") {
        const p = cons.connected_port || cons.port || "";
        text = localText("консоль ") + p;
        if (cons.lines) text += " · " + cons.lines + localText(" стр.");
      }
      els.consoleStatus.textContent = text;
      els.consoleStatus.title = (cons && localText(cons.message)) || text;
      els.consoleStatus.className = "log-cons-status " + state;
    }
  }

  /** Modal overlay gate: every user-started connect goes through it. */
  function askConsoleConfirm() {
    return new Promise(function (resolve) {
      if (!els.consoleModal) {
        resolve(false);
        return;
      }
      consoleModalResolve = resolve;
      els.consoleModal.classList.remove("hidden");
      if (els.consoleModalOk) {
        try { els.consoleModalOk.focus(); } catch (e) { /* ignore */ }
      }
    });
  }

  function closeConsoleModal(ok) {
    if (els.consoleModal) els.consoleModal.classList.add("hidden");
    const r = consoleModalResolve;
    consoleModalResolve = null;
    if (r) r(!!ok);
  }

  function consoleModalOpen() {
    return !!(els.consoleModal && !els.consoleModal.classList.contains("hidden"));
  }

  async function connectConsoleFlow() {
    const val = (els.consoleSelect && els.consoleSelect.value) || "off";
    if (val === "off") return { ok: false, error: "off" };
    let mode = "off";
    let port = "";
    if (val === "auto") mode = "auto";
    else if (val.indexOf("port:") === 0) {
      mode = "manual";
      port = val.slice(5);
    }
    // Modal first, so the confirmation appears immediately on the click.
    const confirmed = await askConsoleConfirm();
    if (!confirmed) return { ok: false, error: "cancelled" };
    // Remember the choice (it also survives the next start; nothing opens then).
    try {
      await call("set_console_choice", mode, port);
    } catch (e) { /* ignore */ }
    let res = null;
    try {
      res = await call("connect_console");
    } catch (e) { /* ignore */ }
    try {
      const st = await call("get_state");
      if (st) applyState(st);
    } catch (e2) { /* ignore */ }
    return res || { ok: false };
  }

  function blockWritesAllowed(st) {
    if (!st || st.link_status !== "online" || !st.port_open) return false;
    const link = st.link;
    if (!link || !link.can_write) return false;
    return Number(link.role || 0) >= 2;
  }

  function createBlockToggle(section, name) {
    const head = section.querySelector(".strip-h");
    if (!head) return null;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "block-toggle";
    btn.addEventListener("click", function () {
      if (btn.disabled) return;
      if(section.togglePower) return section.togglePower();
      const live = lastState && lastState.block_live;
      const item = live && live.by_name && live.by_name[name];
      if (!item || !item.can_disable || !item.present) return;
      const pending = item.status === "pending" || item.status === "readback"
        || item.status === "ambiguous";
      const on = pending && item.pending != null
        ? !!Number(item.pending)
        : !!item.enabled;
      call("set_block", name, on ? 0 : 1);
    });
    head.appendChild(btn);
    return btn;
  }

  function paintBlockToggle(btn, item, catalogOk, authOk) {
    btn.classList.remove("on", "off", "pending", "rejected", "auto-off");
    if (!catalogOk || !item) {
      btn.disabled = true;
      btn.textContent = localText("н/д");
      btn.title = localText("каталог блоков недоступен");
      btn.dataset.blockState = "unavailable";
      return;
    }
    if (!authOk) {
      btn.disabled = true;
      btn.textContent = localText("н/д");
      btn.title = localText("нет права записи");
      btn.dataset.blockState = "unavailable";
      return;
    }
    const pending = (item.status === "pending" || item.status === "readback"
      || item.status === "ambiguous") && item.pending != null;
    const previewToggle = pending && !btn.closest?.('[data-strip="adaptive_eq"]');
    const manualOn = previewToggle ? !!Number(item.pending) : !!item.enabled;
    if (item.auto_off) btn.classList.add("auto-off");
    if (!item.present) {
      btn.disabled = true;
      btn.textContent = localText("нет");
      btn.title = localText("блок отсутствует");
      btn.dataset.blockState = "absent";
      return;
    }
    if (!item.can_disable) {
      btn.disabled = true;
      btn.textContent = manualOn ? localText("вкл") : localText("выкл");
      btn.title = item.auto_off ? localText("обязательный блок · автовыкл") : localText("обязательный блок");
      btn.dataset.blockState = "mandatory";
      btn.classList.add(manualOn ? "on" : "off");
      return;
    }
    if (localText(item.error_text) && !pending) {
      btn.disabled = false;
      btn.dataset.blockState = "rejected";
      btn.classList.add("rejected");
      btn.classList.add(manualOn ? "on" : "off");
      btn.textContent = manualOn ? localText("вкл") : localText("выкл");
      btn.title = localText(item.error_text);
      return;
    }
    if (pending) {
      btn.disabled = false;
      btn.dataset.blockState = "pending";
      btn.classList.add("pending");
      btn.textContent = manualOn ? localText("вкл…") : localText("выкл…");
      btn.title = localText(item.error_text) || (item.auto_off ? localText("ожидание · автовыкл") : localText("ожидание"));
      return;
    }
    btn.disabled = false;
    btn.dataset.blockState = "live";
    btn.textContent = manualOn ? localText("вкл") : localText("выкл");
    btn.title = item.auto_off
      ? localText("включено вручную · автовыкл")
      : (manualOn ? localText("включено вручную") : localText("выключено вручную"));
    btn.classList.add(manualOn ? "on" : "off");
  }

  function applyAuthoritativeBlocks(st) {
    const live = st && st.block_live;
    const catalogOk = !!(live && live.by_name);
    const authOk = blockWritesAllowed(st);
    const sections = document.querySelectorAll(".strip-model[data-strip]");
    for (let i = 0; i < sections.length; i++) {
      const section = sections[i];
      const name = section.dataset.strip;
      const item = catalogOk ? live.by_name[name] : null;
      let btn = section.querySelector(".block-toggle");
      if (!btn && item) btn = createBlockToggle(section, name);
      if (!btn) continue;
      if(section.syncPower) section.syncPower(st,btn);
      else if(section.classList.contains("absent")){
        btn.disabled=true;
        btn.textContent=localText("вкл");
        btn.title=languages.t("ncMissing");
      }else paintBlockToggle(btn, item, catalogOk, authOk);
    }
  }

  function armParamGesture(control) {
    paramGesture = control;
    const token = ++paramGestureToken;
    control._paramGestureToken = token;
    return token;
  }

  function disarmParamGesture(control, token) {
    if (control && control._paramGestureToken === token && paramGesture === control) {
      paramGesture = null;
    }
  }

  function liveItemForId(id) {
    const live = lastState && lastState.param_live;
    return live && live.by_id ? live.by_id[id] : null;
  }

  function snapshotFreshForLocal(item, loc) {
    if (!loc || !item) return true;
    if (item.epoch != null && loc.epoch != null && Number(item.epoch) !== Number(loc.epoch)) {
      return false;
    }
    if (item.session_id != null && loc.session_id != null
      && Number(item.session_id) !== Number(loc.session_id)) {
      return false;
    }
    return true;
  }

  function authoritativeIsStale(id, item) {
    const loc = paramLocalById[id];
    if (!loc || !item) return false;
    if (loc.preview != null && (item.generation == null || item.generation === undefined)
        && (item.status === "live" || item.status === "confirmed")
        && item.status !== "pending" && item.status !== "rejected") {
      return true;
    }
    var locGen = loc.gen != null && loc.gen !== undefined ? Number(loc.gen) : null;
    if (loc.preview != null && locGen == null
        && item.generation != null
        && (item.status === "live" || item.status === "confirmed")) {
      return true;
    }
    if (loc.preview != null && item.generation != null && locGen != null
        && Number(item.generation) !== locGen
        && (item.status === "live" || item.status === "confirmed")) {
      var snapVal = item.pending != null ? Number(item.pending) : Number(item.value);
      var agrees = Math.abs(snapVal - Number(loc.preview)) < 1e-6;
      if (!agrees) return true;
    }
    if (item.generation == null || item.generation === undefined) return false;
    if (!snapshotFreshForLocal(item, loc)) return true;
    if (locGen == null) return false;
    return locGen > Number(item.generation);
  }

  function awaitingBridgeReply(id, item, loc) {
    return !!(loc && loc.preview != null && item
      && (item.generation == null || item.generation === undefined)
      && (item.status === "live" || item.status === "confirmed"));
  }

  function paramContextForIntent(id) {
    const liveRoot = lastState && lastState.param_live;
    const liveItem = liveItemForId(id);
    const link = lastState && lastState.link;
    return {
      epoch: liveRoot && liveRoot.epoch != null ? Number(liveRoot.epoch) : null,
      session_id: liveItem && liveItem.session_id != null
        ? Number(liveItem.session_id)
        : (link && link.session_id != null ? Number(link.session_id) : null),
    };
  }

  function previewValueFromControl(row, control) {
    const meta = paramMetaFromRow(row);
    const metaP = { min: meta.min, max: meta.max, step: meta.step, scale: meta.scale };
    if (control.type === "range") {
      const raw = Number(control.value);
      return paramUsesLogScale(metaP)
        ? valueFromSliderPosition(raw, metaP)
        : quantizeParamValue(raw, meta.min, meta.max, meta.step);
    }
    if (control.tagName === "SELECT") return Number(control.value);
    return null;
  }

  function boolChipText(chip, value) {
    const off = chip.dataset.offText || localText("выкл");
    const on = chip.dataset.onText || localText("вкл");
    return Number(value) >= 0.5 ? on : off;
  }

  function paintParamError(row, item) {
    let err = row.querySelector(".perr");
    if (item && localText(item.error_text)) {
      if (!err) {
        err = document.createElement("span");
        err.className = "perr";
        row.appendChild(err);
      }
      err.textContent = localText(item.error_text);
      row.classList.add("param-bad");
      row.classList.remove("param-pending", "param-preview");
    } else if (err) {
      err.remove();
      row.classList.remove("param-bad");
    }
  }

  function paramWriteSettled(item) {
    return !!(item && (item.status === "live" || item.status === "confirmed"
      || item.status === "unchanged"));
  }

  function paintParamRowDisplay(row, item, options) {
    options = options || {};
    const id = row.dataset.id;
    const chipCtl = row.querySelector(".pchip:not(.enum)");
    const enumChip = row.querySelector(".pchip.enum");
    const control = row.querySelector("input, select");
    let editing = options.editing != null
      ? options.editing
      : ((control && paramGesture === control) || (chipCtl && paramGesture === chipCtl));
    let loc = paramLocalById[id];
    const waitBridgeEarly = awaitingBridgeReply(id, item, loc);
    const gesturing = editing
      || (control && paramGesture === control)
      || (chipCtl && paramGesture === chipCtl);
    if (loc && item && snapshotFreshForLocal(item, loc) && paramWriteSettled(item)
        && !waitBridgeEarly
        && loc.preview != null
        && loc.gen != null && item.generation != null
        && Number(loc.gen) === Number(item.generation)
        && Math.abs(Number(item.value) - Number(loc.preview)) < 1e-6) {
      const unchangedSettled = item.status === "unchanged";
      if (unchangedSettled || !gesturing) {
        if (!loc.compression) studioEvent(id,(unchangedSettled ? localText("без изменений · ") : localText("подтверждено · "))+(localText(item.text) ?? item.value));
        delete paramLocalById[id];
        loc = undefined;
      }
    }
    if (loc && item?.status==="rejected" && loc.gen!=null && !loc.loggedRejection &&
        Number(loc.gen)===Number(item.generation) && snapshotFreshForLocal(item,loc)) {
      loc.loggedRejection = true;
      studioEvent(id,localText("отказ · ")+(item.error || localText("изменение отклонено")));
    }
    const foreignSnap = !!(loc && item && !snapshotFreshForLocal(item, loc));
    const metaItem = foreignSnap && loc && loc.confirmedText != null
      ? Object.assign({}, item, { text: loc.confirmedText })
      : item;
    const showPending = item && (
      item.status === "pending" || item.status === "readback" || item.status === "ambiguous"
    );
    const locGenPaint = loc && loc.gen != null && loc.gen !== undefined ? Number(loc.gen) : null;
    const genMatchesOp = !loc || loc.preview == null || !item
      ? true
      : locGenPaint == null
      ? false
      : Number(item.generation) === locGenPaint
      || (Number(item.generation) > locGenPaint
        && (item.status === "live" || item.status === "confirmed")
        && Math.abs(Number(item.value) - Number(loc.preview)) < 1e-6);
    const authWins = !editing && item && item.generation != null && loc
      && snapshotFreshForLocal(item, loc)
      && genMatchesOp
      && Number(item.generation) >= Number(loc.gen)
      && !showPending
      && paramWriteSettled(item);
    if (authWins) {
      if (loc.gen != null && !loc.compression) studioEvent(id,localText("подтверждено · ")+(localText(item.text) ?? item.value));
      if (control && paramGesture === control) {
        disarmParamGesture(control, control._paramGestureToken);
      }
      if (chipCtl && paramGesture === chipCtl) {
        disarmParamGesture(chipCtl, chipCtl._paramGestureToken);
      }
      delete paramLocalById[id];
    }
    editing = options.editing != null
      ? options.editing
      : ((control && paramGesture === control) || (chipCtl && paramGesture === chipCtl));
    const staleAuth = item && authoritativeIsStale(id, item);
    const waitBridge = awaitingBridgeReply(id, item, loc);
    let preview = options.preview;
    if (preview == null && editing && control) preview = previewValueFromControl(row, control);
    if (preview == null && staleAuth && loc && loc.preview != null) preview = loc.preview;

    let sliderTarget = item ? item.value : null;
    if (showPending && item.pending != null && !staleAuth) sliderTarget = item.pending;
    if (staleAuth && preview != null) sliderTarget = preview;

    if (!editing && control && control.type === "range" && sliderTarget != null) {
      const meta = paramMetaFromRow(row);
      const metaP = { min: meta.min, max: meta.max, step: meta.step, scale: meta.scale };
      const pos = sliderPositionFromValue(Number(sliderTarget), metaP);
      control.value = String(pos);
    }
    if (!editing && control && control.tagName === "SELECT") {
      let selVal = item.value;
      if (showPending && item.pending != null && !staleAuth) {
        selVal = item.pending;
      } else if (staleAuth && preview != null) {
        selVal = preview;
      } else if (item.status === "rejected" || item.status === "live"
        || item.status === "confirmed") {
        selVal = item.value;
      }
      if (selVal != null) control.value = String(Math.round(Number(selVal)));
    }

    const inPreview = !authWins && (editing || waitBridge || (staleAuth && preview != null));
    if (chipCtl) {
      let chipVal = null;
      let metaMode = null;
      if (inPreview && preview != null) {
        chipVal = preview;
        const olderSnap = item && item.generation != null && loc
          && Number(loc.gen) > Number(item.generation);
        metaMode = (editing || !olderSnap) ? "preview" : "pending";
      } else if (showPending && item.pending != null && !staleAuth) {
        chipVal = item.pending;
        metaMode = "pending";
      } else if (staleAuth && loc && loc.preview != null && snapshotFreshForLocal(item, loc)) {
        chipVal = loc.preview;
        metaMode = "pending";
      }
      if (chipVal != null) {
        chipCtl.textContent = boolChipText(chipCtl, chipVal);
        chipCtl.classList.toggle("on", Number(chipVal) >= 0.5);
        chipCtl.classList.toggle("off", Number(chipVal) < 0.5);
        row.classList.toggle("param-preview", metaMode === "preview");
        row.classList.toggle("param-pending", metaMode === "pending");
        paintParamMetaLine(row, metaItem, { mode: metaMode, preview: chipVal });
        valClearChipRow(row);
      } else if (item) {
        chipCtl.textContent = localText(item.text);
        chipCtl.classList.toggle("on", Number(item.value) >= 0.5);
        chipCtl.classList.toggle("off", Number(item.value) < 0.5);
        row.classList.remove("param-preview", "param-pending");
        clearParamMeta(row);
      }
    } else if (enumChip && item && showPending && item.pending != null && !staleAuth) {
      const labels = (enumChip.title || "").split(" · ");
      const idx = Math.round(Number(item.pending));
      enumChip.textContent = labels[idx] || localText(item.text);
      row.classList.add("param-pending");
    } else if (enumChip && item) {
      enumChip.textContent = localText(item.text);
      row.classList.remove("param-pending", "param-preview");
    } else if (!row.querySelector(".pchip")) {
      if (inPreview && preview != null) {
        paintParamPreviewCell(row, item, preview);
      } else if (showPending && item.pending != null) {
        paintParamValueCell(row, item, true, item.pending);
      } else if (item) {
        paintParamValueCell(row, item, false, item.value);
      }
    }

    paintParamError(row, item);

    if (item && !inPreview && !showPending && item.status !== "rejected") {
      if (!loc || !staleAuth) delete paramLocalById[id];
    }
  }

  function valClearChipRow(row) {
    const val = row.querySelector(".pval");
    if (val) val.textContent = "";
  }

  function clearParamMeta(row) {
    const meta = row.querySelector(".pmeta");
    if (meta) meta.textContent = "";
    row.classList.remove("param-pending", "param-preview");
  }

  function paintParamMetaLine(row, item, info) {
    const metaRow = ensureParamMetaRow(row);
    metaRow.textContent = "";
    const pend = document.createElement("span");
    pend.className = "ppend";
    if (info.mode === "preview") {
      pend.textContent = localText("предпросмотр");
      row.classList.add("param-preview");
    } else {
      pend.textContent = localText("ждём запись");
      row.classList.add("param-pending");
    }
    metaRow.appendChild(pend);
    if (item && item.text != null) {
      const conf = document.createElement("span");
      conf.className = "pconf";
      const u0 = row.querySelector(".pval .punit");
      const u = u0 ? " " + u0.textContent : "";
      conf.textContent = localText(" в модуле ") + paramDisplay(row, localText(item.text)) + u;
      metaRow.appendChild(conf);
    }
  }

  function paintParamPreviewCell(row, item, preview) {
    const val = row.querySelector(".pval");
    if (!val) return;
    const u0 = val.querySelector(".punit");
    const unitCopy = u0 ? u0.textContent : "";
    row.classList.add("param-preview");
    row.classList.remove("param-pending");
    const main = formatParamNumber(row, preview);
    val.textContent = "";
    const mainNode = document.createElement("span");
    mainNode.className = "pnum";
    mainNode.textContent = main;
    val.appendChild(mainNode);
    if (unitCopy) {
      const unit = document.createElement("span");
      unit.className = "punit";
      unit.textContent = unitCopy;
      val.appendChild(unit);
    }
    const locPv = paramLocalById[row && row.dataset.id];
    const metaRow = locPv && locPv.confirmedText != null
      ? Object.assign({}, item, { text: locPv.confirmedText })
      : item;
    paintParamMetaLine(row, metaRow, { mode: "preview", preview: preview });
  }

  function applyAuthoritativeParams(st) {
    const live = st && st.param_live;
    if (!live || !live.by_id) {
      els.strips.syncPeaks?.(st);
      return;
    }
    const rows = document.querySelectorAll("#strips .prow[data-id]");
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      const id = row.dataset.id;
      const item = live.by_id[id];
      if (!item) continue;
      paintParamRowDisplay(row, item, {});
    }
    syncMultiband(document.querySelector('#strips [data-strip="multiband"]'),live.by_id["multiband.quality"]);
    els.strips.querySelector('[data-strip="adaptive_eq"]')?.syncAdaptive?.(live.by_id);
    syncMono(els.strips.querySelector('[data-strip="mono"]'), live.by_id);
    els.strips.syncCards?.();
    els.strips.syncPeaks?.(st);
    syncAgc(document.querySelector('#strips [data-strip="agc2"]'),live.by_id["agc2.mode"]);
    studioSync(document.querySelector('section[data-strip="tone"]'));
  }

  function applyState(st) {
    lastState = st;
    if (about?.open) refreshAbout();
    if (st.demo) {
      els.demoBadge.classList.remove("hidden");
      els.demoPanel.classList.remove("hidden");
    } else {
      els.demoBadge.classList.add("hidden");
      els.demoPanel.classList.add("hidden");
    }
    fillPorts(st);
    setConnection(st);
    window.presetDemo.update(st);
    applyLoadBadge(st);
    applyBypassUi(st);
    applyEqCurve(st);
    applyAuthoritativeParams(st);
    const toneSec = document.querySelector('section[data-strip="tone"]');
    if (toneSec) {
      syncFilterPanels(toneSec, st.param_live);
      layoutToneEqPanel(toneSec);
    }
    applyAuthoritativeBlocks(st);
    formatBadge(st.format);
    if (!st.port_open || st.link_status === "offline") {
      paramGesture = null;
      Object.keys(paramLocalById).forEach(function (k) { delete paramLocalById[k]; });
      blankMeters();
      applyWidgetMeters(null);
    }
    applyVolumeUi(st.volume_ui || null);
    updateLogTitle(st);
    updateConsoleUi(st);
    updateLogConsoleNow(st);
    // The model itself is not in the polled state (only a summary), so this only
    // decides whether to ask for it; see pollModel().
    if (Object.prototype.hasOwnProperty.call(st, "model")) {
      applyModelSummary(st.model);
      const waiting = !st.model && st.connected && !st.link?.proto;
      if (!waiting) {
        clearTimeout(els.strips._fallback);
        els.strips._fallback = null;
        els.strips.classList.remove("legacy");
      } else if (!els.strips._fallback) {
        els.strips._fallback = setTimeout(()=> {
          if (!lastState?.model && lastState?.connected) els.strips.classList.add("legacy");
        }, 4000);
      }
      els.strips.dataset.wait = st.model || st.connected ? localText("Загрузка параметров DSP…") : localText("Ожидание устройства…");
    }
  }

  // ---- columns from the v0.1 model (step 2-2, read-only) ----------------

  /** Highest model epoch already rendered. -1 = nothing rendered yet. */
  let modelEpoch = -1;
  /** Per-column "Показать дополнительно" state, by slot name. */
  let advShown = {};
  /** The strips element's step-4a children, kept to restore the neutral look. */
  let neutralStrips = null;
  let modelRequestInFlight = false;

  /**
   * Decide from the polled summary whether the columns must change.
   *
   * A summary of null means "no model": v0 firmware, no answer, or a reconnect.
   * That must go back to the untouched step-4a layout, including dropping any
   * values from the previous model — no stale numbers may survive.
   */
  function applyModelSummary(summary) {
    if (!summary) {
      if (modelEpoch !== -1) {
        modelEpoch = -1;
        advShown = {};
        restoreNeutralStrips();
      }
      return;
    }
    if (summary.epoch === modelEpoch) return; // nothing new; nothing to fetch
    pollModel();
  }

  /** Step-4a `data-strip` on a node when the model's slot name differs. */
  const NEUTRAL_STRIP_KEY = {
    tone: "eq",
    multiband: "mb",
    limiter: "lim",
  };

  function neutralStripKey(slotName) {
    return NEUTRAL_STRIP_KEY[slotName] || slotName;
  }

  function keepNeutralStrips() {
    if (neutralStrips) return;
    const strips = els.strips;
    if (!strips) return;
    neutralStrips = Array.prototype.slice.call(strips.children);
    stampNeutralKeys();
  }

  /** Frozen step-4a identity; `data-strip` may change while a model is shown. */
  function stampNeutralKeys() {
    if (!neutralStrips) return;
    for (let i = 0; i < neutralStrips.length; i++) {
      const node = neutralStrips[i];
      if (!node.dataset.neutralKey) {
        node.dataset.neutralKey = node.dataset.strip || "";
      }
    }
  }

  function restoreNeutralStrips() {
    const strips = els.strips;
    if (!strips) return;
    // Re-insert the original nodes in their original order (they were detached,
    // not cloned, so all their listeners and live meter elements survive).
    strips.classList.remove("studio","sg-editing");
    strips.onclick = strips.onkeydown = null;
    strips.innerHTML = "";
    if (neutralStrips) {
      for (let i = 0; i < neutralStrips.length; i++) {
        const node = neutralStrips[i];
        // The Output strip gains the model's list/badge in place; strip that
        // back off so the neutral look is exactly step 4a again.
        stripModelAdditions(node);
        restoreNeutralChrome(node);
        node.classList.remove("strip-model", "strip-generic", "generic");
        delete node.dataset.slot;
        if (node.dataset.neutralKey) node.dataset.strip = node.dataset.neutralKey;
        const nk = node.dataset.neutralKey || node.dataset.strip || "";
        if (nk === "eq" || nk === "agc2" || nk === "mb" || nk === "lim") {
          node.classList.add("disabled-block");
        }
        strips.appendChild(node);
      }
    }
    const note = document.getElementById("modelNote");
    if (note) note.remove();
    delete window.__pultModel;
    setStripsColumns(false);
  }

  /** Remove the model-only parts a reused node may have gained. */
  function stripModelAdditions(node) {
    if (!node || !node.querySelectorAll) return;
    node.inert = false;
    node.onclick = null;
    node.classList.remove("sg-editor");
    restoreOutputPlaceholders(node);
    node._quick?.(true);
    delete node._quick;
    delete node._syncCompression;
    delete node._compressing;
    const extra = node.querySelectorAll(".sg-quick, .sg-open, .plist, .adv-toggle, .gen-note, .ro-badge, .block-toggle");
    for (let i = 0; i < extra.length; i++) extra[i].remove();
    // Unwrap .out-fixed so the step-4a flex layout applies again.
    const fixed = node.querySelectorAll(":scope > .out-fixed, :scope > .meter-fixed, :scope > .eq-fixed");
    for (let i = 0; i < fixed.length; i++) {
      const box = fixed[i];
      while (box.firstChild) node.insertBefore(box.firstChild, box);
      box.remove();
    }
    node._sgGraph?.dispose();
    if (node._toneInModel) {
      for (const part of node.querySelectorAll(".eq-detail,.eq-controls")) part.remove();
      node._toneInModel = null;
      node._toneSwapped = null;
    }
  }

  /**
   * Put the step-4a placeholder toggles back where a model control replaced them.
   *
   * The neutral look must return exactly, so the placeholders are recreated from
   * the same shape index.html uses (`<label class="sw"><input type="checkbox"
   * disabled /><span></span> Text</label>`) — nothing here is a new design.
   */
  function restoreOutputPlaceholders(node) {
    if (!node || !node.querySelector) return;
    if (!node.querySelector(".placeholder-swap")) return;
    const swaps = node.querySelectorAll(".placeholder-swap");
    for (let i = 0; i < swaps.length; i++) swaps[i].remove();
    const toggles = node.querySelector(".out-toggles");
    if (!toggles || toggles.querySelector(".sw")) return;
    [localText("Нормализация"), localText("Тонкомпенсация"), localText("Ночной режим")].forEach(function (text) {
      const label = document.createElement("label");
      label.className = "sw";
      const input = document.createElement("input");
      input.type = "checkbox";
      input.disabled = true;
      const knob = document.createElement("span");
      label.appendChild(input);
      label.appendChild(knob);
      label.appendChild(document.createTextNode(" " + text));
      toggles.appendChild(label);
    });
  }

  /** Five equal columns (model) vs. the tuned step-4a ratios (neutral). */
  function setStripsColumns(fromModel) {
    if (!els.strips) return;
    els.strips.classList.toggle("from-model-columns", !!fromModel);
  }

  async function pollModel() {
    if (stopping) return;
    if (modelRequestInFlight) return;
    modelRequestInFlight = true;
    let res = null;
    try {
      res = await call("get_model", modelEpoch);
    } catch (e) { /* survive */ }
    modelRequestInFlight = false;
    if (!res) return;
    if (res.changed === false) {
      // The epoch the bridge holds is the one already on screen.
      if (typeof res.epoch === "number") modelEpoch = res.epoch;
      return;
    }
    renderModel(res);
  }

  function fmtNum(v, decimals) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    const n = Number(v);
    let t = n.toFixed(decimals);
    if (t.charAt(0) === "-" && Number(t) === 0) t = t.slice(1);
    return t;
  }

  const PARAM_SCALE_LOG = 1;

  function logScaleOk(min, max) {
    const lo = Number(min);
    const hi = Number(max);
    return lo > 0 && hi > 0 && hi > lo && isFinite(lo) && isFinite(hi);
  }

  function paramUsesLogScale(p) {
    return Number(p.scale) === PARAM_SCALE_LOG && logScaleOk(p.min, p.max);
  }

  function quantizeParamValue(v, min, max, step) {
    let n = Number(v);
    if (!isFinite(n)) return Number(min);
    const st = Number(step);
    if (st > 0) {
      const lo = Number(min);
      n = lo + Math.round((n - lo) / st) * st;
    }
    return Math.max(Number(min), Math.min(Number(max), n));
  }

  /** Normalized 0..1 for log sliders; physical value for linear sliders. */
  function sliderPositionFromValue(value, p) {
    const min = Number(p.min);
    const max = Number(p.max);
    if (value === null || value === undefined || !isFinite(Number(value))) {
      return paramUsesLogScale(p) ? 0 : min;
    }
    const v = quantizeParamValue(Number(value), min, max, p.step);
    if (paramUsesLogScale(p)) {
      return Math.log(v / min) / Math.log(max / min);
    }
    return v;
  }

  function valueFromSliderPosition(pos, p) {
    const min = Number(p.min);
    const max = Number(p.max);
    let t = Number(pos);
    if (!isFinite(t)) t = 0;
    t = Math.max(0, Math.min(1, t));
    let v = paramUsesLogScale(p) ? min * Math.pow(max / min, t) : t;
    return quantizeParamValue(v, min, max, p.step);
  }

  function paramMetaFromRow(row) {
    return {
      min: Number(row.dataset.min),
      max: Number(row.dataset.max),
      step: Number(row.dataset.step || 0),
      scale: Number(row.dataset.scale || 0),
    };
  }

  function paramDecimalsFromRow(row) {
    const meta = paramMetaFromRow(row);
    return paramDecimals({
      min: meta.min,
      max: meta.max,
      step: meta.step,
    });
  }

  function paramDisplay(row, text) {
    return row.dataset.id?.startsWith("adaptive_eq.") && document.documentElement.lang === "ru"
      ? String(text).replace(/(\d)\.(\d)/, "$1,$2") : text;
  }

  function formatParamNumber(row, value) {
    return paramDisplay(row, fmtNum(value, paramDecimalsFromRow(row)));
  }

  function ensureParamMetaRow(row) {
    let meta = row.querySelector(".pmeta");
    if (!meta) {
      meta = document.createElement("div");
      meta.className = "pmeta";
      row.appendChild(meta);
    }
    return meta;
  }

  function paintParamValueCell(row, item, showPending, shown) {
    const val = row.querySelector(".pval");
    if (!val || row.querySelector(".pchip")) return;
    const u0 = val.querySelector(".punit");
    const unitCopy = u0 ? u0.textContent : "";
    const meta = row.querySelector(".pmeta");
    if (showPending && item.pending != null) {
      row.classList.add("param-pending");
      const main = formatParamNumber(row, item.pending);
      val.textContent = "";
      const mainNode = document.createElement("span");
      mainNode.className = "pnum";
      mainNode.textContent = main;
      val.appendChild(mainNode);
      if (unitCopy) {
        const unit = document.createElement("span");
        unit.className = "punit";
        unit.textContent = unitCopy;
        val.appendChild(unit);
      }
      const metaRow = ensureParamMetaRow(row);
      metaRow.textContent = "";
      const pend = document.createElement("span");
      pend.className = "ppend";
      pend.textContent = localText("ждём запись");
      metaRow.appendChild(pend);
      if (item.text != null) {
        const conf = document.createElement("span");
        conf.className = "pconf";
        const u = unitCopy ? " " + unitCopy : "";
        conf.textContent = localText(" в модуле ") + paramDisplay(row, localText(item.text)) + u;
        metaRow.appendChild(conf);
      }
    } else {
      row.classList.remove("param-pending");
      if (meta) meta.textContent = "";
      if (item.text != null) {
        val.textContent = "";
        const mainNode = document.createElement("span");
        mainNode.className = "pnum";
        mainNode.textContent = paramDisplay(row, localText(item.text));
        val.appendChild(mainNode);
        if (unitCopy) {
          const unit = document.createElement("span");
          unit.className = "punit";
          unit.textContent = unitCopy;
          val.appendChild(unit);
        }
      }
    }
  }

  async function sendParam(id, value, control, compression) {
    if(id.startsWith("stereo.") && control?.closest(".nc-locked")) return;
    const token = control && control._paramGestureToken;
    const ctx = paramContextForIntent(id);
    const liveAtSend = liveItemForId(id);
    const intent = {
      gen: null,
      preview: value,
      control: control,
      token: token,
      epoch: ctx.epoch,
      session_id: ctx.session_id,
      confirmedText: liveAtSend && liveAtSend.text != null ? liveAtSend.text : null,
    };
    paramLocalById[id] = intent;
    intent.compression = compression;
    if (!compression) studioEvent(id,localText("запрос · ")+Number(Number(value).toFixed(4)));
    let res;
    try {
      res = await call("set_param", id, value, ...(compression ? [compression] : []));
    } catch (e) {
      res = { ok: false, reason: "exception" };
    }
    const cur = paramLocalById[id];
    // An offline reset or a newer write invalidates this particular request.
    if (cur !== intent) {
      return res;
    }
    if (res && res.generation != null) {
      if (cur && cur.gen != null && Number(res.generation) < Number(cur.gen)) {
        return res;
      }
      intent.gen = Number(res.generation);
      paramLocalById[id] = intent;
    }
    if (res && res.ok === false) {
      studioEvent(id,localText("отказ · ")+(res.reason || localText("нет ответа")));
      disarmParamGesture(control, token);
      delete paramLocalById[id];
      try {
        const st = await call("get_state");
        if (st) applyState(st);
      } catch (e) { /* survive */ }
      const row = control && control.closest(".prow");
      let item = liveItemForId(id);
      if (row && item && item.status !== "rejected" && res.reason) {
        item = Object.assign({}, item, {
          status: "rejected",
          error: res.reason,
          error_text: localText(PARAM_REASON_TEXT[res.reason]) || res.reason,
        });
        paintParamRowDisplay(row, item, {});
      }
    }
    return res;
  }

  function paramDecimals(p) {
    if (p.step > 0) {
      let d = 0;
      let s = p.step;
      while (d < 2 && Math.abs(s - Math.round(s)) > 1e-9) { s *= 10; d += 1; }
      return d;
    }
    const span = Math.abs(p.max - p.min);
    if (span >= 100) return 0;
    if (span >= 10) return 1;
    return 2;
  }

  /** Shown when the contract forbids a write (role, READ_ONLY, hidden, service). */
  const READ_ONLY_TIP = "Только чтение: эту настройку пульт не отправляет";
  const WRITE_TIP = "Уходит в модуль; на экране остаётся ответ PARAM";

  function buildParamRow(p) {
    const row = document.createElement("div");
    row.className = "prow";
    row.dataset.id = p.id;
    row.dataset.advanced = p.advanced ? "1" : "0";
    row.dataset.scale = String(p.scale == null ? 0 : p.scale);
    row.dataset.min = String(p.min);
    row.dataset.max = String(p.max);
    row.dataset.step = String(p.step == null ? 0 : p.step);
    if (p.value === null || p.value === undefined) row.classList.add("unknown");

    const lab = document.createElement("span");
    lab.className = "plab" + (p.has_label ? "" : " no-label") +
      (p.advanced ? " adv-mark" : "");
    lab.textContent = localText(p.name);
    lab.dataset.sourceLabel = p.name;
    lab.title = p.id;
    row.appendChild(lab);

    const ctl = document.createElement("span");
    ctl.className = "pctl";
    row.appendChild(ctl);

    const val = document.createElement("span");
    val.className = "pval";
    row.appendChild(val);

    const locked = p.read_only !== false;
    if (p.type === 2) {
      const on = p.value !== null && p.value !== undefined && Number(p.value) >= 0.5;
      const chip = document.createElement("span");
      chip.className = "pchip " + (p.value === null ? "" : (on ? "on" : "off"));
      if (!locked) chip.classList.add("live");
      chip.textContent = p.text;
      chip.setAttribute("aria-disabled", locked ? "true" : "false");
      chip.tabIndex = locked ? -1 : 0;
      chip.dataset.offText = on ? localText("выкл") : p.text;
      chip.dataset.onText = on ? p.text : localText("вкл");
      if (!locked) {
        function toggleBoolChip() {
          const currently = chip.classList.contains("on");
          const next = currently ? 0 : 1;
          armParamGesture(chip);
          chip.classList.toggle("on", next >= 0.5);
          chip.classList.toggle("off", next < 0.5);
          chip.textContent = boolChipText(chip, next);
          const row = chip.closest(".prow");
          if (row) {
            const item = liveItemForId(p.id);
            paintParamRowDisplay(row, item, { editing: true, preview: next });
          }
          sendParam(p.id, next, chip);
        }
        chip.addEventListener("click", toggleBoolChip);
        chip.addEventListener("blur", function () {
          disarmParamGesture(chip, chip._paramGestureToken);
        });
        chip.addEventListener("keydown", function (ev) {
          if (ev.key === " " || ev.key === "Enter") {
            ev.preventDefault();
            toggleBoolChip();
          }
        });
      }
      ctl.appendChild(chip);
      val.textContent = "";
    } else if (p.type === 3) {
      if (locked) {
        const chip = document.createElement("span");
        chip.className = "pchip enum";
        chip.textContent = p.text;
        chip.title = (p.enum && p.enum.length ? p.enum.join(" · ") + "\n" : "") + localText(READ_ONLY_TIP);
        chip.setAttribute("aria-disabled", "true");
        chip.tabIndex = -1;
        ctl.appendChild(chip);
      } else {
        const sel = document.createElement("select");
        sel.className = "pselect";
        const items = p.enum || [];
        for (let n = 0; n < items.length; n++) {
          const opt = document.createElement("option");
          opt.value = String(n);
          opt.dataset.enumKey = items[n];
          opt.textContent = items[n];
          if (p.value != null && Math.round(Number(p.value)) === n) opt.selected = true;
          sel.appendChild(opt);
        }
        sel.addEventListener("pointerdown", function () { armParamGesture(sel); });
        sel.addEventListener("change", function () {
          const v = Number(sel.value);
          const row = sel.closest(".prow");
          if (row) {
            const item = liveItemForId(p.id);
            paintParamRowDisplay(row, item, { editing: true, preview: v });
          }
          sendParam(p.id, v, sel);
        });
        sel.addEventListener("blur", function () {
          disarmParamGesture(sel, sel._paramGestureToken);
        });
        ctl.appendChild(sel);
      }
      val.textContent = "";
    } else {
      const input = document.createElement("input");
      input.type = "range";
      input.disabled = locked;
      input.tabIndex = locked ? -1 : 0;
      if (locked) input.setAttribute("aria-readonly", "true");
      else input.classList.add("live");
      const useLog = paramUsesLogScale(p);
      input.min = useLog ? "0" : String(p.min);
      input.max = useLog ? "1" : String(p.max);
      input.step = useLog ? "any" : (p.step > 0 ? String(p.step) : "any");
      input.dataset.logScale = useLog ? "1" : "0";
      const startPos = sliderPositionFromValue(
        p.value === null || p.value === undefined ? p.min : p.value, p
      );
      input.value = String(startPos);
      if (!locked) {
        function endParamGesture() {
          disarmParamGesture(input, input._paramGestureToken);
        }
        input.addEventListener("pointerdown", function () { armParamGesture(input); });
        input.addEventListener("pointerup", endParamGesture);
        input.addEventListener("pointercancel", endParamGesture);
        input.addEventListener("change", endParamGesture);
        input.addEventListener("blur", endParamGesture);
        input.addEventListener("input", function () {
          const raw = Number(input.value);
          const sent = useLog ? valueFromSliderPosition(raw, p) : quantizeParamValue(
            raw, p.min, p.max, p.step
          );
          const row = input.closest(".prow");
          if (row) {
            const item = liveItemForId(p.id);
            paintParamRowDisplay(row, item, { editing: true, preview: sent });
          }
          sendParam(p.id, sent, input);
          studioSync(input.closest('section[data-strip="tone"]'));
        });
      }
      ctl.appendChild(input);
      val.textContent = p.text;
      if (localText(p.unit)) {
        const u = document.createElement("span");
        u.className = "punit";
        u.textContent = localText(p.unit);
        val.appendChild(u);
      }
    }
    // The range is part of "shown": the tooltip carries min…max and the step,
    // which is what a disabled slider cannot say by itself.
    row.makeTooltip = () => parameterTooltip(p);
    row.title = row.makeTooltip();
    return row;
  }

  // Rebuild the whole tooltip from the descriptor, including units and step.
  document.addEventListener("languagechange-ui", () => {
    for (const row of document.querySelectorAll(".prow")) {
      if (!row.makeTooltip) continue;
      row.title = row.makeTooltip();
      for (const el of row.querySelectorAll('.plab[title], input[type="range"][title]')) {
        el.title = row.title;
      }
    }
    for (const input of document.querySelectorAll(".sg-number")) {
      if (input.makeTooltip) input.title = input.makeTooltip();
    }
  });

  function parameterTooltip(p) {
    const dec = paramDecimals(p);
    const help = studioParamHint(p.id);
    let title = localText(p.name) + " · " + p.id + "\n" +
      fmtNum(p.min, dec) + " … " + fmtNum(p.max, dec) +
      (localText(p.unit) ? " " + localText(p.unit) : "") +
      (p.step > 0 ? localText(" · шаг ") + fmtNum(p.step, dec) : "") +
      "\n" + (p.read_only !== false ? localText(READ_ONLY_TIP) : localText(WRITE_TIP)) +
      (p.requires_restart ? "\n" + languages.t("ui.takes.effect.after.the.module.restarts", "новое значение вступит после перезагрузки модуля") : "") +
      (p.protected ? "\n" + languages.t("ui.only.the.device.can.confirm.limiter", "лимитер и выход подтверждает только модуль") : "");
    if (help) title += "\n\n"+help;
    return title;
  }

  /**
   * A parameter the local table knows for this slot but the model does not
   * contain. Shown neutrally (§ step-4a "unknown"), never as a live control, so
   * the strip does not silently lose a row when a build drops a parameter.
   */
  function buildUnknownRow(entry) {
    const row = document.createElement("div");
    row.className = "prow unknown";
    row.dataset.id = entry.id;
    row.dataset.advanced = "0";
    row.dataset.missing = "1";
    const lab = document.createElement("span");
    lab.className = "plab" + (entry.name === entry.id ? " no-label" : "");
    lab.textContent = localText(entry.name);
    lab.title = entry.id;
    row.appendChild(lab);
    const ctl = document.createElement("span");
    ctl.className = "pctl";
    const chip = document.createElement("span");
    chip.className = "pchip";
    chip.textContent = localText("нет в модели");
    ctl.appendChild(chip);
    row.appendChild(ctl);
    const val = document.createElement("span");
    val.className = "pval";
    val.textContent = "—";
    row.appendChild(val);
    row.makeTooltip = () => entry.id + "\n" + languages.t("ui.parameter.not.reported.by.the.module", "модуль не прислал этот параметр\nтолько чтение");
    row.title = row.makeTooltip();
    return row;
  }

  /** The parameter list for a column, including "нет в модели" rows.
   *
   * `skip` holds parameters already rendered elsewhere (the Output column puts
   * a parameter into its step-4a placeholder instead of the list), so no
   * parameter can appear twice.
   */
  function buildParamList(col, skip) {
    const list = document.createElement("div");
    list.className = "plist";
    const present = {};
    for (let i = 0; i < col.params.length; i++) {
      const p = col.params[i];
      present[p.id] = true;
      if (skip && skip[p.id]) continue;
      list.appendChild(buildParamRow(p));
    }
    // A parameter this slot is expected to have (it has a label) but the model
    // does not contain: show it neutrally instead of dropping the row.
    const expected = (col.expected || []);
    let missing = 0;
    for (let i = 0; i < expected.length; i++) {
      if (present[expected[i].id]) continue;
      list.appendChild(buildUnknownRow(expected[i]));
      missing += 1;
    }
    if (missing) list.title = missing + localText(" параметр(ов) нет в модели");
    return list;
  }

  /** Per-column "Дополнительно" control; null when the column has none. */
  function buildAdvancedToggle(col, section) {
    if (!col.advanced_count) return null;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "adv-toggle";
    btn.setAttribute("aria-expanded", "false");
    const chev = document.createElement("span");
    chev.className = "adv-chev";
    chev.textContent = "▸";
    btn.appendChild(chev);
    const txt = document.createElement("span");
    txt.textContent = localText("Дополнительно");
    btn.appendChild(txt);
    const cnt = document.createElement("span");
    cnt.className = "adv-count";
    cnt.textContent = String(col.advanced_count);
    btn.appendChild(cnt);
    btn.addEventListener("click", function () {
      toggleAdvanced(col.slot_name, section, btn);
    });
    return btn;
  }

  /**
   * Render one column from a model column. A column the pult has no design for
   * (`known === false`) gets the same generic list, marked as such — a new block
   * type still shows its grouped parameters instead of disappearing.
   */
  function buildColumn(col) {
    const section = document.createElement("section");
    section.className = "strip strip-model" + (col.known ? "" : " strip-generic generic");
    section.dataset.strip = col.slot_name;
    section.dataset.slot = String(col.slot);

    const head = document.createElement("header");
    head.className = "strip-h";
    const h2 = document.createElement("h2");
    h2.textContent = localText(col.title);
    h2.title = col.slot_name;
    head.appendChild(h2);
    // Read-only badge instead of the step-4a CPU/toggle/gear cluster: there is
    // nothing to switch off and no settings screen in this step.
    const ro = document.createElement("span");
    ro.className = "cpu-badge ro-badge" + (col.read_only ? " is-readonly" : "");
    ro.textContent = col.read_only ? localText("только чтение") : localText("управление");
    ro.title = col.read_only ? localText(READ_ONLY_TIP) : localText(WRITE_TIP);
    head.appendChild(ro);
    if (col.block && col.block.can_disable && !col.read_only) {
      const btn = createBlockToggle(section, col.slot_name);
      if (btn) {
        btn.classList.add(col.block.enabled ? "on" : "off");
        btn.textContent = col.block.enabled ? localText("вкл") : localText("выкл");
        btn.title = localText(WRITE_TIP);
      }
    }
    section.appendChild(head);

    const sep = document.createElement("div");
    sep.className = "strip-sep";
    section.appendChild(sep);

    if (!col.known) {
      const note = document.createElement("div");
      note.className = "gen-note";
      note.textContent = localText("новый блок · ") + col.slot_name;
      note.title = localText("Пульт не знает этот блок; параметры показаны как есть");
      section.appendChild(note);
    }

    section.appendChild(buildParamList(col));
    if (col.slot_name === "mono") setupMono(section);
    if (col.slot_name === "adaptive_eq") {
      setupAdaptive(section,col);
      return section;
    }
    const adv = buildAdvancedToggle(col, section);
    if (adv) section.appendChild(adv);
    applyAdvancedVisibility(col.slot_name, section);
    return section;
  }

  function applyAdvancedVisibility(slotName, section) {
    const show = slotName==="out" || slotName==="limiter" || slotName==="multiband" && !!section.querySelector(".mb-rack") || !!advShown[slotName];
    const rows = section.querySelectorAll(".plist .prow");
    for (let i = 0; i < rows.length; i++) {
      if (rows[i].dataset.advanced === "1") rows[i].classList.toggle("hidden", !show);
    }
  }

  function toggleAdvanced(slotName, section, btn) {
    advShown[slotName] = !advShown[slotName];
    btn.setAttribute("aria-expanded", advShown[slotName] ? "true" : "false");
    applyAdvancedVisibility(slotName, section);
  }

  // Keep the original strip in #strips so existing parameter, meter and
  // EQ_CURVE subscribers keep their single, authoritative DOM target.

  // Move the existing model controls, preserving all listeners and pending state.
  function studioQuick(card) {
    const ids = {tone:["tone.tilt_on","tone.tilt_gain"],agc2:["agc2.amount"],
      limiter:["limiter.ceiling_db"]}[card.dataset.strip];
    if (!ids && card.dataset.strip!=="multiband") return;
    const strip = document.createElement("div");
    strip.className = "sg-quick";
    const moved = [];
    for (const id of ids || []) {
      const row = card.querySelector('.prow[data-id="'+id+'"]');
      if (!row) continue;
      const marker = document.createComment(id);
      row.before(marker);
      const label = id === "tone.tilt_gain" && row.querySelector(".plab");
      moved.push({row,marker,label,caption:label && label.textContent});
    }
    card.append(strip);
    if (!ids) studioCompression(card,strip);
    card._quick = open => {
      for (const {row,marker,label,caption} of moved) {
        if (label) label.textContent = open ? caption : "Tilt";
        if (open) marker.after(row);
        else strip.append(row);
      }
    };
    card._quick(false);
  }

  // Compression is the negative mean threshold offset. Move all active
  // thresholds equally, limiting the common delta before the first write.
  function studioCompression(card,host) {
    const controls = Array.from(card.querySelectorAll(".mb-offset input[type=range]"));
    if (!controls.length) return;
    host.innerHTML = '<div class="sg-compression"><label for="sgComp">Compression</label><input id="sgComp" type="range" disabled><output>—</output><small role="status"></small></div>';
    const slider = host.querySelector("input"), out = host.querySelector("output");
    const note = host.querySelector("small");
    host.title = localText("Вправо — больше сжатия. Пороги активных полос снижаются на одинаковое число дБ.");
    let drag;
    function snapshot() {
      const q = liveItemForId("multiband.quality");
      if (!host.isConnected || !blockWritesAllowed(lastState) || !paramWriteSettled(q)) return;
      const name = card.querySelector(".mb-quality select")?.options[q.value]?.dataset.enumKey;
      const n = ({eco:3,normal:4,hq:6})[name];
      if (!n) return;
      const bands = [];
      for (let i=1;i<=n;i++) {
        const id = "multiband.thr_"+i+"_ofs_db";
        const el = controls.find(c=>c.closest(".prow").dataset.id===id);
        const item = liveItemForId(id);
        if (!el || el.disabled || !paramWriteSettled(item) || !Number.isFinite(item.value)) return;
        bands.push({id,el,value:item.value,min:+el.min,max:+el.max,step:+el.step});
      }
      const step = bands[0].step;
      if (!(step>0) || bands.some(b=>b.step!==step)) return;
      const mean = -bands.reduce((a,b)=>a+b.value,0)/n;
      return {bands,step,mean,key:[q.session_id,q.epoch,q.value,q.generation].join("/")};
    }
    const show = v=>{out.textContent=Number(v).toFixed(1)+" dB";};
    function sync() {
      if (drag || card._compressing) return;
      const s = snapshot();
      slider.disabled = !s;
      if (!s) {out.textContent="—";return;}
      slider.min = Math.ceil(Math.max(...s.bands.map(b=>b.value-b.max))/s.step-1e-4);
      slider.max = Math.floor(Math.min(...s.bands.map(b=>b.value-b.min))/s.step+1e-4);
      slider.value = 0;
      slider.disabled = slider.min===slider.max;
      show(s.mean);
    }
    card._syncCompression = sync;
    // Chromium can deliver pointerdown even while the range is disabled.
    slider.onpointerdown = ()=>{
      if (!slider.disabled && !card._compressing) drag=snapshot();
    };
    slider.oninput = ()=>{
      if (card._compressing) return;
      drag ||= snapshot();
      if (drag) show(drag.mean+slider.valueAsNumber*drag.step);
    };
    const cancel = ()=>{drag=null;sync();};
    slider.onpointercancel = slider.onblur = cancel;
    slider.onpointerup = ()=>{if (drag && !slider.valueAsNumber) cancel();};
    slider.onchange = async ()=>{
      const start = drag;
      const delta = slider.valueAsNumber*(start?.step || 0);
      if (!start || !delta) return cancel();
      card._compressing = true;
      slider.disabled = true;
      drag = null;
      let done = 0;
      const n = start.bands.length;
      const gesture = String(performance.now());
      try {
        for (const b of start.bands) {
          const now = snapshot();
          if (!now || now.key!==start.key || now.bands[done].value!==b.value) break;
          const value = quantizeParamValue(b.value-delta,b.min,b.max,b.step);
          note.textContent = localText("Подтверждено ")+done+" / "+n;
          const res = await sendParam(b.id,value,b.el,gesture);
          if (!res?.ok || res.generation==null) break;
          let confirmed = false;
          for (let j=0;j<80 && host.isConnected;j++) {
            await new Promise(resolve=>setTimeout(resolve,50));
            const live = liveItemForId(b.id);
            if (!live || !blockWritesAllowed(lastState) || !host.isConnected) break;
            if (live.generation!==res.generation) continue;
            if (paramWriteSettled(live) && Number.isFinite(live.value) && Math.abs(live.value-value)<1e-4) confirmed=true;
            if (confirmed || live.error) break;
          }
          if (!confirmed) break;
          done++;
        }
      } finally {
        if (done===n) {
          const mean = -start.bands.reduce((sum,b)=>sum+liveItemForId(b.id).value,0)/n;
          studioEvent("Compression",Number(start.mean.toFixed(2))+" → "+Number(mean.toFixed(2))+
            (document.documentElement.lang==="ru"?" дБ":" dB"));
        }
        if (host.isConnected) card._compressing = false;
        note.textContent = done===n ? "" : localText("Подтверждено ")+done+" / "+n+localText(". Проверь пороги.");
        sync();
      }
    };
    sync();
  }

  function studioMeterHint(target) {
    const agc = target.closest(".agc-col");
    if (agc) {
      const side = agc.classList.contains("sg-side");
      const low = side ? agc.dataset.side==="0" : agc.dataset.agc==="low";
      const part = !agc.closest(".sg-ms") ? localText("Linked — оба канала вместе") :
        side ? localText("Side — разница каналов") : localText("Mid — общая составляющая каналов");
      return (low ? localText("НЧ") : localText("ВЧ"))+" · "+part+localText(". Выше нуля — усиление, ниже — ослабление.");
    }
    const mb = target.closest(".mb-level,.gr-col");
    if (mb) {
      const band = mb.closest(".mb-band") || mb;
      const n = Array.from(band.parentElement.children).indexOf(band)+1;
      const text = {in_db:localText("IN — уровень до сжатия, dBFS."),out_db:localText("OUT — уровень после обработки, dBFS."),
        gr_db:localText("GR — ослабление компрессором. Чем дальше вниз, тем сильнее сжатие.")};
      return (band.dataset.bandHint || localText("Полоса ")+n)+" · "+text[mb.dataset.key || "gr_db"];
    }
    for (const [selector,text] of [
      ["#limReadout,.lim-meter",localText("Limiter · GR — на сколько дБ лимитер сейчас снижает пики сигнала.")],
      ["#clipBox",localText("Safety Clips — число срабатываний защиты от перегрузки. Следи, растёт ли счётчик.")],
      ["#lufsM",localText("Momentary — громкость за последние 400 мс.")],
      ["#lufsS",localText("Short-term — средняя громкость за последние 3 секунды.")],
      ["#lufsStation",localText("Station — оценка средней громкости текущей станции.")],
      ["#lufsBox",localText("LUFS — воспринимаемая громкость. Чем ближе к нулю, тем громче.")],
      ["#barsL,#sgPeakL",localText("L — левый выход. Peak показывает пики, светлая середина шкалы — среднеквадратичный уровень RMS.")],
      ["#barsR,#sgPeakR",localText("R — правый выход. Peak показывает пики, светлая середина шкалы — среднеквадратичный уровень RMS.")],
      ["#outMeters",localText("Уровень выхода в dBFS. Чем ближе пики к нулю, тем меньше запас до перегрузки.")]
    ]) if (target.closest(selector)) return text;
    return "";
  }

  function studioParamHint(id) {
    if (/^(prelimiter|clipper|limiter)\./.test(id)) {
      const hint=languages.t("pk.help."+id,"");
      if(hint && hint!=="pk.help."+id) return hint;
    }
    if (/^(stereo|bass_punch)\./.test(id)) return languages.t(id);
    const rules = [
      [/^tone\..+_on$/, localText("Включи фильтр, чтобы услышать его настройки. Выключение сохраняет значения.")],
      [/tilt_freq/, localText("Частота, вокруг которой наклоняется АЧХ. Здесь уровень почти не меняется.")],
      [/tilt/, localText("Вправо — ярче, влево — теплее. Tilt меняет баланс баса и верхов.")],
      [/hpf.*slope|lpf.*slope/, localText("Чем больше дБ/окт, тем резче ослабляются частоты за границей фильтра.")],
      [/hpf/, localText("Убирает гул ниже частоты среза. Слишком высокий срез сделает бас тонким.")],
      [/lpf/, localText("Ослабляет верхние частоты выше среза. Слишком низкий срез сделает звук глухим.")],
      [/^tone\..+_gain/, localText("Двойной щелчок по ручке фейдера или числу дБ вернёт эту полосу к 0 дБ.")],
      [/^tone\.(ls|hs).*freq/, localText("Частота перехода полочного фильтра. Сдвигает область подъёма или ослабления.")],
      [/^tone\..+_freq/, localText("Выбери частоту, которую хочешь подчеркнуть или приглушить.")],
      [/^tone\.(ls|hs).*_q/, localText("Добротность меняет форму перехода полки. Высокое значение может дать выброс.")],
      [/_q$/, localText("Чем выше добротность Q, тем уже область вокруг выбранной частоты.")],
      [/agc2.amount/, localText("Уменьши Amount, если громкость слишком заметно плавает.")],
      [/agc2.mode/, localText("Linked сохраняет стереобаланс. M/S регулирует центр и боковую составляющую отдельно.")],
      [/agc2.target/, localText("Уровень, к которому AGC плавно подводит сигнал.")],
      [/cross/, localText("Частота раздела задаёт границу между соседними полосами.")],
      [/max_boost/, localText("Ограничивает усиление тихих фрагментов, в том числе фонового шума.")],
      [/attack/, localText("Более короткая атака быстрее реагирует на скачок уровня и может смягчить удар.")],
      [/release/, localText("Более долгое восстановление сглаживает перепады после громких звуков.")],
      [/thr_.*ofs/, localText("Опусти порог, чтобы компрессор чаще приглушал эту полосу.")],
      [/^multiband\.knee_db$/, languages.t("kneeHint")],
      [/ratio/, localText("Чем выше отношение, тем слабее растёт уровень выше порога.")],
      [/makeup/, localText("Возвращает громкость полосы после сжатия.")],
      [/quality/, localText("Eco — три полосы, Normal — четыре, HQ — шесть. Следи за нагрузкой DSP.")],
      [/ceiling/, localText("Верхняя граница уровня после лимитера. Ниже — больше запас до перегрузки.")],
      [/lookahead/, localText("Лимитер заранее видит пики. Увеличение времени добавляет задержку.")],
      [/hold/, localText("Задаёт, как долго лимитер удерживает ослабление перед восстановлением.")],
      [/norm_target/, localText("Целевая средняя громкость источника в LUFS.")],
      [/out.norm/, localText("Нормализация выравнивает среднюю громкость разных источников.")],
      [/out.loud/, localText("Тонкомпенсация помогает сохранить слышимость баса и верхов на малой громкости.")],
      [/out.night/, localText("Ночной режим уменьшает перепады между тихими и громкими фрагментами.")]
    ];
    const hit = rules.find(([pattern])=>pattern.test(id));
    if (!hit) return "";
    return hit[1]+(/^tone\.(hpf|lpf)_freq$/.test(id) ? localText(" В фокусе — колесо, Shift для точной настройки.") : "");
  }

  function studioHint(target) {
    const field=target.closest(".peaks .prow");
    if(field) return field.dataset.peakHint||field.title;
    const pk=target.closest(".peaks [title]");
    if(pk?.title) return pk.title;
    const width=target.closest(".nc-controls");
    if (width?.dataset.reason) return width.dataset.reason;
    const ae=target.closest("[data-ae-hint]");
    if (ae) return languages.t(ae.dataset.aeHint);
    const mono = target.closest("[data-mono-hint]");
    if (mono) return mono.title = languages.t(mono.dataset.monoHint);
    const id = target.closest("[data-param]")?.dataset.param || target.closest(".prow")?.dataset.id || "";
    const message = studioParamHint(id) || studioMeterHint(target);
    if (message) return message;
    for (const [selector,text] of [
      [".sg-compression",localText("Вправо — сильнее сжатие. Меняются пороги всех активных полос по очереди.")],
      [".eq-f-col",localText("Выбери полосу для точной настройки. Кнопка питания включает только эту полосу.")],
      [".eq-curve",localText("Тяни точку вверх или вниз для усиления, влево или вправо для частоты. Линия — АЧХ модуля.")],
      [".agc-meters",localText("Выше нуля — усиление, ниже — ослабление. В M/S у каждой полосы две шкалы.")],
      [".mb-meters,.lim-meter",localText("GR показывает, на сколько децибел сейчас приглушён сигнал.")],
      ["#volFader",localText("Меняет общую громкость выхода.")],["#balSlider",localText("Сдвигает звук влево или вправо.")],
      [".sg-open",localText("Открой параметры блока для точной настройки. Esc вернёт к обзору.")]
    ]) if (target.closest(selector)) return text;
    return localText("Наведи указатель на регулятор, чтобы узнать, что изменится на слух.");
  }

  function studioFeedback() {
    const hint = document.getElementById("studioHint");
    if (!hint || hint.dataset.ready) return;
    hint.dataset.ready = "1";
    for (const event of ["mouseover","focusin"]) els.strips.addEventListener(event,e=>{
      hint.classList.add("active");
      hint.textContent = studioHint(e.target);
      const row = e.target.closest(".prow");
      if (row?.title && e.target.matches(".plab, input[type=range]")) e.target.title = row.title;
      hint.title = hint.textContent;
      const meter = e.target.closest(".agc-col,.mb-level,.gr-col,.lim-meter,#limReadout,#barsL,#barsR,#sgPeakL,#sgPeakR,#lufsM,#lufsS");
      if (meter && meter.title!==hint.textContent) meter.title = hint.textContent;
    });
    els.strips.addEventListener("mouseleave",()=>hint.classList.remove("active"));
    els.strips.addEventListener("focusout",e=>{
      if (!els.strips.contains(e.relatedTarget)) hint.classList.remove("active");
    });
    document.getElementById("studioEvents").onclick = ()=>document.getElementById("studioHistory").showModal();
  }

  function studioEvent(id, message) {
    const list = document.getElementById("studioEntries");
    if (!list || !list.prepend) return;
    const line = document.createElement("li");
    const offset = /^multiband\.thr_(\d+)_ofs_db$/.exec(id);
    if (offset) id=languages.t("ui.band."+offset[1]+".threshold",id);
    line.textContent = new Date().toLocaleTimeString()+"  "+id+(id==="Compression"?": ":" · ")+message;
    list.prepend(line);
    if (list.childElementCount>100) list.lastElementChild.remove();
    document.getElementById("studioEvents").textContent = languages.t("actions","Действия")+" · "+list.childElementCount;
  }

  // Measure the slots, never the bars themselves. No layout reads per meter frame.
  function watchMeterWidths(grid) {
    grid._meterSize?.disconnect();
    const fit = () => {
      if (!grid.classList.contains("studio") || grid.classList.contains("sg-editing")) return;
      const limits = [54];
      const band = grid.querySelector(".gr-col:not(.neutral) .gr-body");
      if (band?.clientWidth) limits.push(band.clientWidth * .74);
      const output = grid.querySelector(".out-meters .meter-track");
      if (output?.clientWidth) {
        const css = getComputedStyle(output);
        const cell = (output.clientWidth - parseFloat(css.gridTemplateColumns) - 2*parseFloat(css.columnGap))/2;
        if (cell > 0) limits.push(cell * .8);
      }
      const agc = grid.querySelector(".agc-body");
      if (agc?.clientWidth) {
        const scale = agc.querySelector(".m-scale")?.offsetWidth || 0;
        limits.push(agc.clientWidth * .58, agc.clientWidth - scale - 5);
      }
      const eq = grid.querySelector(".ae-meter");
      if (eq?.clientWidth) {
        const axis = parseFloat(getComputedStyle(eq).getPropertyValue("--ae-axis")) || 0;
        limits.push((eq.clientWidth-axis)/5);
      }
      const width = Math.max(10, Math.floor(Math.min(...limits)));
      grid.style.setProperty("--studio-meter", width+"px");
      grid.style.setProperty("--studio-output", Math.round(width*1.1)+"px");
    };
    grid._fitMeters = fit;
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(fit);
    grid._meterSize = observer;
    observer.observe(grid);
    grid.querySelectorAll(".gr-body,.agc-body,.meter-track,.ae-meter").forEach(el=>observer.observe(el));
  }

  // One visual card, independent slot state and parameter IDs.
  function setupPeaks(model) {
    const grid=els.strips, card=grid.querySelector(".strip-lim");
    grid.syncPeaks=grid.paintPeaks=null;
    if(!card) return;
    const names=["limiter","prelimiter","clipper"];
    const columns=names.map(name=>model.columns.find(c=>c.slot_name===name));
    if(!columns[0]) return;
    card.syncPower=(_state,btn)=>{btn.disabled=true;};
    const t=k=>languages.t("pk."+k);
    const add=(parent,tag,cls="",value="")=>{
      const el=document.createElement(tag);
      el.className=cls; el.textContent=value; parent.append(el);
      return el;
    };
    card.classList.add("peaks");
    const header=card.querySelector("h2");
    const root=add(card,"div","pk");
    const left=add(root,"div","pk-left");
    const modes=add(left,"div","nc-mode");
    const buttons=names.map((name,i)=>{
      const b=add(modes,"button");
      add(b,"span","pk-full"); add(b,"span","pk-short");
      b.onclick=()=>begin(i);
      return b;
    });
    const panel=add(left,"article");
    const scale=add(panel,"aside");
    for(const n of ["0","−3","−6","−9","−12"]) add(scale,"span","",n);
    const bars=["low","high","cut","limiter"].map(k=>{
      const box=add(panel,"section","pk-"+k);
      return {box,key:k,label:add(box,"span"),track:add(box,"i"),number:add(box,"b")};
    });
    const info=add(left,"div","pk-info");
    const status=add(info,"div","pk-status");
    const clips=add(info,"div","pk-clips");
    const middle=add(root,"div","pk-settings"), right=add(root,"div","pk-limiter");
    const before=add(middle,"strong"),always=add(right,"strong");
    const groups=names.map((name,i)=>add(i?middle:right,"div","pk-fields"));
    const rows=[];
    for(const [i,keys] of [
      ["ceiling_db","release_ms","lookahead_ms","hold_ms"],
      ["pre_gain_db","threshold_db","time_s","max_reduction_db","crossover_hz","attack_ratio","diff"],
      ["boost_max_db","character_pct","ceiling_db","quality"]
    ].entries()){
      for(const [index,key] of keys.entries()){
        const id=names[i]+"."+key, p=columns[i]?.params.find(x=>x.id===id);
        const row=p?(card.querySelector('.prow[data-id="'+id+'"]')||buildParamRow(p)):add(groups[i],"div","prow pk-empty");
        if(!p){
          add(row,"span","plab");add(row,"span","pctl");add(row,"span","pval","—");
        }
        delete row.dataset.lim;
        row.querySelector(".sg-ceiling-scale")?.remove();
        groups[i].append(row);
        row.classList.remove("hidden");
        row.classList.toggle("pk-detail",index>0);
        rows.push({row,id,p});
      }
    }
    const note=add(middle,"div","pk-note");
    const blank=add(middle,"div","pk-blank");
    const fmt=v=>Number.isFinite(v)?v.toLocaleString(document.documentElement.lang,{minimumFractionDigits:1,maximumFractionDigits:1}):"—";
    let transaction=null, failed=false, mode=0, frame=null, lastClip=null, clipUntil=0;
    let language=null;
    function localize(){
      // The first state may arrive before the dictionary for the initial language.
      const current=document.documentElement.lang;
      if(language===current && header.textContent===t("title")) return;
      if(t("title")==="pk.title") return;
      language=current;
      header.textContent=t("title");
      before.textContent=t("before");
      always.textContent=t("always");
      panel.title=t("scale");
      clips.title=t("counter");
      for(const {row,id,p} of rows){
        const label=row.querySelector(".plab");
        label.textContent=t(id);
        row.dataset.peakHint=p?t("help."+id):t("missing");
        label.title=row.title=p?parameterTooltip({...p,name:t(id)}):t("missing");
        for(const e of row.querySelectorAll("input,select,.pchip")) e.title=row.title;
      }
    }
    const busy=b=>["pending","readback","ambiguous"].includes(b?.status)||b?.pending!=null;
    const keyOf=s=>[s.link?.session_id,s.link?.boot_id,s.block_live?.layout_fp].join("/");
    function begin(target){
      if(transaction || buttons[target].disabled || !blockWritesAllowed(lastState)) return;
      transaction={target,key:keyOf(lastState),deadline:performance.now()+4000};
      failed=false;
      sync(lastState);
    }
    function stop(tx){
      if(transaction===tx){transaction=null;failed=true;}
    }
    function advance(state,blocks){
      const tx=transaction;
      if(!tx) return;
      if(!blockWritesAllowed(state)||keyOf(state)!==tx.key||performance.now()>=tx.deadline) return stop(tx);
      if(tx.wait){
        const b=blocks[tx.wait];
        if(!b?.present) return stop(tx);
        if(busy(b)||!tx.queued) return;
        if(!!b.enabled!==tx.on) {
          if(["unconfirmed","rejected","failed"].includes(b.status)) stop(tx);
          return;
        }
        if(!["confirmed","unchanged"].includes(b.status)||b.error) return stop(tx);
        tx.wait=0;
      }
      if(blocks.slice(1).some(busy)) return;
      // Disable one unwanted processor at a time. Never address the final limiter.
      const off=[1,2].find(i=>i!==tx.target && blocks[i]?.present && blocks[i].enabled);
      const i=off||tx.target;
      if(!i||(!off&&blocks[i]?.enabled)){transaction=null;return;}
      if(!off && [1,2].some(k=>k!==i && columns[k] && !blocks[k]?.present)) return stop(tx);
      if(!columns[i]||!blocks[i]?.present||!blocks[i].can_disable) return stop(tx);
      tx.wait=i;tx.on=!off;tx.queued=false;
      call("set_block",names[i],Number(tx.on)).then(result=>{
        if(!result?.ok) stop(tx); else tx.queued=true;
      }).catch(()=>stop(tx));
    }
    function sync(state){
      const blocks=names.map(n=>state.block_live?.by_name?.[n]);
      advance(state,blocks);
      const active=[1,2].filter(i=>blocks[i]?.present&&blocks[i].enabled);
      mode=active.length===2?-1:active[0]||0;
      const available=i=>!!(columns[i]&&blocks[i]?.present);
      localize();
      buttons.forEach((b,i)=>{
        const missing=i&&!available(i);
        b.disabled=!!(transaction||missing||!blockWritesAllowed(state)||blocks.slice(1).some(busy)||
          (i&&!blocks[i].can_disable)||active.some(a=>a!==i&&!blocks[a].can_disable));
        b.setAttribute("aria-pressed",String(mode===i));
        b.firstChild.textContent=t(names[i]); b.lastChild.textContent=t("short"+i);
        b.title=missing?t("missing"):mode===-1?t("choose"):t(names[i]);
      });
      const missing=[1,2].filter(i=>!available(i)).map(i=>t(names[i]));
      note.textContent=missing.length?missing.join(", ")+" · "+t("missing"):"";
      blank.textContent=mode===-1?t("choose"):t("noedit");
      blank.hidden=mode>0 || missing.length===2;
      groups[1].hidden=mode===2;
      groups[2].hidden=mode!==2;
      middle.classList.toggle("pk-inactive",mode<1);
      groups[1].inert=mode!==1||!!transaction;
      groups[2].inert=mode!==2||!!transaction;
      paint(frame);
    }
    function paint(w){
      frame=w;
      const live=lastState?.param_live?.by_id;
      const value=id=>live?.[id]?.value;
      const v=authoritativeBypassOn(lastState)===1 || lastState?.link_status!=="online" ? null:w?.cards;
      const data=[mode===1?v?.["prelimiter.gr_low_db"]:null,mode===1?v?.["prelimiter.gr_high_db"]:null,
        v?.["clipper.cut_db"],w?.limiter?.gr_db];
      bars.forEach(({box,key,label,track,number},i)=>{
        box.hidden=i===2?mode!==2:i<2&&mode===2;
        label.textContent=t(i===3&&innerWidth<920?"short0":key);
        const valid=Number.isFinite(data[i]), val=valid?-Math.abs(data[i]):null;
        const mid=["prelimiter.gr_low_db","prelimiter.gr_high_db","clipper.cut_db","limiter.gr_db"][i];
        box.title=lastState?.meter_list?.card_missing?.includes(mid)?t("missing"):t("scale");
        box.classList.toggle("off",!valid);
        track.style.setProperty("--pct",(valid?Math.min(100,-val*100/12):0)+"%");
        number.textContent=fmt(val);
      });
      const n=w?.limiter?.clips_total;
      if(Number.isFinite(n)&&lastClip!=null&&n>lastClip) clipUntil=performance.now()+500;
      lastClip=n;
      clips.textContent=t("clips")+" "+(n??"—");
      clips.classList.toggle("pk-new",Number.isFinite(n)&&performance.now()<clipUntil);
      const boost=v?.["clipper.boost_db"];
      const a=value("clipper.ceiling_db"),b=value("limiter.ceiling_db");
      const diff=mode===1&&!!value("prelimiter.diff");
      const mismatch=mode===2&&Number.isFinite(a)&&Number.isFinite(b)&&Math.abs(a-b)>.0001;
      const k=transaction?"wait":mode===-1?"both":diff?"prelimiter.diff":mismatch?"mismatch":mode===2?"now":mode===1?"active":"only";
      const text=t(k)+(k==="now"?" "+(boost>0?"+":"")+fmt(boost)+(document.documentElement.lang==="ru"?" дБ":" dB"):"");
      status.textContent=failed?t("fail")+" · "+text:text;
      status.title=mode===-1?t("choose"):diff?t("help.prelimiter.diff"):text;
      status.classList.toggle("warn",["both","prelimiter.diff","mismatch"].includes(k));
    }
    grid.syncPeaks=sync;
    grid.paintPeaks=paint;
    if(lastState) sync(lastState);
  }

  function setupNewCards(model) {
    const grid=els.strips;
    const find=name=>model.columns.find(col=>col.slot_name===name);
    const add=(parent,tag,cls,key)=>{
      const el=document.createElement(tag);
      el.className=cls;
      if(key) languages.bind(el,key,languages.t(key));
      parent.append(el);
      return el;
    };
    const empty=(slot,first)=>{
      const card=add(grid,"section","strip strip-model absent");
      card.dataset.strip=slot;
      const head=add(card,"header","strip-h");
      add(head,"h2","");
      if(!first) add(head,"button","block-toggle").disabled=true;
      if(first) grid.prepend(card);
      return card;
    };
    const mono=grid.querySelector('[data-strip=mono]')||empty("mono",true);
    const punch=grid.querySelector('[data-strip=bass_punch]')||empty("bass_punch");
    const lim=grid.querySelector(".strip-lim");
    if(lim) lim.before(punch);
    for(const [card,key] of [[mono,"stName"],[punch,"bpName"]]){
      languages.bind(card.querySelector("h2"),key,languages.t(key));
      card.querySelector(".adv-toggle")?.remove();
      card.querySelectorAll(".prow.hidden").forEach(row=>row.classList.remove("hidden"));
    }
    const missing=(parent,key)=>{
      const el=add(parent,"div","nc-missing");
      add(el,"span","",key);
      add(el,"small","","ncMissing");
      return el;
    };
    const mode=mono.querySelector('[data-id="mono.mode"]')||missing(mono,"ncMode");
    mode.classList.add("nc-mode");
    const width=add(mono,"div","nc-width");
    const scale=add(width,"div","nc-scale");
    add(scale,"span","","ncNarrow");
    const change=add(scale,"b","");
    add(scale,"span","","ncWide");
    function bar(parent,key,hint){
      const line=add(parent,"div","nc-line");
      line.dataset.aeHint=hint;
      add(line,"span","",key);
      const track=add(line,"i","");
      const fill=add(track,"i","");
      const value=add(line,"b","");
      const note=add(line,"small","","ncMissing");
      return (v,lo,hi,absent,unit)=>{
        const valid=!absent && Number.isFinite(v);
        fill.hidden=!valid;
        note.hidden=!absent;
        line.classList.toggle("nc-na",!!absent);
        fill.style.setProperty("--level",(valid?Math.max(0,Math.min(100,(v-lo)*100/(hi-lo))):0)+"%");
        value.textContent=valid?num(v,unit):"—";
      };
    }
    const num=(v,unit="")=>v.toLocaleString(document.documentElement.lang,{minimumFractionDigits:unit && unit!=="%"?1:0,maximumFractionDigits:unit==="%"?0:unit?1:2})+unit;
    const input=bar(width,"ncIn","ncInHelp"),output=bar(width,"ncOut","ncOutHelp");
    const screen=add(width,"div","nc-screen");
    const scope=mono.querySelector(".mono-scope");
    if(scope) screen.append(scope);
    add(screen,"small","","ncMissing");
    add(screen,"span","","ncScope");
    const controls=add(mono,"div","nc-controls");
    const rows={};
    function field(parent,id,key){
      const p=find(id.split(".")[0])?.params.find(x=>x.id===id);
      let row=grid.querySelector('.prow[data-id="'+id+'"]');
      if(!p) {
        const blank=missing(parent,key);
        blank.dataset.unavailable=id;
        if(["stereo.width_pct","stereo.auto_pct","bass_punch.strength"].includes(id)){
          const rail=add(blank,"i","nc-rail");
          blank.querySelector("small").before(rail);
          add(blank,"b","").textContent="—";
        }
        blank.setAttribute("aria-disabled","true");
        return blank;
      }
      if(!row) row=buildParamRow(p);
      row.classList.remove("hidden");
      row.classList.add("nc-field");
      languages.bind(row.querySelector(".plab"),key,languages.t(key));
      parent.append(row);
      rows[id]=row;
      return row;
    }
    const st=find("stereo");
    const manual=field(controls,"stereo.width_pct","ncWidth");
    // Stereo+ combines a confirmed route and the independent width slot.
    const select=mode.querySelector("select");
    const plain=mode.querySelector('button[value="0"]') || add(mode,"button","nc-basic");
    plain.textContent="Stereo";
    const plus=document.createElement("button");
    plus.className="nc-plus";
    plus.textContent="Stereo+";
    plus.dataset.aeHint="ncPowerHelp";
    plain.after(plus);
    if(!select){
      mode.querySelectorAll("small,span").forEach(el=>el.remove());
      for(const name of ["Mono","Mono L","Mono R"]){
        const off=add(mode,"button","");
        off.textContent=name;
        off.disabled=true;
        off.title=languages.t("ncMissing");
      }
    }
    // A single UI switch controls two independent, confirmed block states.
    if(!mono.querySelector(".block-toggle")) createBlockToggle(mono,"mono");
    const slots=["mono","stereo"].filter(name=>find(name));
    const busyBlock=x=>["pending","readback","ambiguous"].includes(x?.status);
    let restore=null, power=null;
    mono.syncPower=(state,btn)=>{
      const live=state?.block_live?.by_name;
      const present=slots.filter(k=>live?.[k]?.present);
      const active=present.filter(k=>live[k].enabled);
      const writable=blockWritesAllowed(state) && present.length===slots.length &&
        present.every(k=>live[k].can_disable);
      const busy=present.some(k=>busyBlock(live[k]));
      if(power){
        if(!writable || performance.now()>power.deadline) power=null;
        else if(!busy){
          if(power.wait && !!live[power.wait].enabled!==power.on){
            if(live[power.wait].status==="rejected") power=null;
          }else{
            const k=power.keys.find(key=>!!live[key].enabled!==power.on);
            if(!k) power=null;
            else{
              power.wait=k;
              call("set_block",k,Number(power.on));
            }
          }
        }
      }
      const item=live?.[active[0]||present[0]];
      paintBlockToggle(btn,item,!!live,blockWritesAllowed(state));
      btn.disabled ||= !writable || busy || !!power || !!next || !!widthWrite ||
        (slots.length===2 && !active.length && !stereoPrefs);
      mode.inert=!!power || !!widthWrite;
    };
    mono.togglePower=()=>{
      if(power || next || widthWrite || !blockWritesAllowed(lastState)) return;
      const live=lastState.block_live.by_name;
      const active=slots.filter(k=>live[k]?.enabled);
      const pref=lastState.demo?"demo_stereo_restore":"stereo_restore";
      if(active.length){
        restore=active;
        if(slots.length===2){
          const value=active.length===2?"both":active[0];
          stereoPrefs={...stereoPrefs,[pref]:value};
          call("set_ui_settings",{[pref]:value}).catch(console.warn);
        }
      }else if(!restore && slots.length===2){
        // No prior choice: keep stereo widening off until explicitly selected.
        const saved=stereoPrefs?.[pref];
        restore=saved==="both"?slots:[saved==="stereo"?"stereo":"mono"];
      }
      power={on:!active.length,keys:active.length?[...active].reverse():restore||slots,
             deadline:performance.now()+4000};
      mono.syncPower(lastState,mono.querySelector(".block-toggle"));
    };
    const routeStereo=plain.onclick;
    let next=null, widthWrite=null;
    function writeWidth(want){
      widthWrite={want,until:performance.now()+4000};
      mono.querySelector(".block-toggle").disabled=true;
      mode.inert=true;
      call("set_block","stereo",Number(want)).then(r=>{
        if(!r?.ok) widthWrite=null;
      }).catch(()=>{widthWrite=null;});
    }
    function selectStereo(want){
      const live=lastState?.block_live?.by_name?.stereo;
      if(next || widthWrite || power || !blockWritesAllowed(lastState)) return;
      if(select && liveItemForId("mono.mode")?.value!==0){
        if(select.disabled) return;
        next={want,until:performance.now()+2500};
        routeStereo();
      }else if(live?.present && live.can_disable && !!live.enabled!==want){
        writeWidth(want);
      }
    }
    plain.onclick=()=>selectStereo(false);
    plus.onclick=()=>selectStereo(true);
    function syncMode(item,live,state){
      const online=blockWritesAllowed(state);
      if(widthWrite && (!online || performance.now()>widthWrite.until ||
          (!busyBlock(live) && (live?.status==="rejected" || !!live?.enabled===widthWrite.want)))) widthWrite=null;
      const routed=!select || item?.value===0;
      const available=!!(st && live?.present && live.can_disable);
      const busy=live && ["pending","readback","ambiguous"].includes(live.status);
      if(next){
        if(!online || performance.now()>next.until || item?.status==="rejected") next=null;
        else if(routed && item.pending==null && !busy){
          const {want}=next;
          next=null;
          if(available && !!live.enabled!==want) writeWidth(want);
        }
      }
      const locked=!online || busy || !!next || !!(select && (select.disabled || item?.value==null || item.pending!=null));
      plain.disabled=!!locked || (!select&&!available) || (!!live?.enabled&&!available);
      plus.disabled=!!locked || !available;
      plus.title=languages.t(st?"ncPowerHelp":"ncMissing");
      plain.setAttribute("aria-pressed",String(routed&&!live?.enabled));
      plus.setAttribute("aria-pressed",String(routed&&!!live?.enabled));
      if(next) for(const b of mode.querySelectorAll("button")) b.disabled=true;
    }
    field(controls,"stereo.auto_pct","ncAuto");
    const bass=field(mono,"stereo.bass_mono","ncBass");
    bass.classList.add("nc-bass");
    const summary=add(mono,"div","nc-summary");
    const corr=bar(summary,"monoCorr","monoCorrHelp"),loss=bar(summary,"monoLoss","monoLossHelp");
    if(!find("mono")?.params.some(p=>p.id==="mono.polarity")) missing(mono,"ncPolarity").classList.add("nc-bass","nc-no-polarity");
    const body=add(punch,"div","nc-punch");
    const hit=add(body,"div","nc-hit");
    hit.dataset.aeHint="ncHitHelp";
    add(hit,"span","","ncHit");
    const hitValue=add(hit,"b","");
    const column=add(hit,"div","nc-column");
    const lit=add(column,"i","");
    const hitMissing=add(hit,"small","","ncMissing");
    const auto=bar(body,"ncAuto","ncAutoHelp");
    field(body,"bass_punch.strength","ncStrength");
    const hits=field(body,"bass_punch.hits","ncHits");
    hits.classList.add("nc-hits");
    for(const id of ["auto","auto_s"]) field(body,"bass_punch."+id,id==="auto"?"ncAuto":"ncTime").classList.add("nc-extra");
    const hitSelect=hits.querySelector("select");
    const choices=add(hits,"div","nc-choices");
    if(hitSelect) hitSelect.hidden=true;
    for(const [i,key] of ["ncLow","ncAll"].entries()){
      const btn=add(choices,"button","");
      add(btn,"span","",key);
      btn.disabled=true;
      btn.onclick=()=>{
        if(!hitSelect || hitSelect.disabled || btn.disabled) return;
        armParamGesture(hitSelect);
        hitSelect.selectedIndex=i;
        hitSelect.dispatchEvent(new Event("change",{bubbles:true}));
        disarmParamGesture(hitSelect,hitSelect._paramGestureToken);
      };
      const wave=add(btn,"canvas","nc-wave");
      wave.width=240; wave.height=76;
      const ctx=wave.getContext("2d");
      ctx.strokeStyle="#b9c9c4";ctx.lineWidth=2;
      for(let k=0;k<(i?3:1);k++){
        ctx.beginPath();
        for(let x=0;x<240;x++)
          ctx.lineTo(x,(i?13+k*25:38)+(i?9:30)*Math.sin(x*(k+1)*Math.PI/60));
        ctx.stroke();
      }
    }
    const delay=rows["bass_punch.auto_s"]?.querySelector("input");
    if(delay){
      for(const dir of [-1,1]){
        const btn=add(delay.parentNode,"button","nc-step");
        btn.textContent=dir<0?"−":"+";
        if(dir<0) delay.before(btn);
        btn.onclick=()=>{
          if(delay.disabled) return;
          const val=quantizeParamValue(+delay.value+dir*Number(delay.step),+delay.min,+delay.max,+delay.step);
          sendParam("bass_punch.auto_s",val,delay);
        };
      }
    }
    add(body,"div","nc-extra nc-warning","bass_punch.strength");
    add(mono,"div","nc-caption","ncOutHelp");
    const strength=rows["bass_punch.strength"]?.querySelector("input");
    if(strength) strength.setAttribute("aria-orientation","vertical");
    const labels=()=>{
      const item=liveItemForId("bass_punch.hits");
      [...choices.children].forEach((btn,i)=>{
        btn.disabled=!hitSelect || hitSelect.disabled || !hitSelect.options[i] || item?.value==null || item.pending!=null;
        btn.setAttribute("aria-pressed",String(item?.value===i));
      });
      if(delay) for(const b of delay.parentNode.querySelectorAll("button")) b.disabled=delay.disabled;
    };
    grid.syncCards=()=>{
      labels();
      const state=lastState, live=state?.block_live?.by_name;
      const byId=state?.param_live?.by_id;
      const modeItem=byId?.["mono.mode"];
      const unavailable=!!modeItem && (modeItem.value!==0 || modeItem.pending!=null);
      const on=!!live?.stereo?.enabled;
      syncMode(modeItem,live?.stereo,state);
      width.classList.toggle("nc-dim",unavailable||!st);
      controls.dataset.reason=unavailable?languages.t("ncMonoOnly"):"";
      width.classList.toggle("nc-manual",!byId?.["stereo.auto_pct"]?.value);
      width.dataset.reason=unavailable?languages.t("ncMonoOnly"):"";
      for(const row of [manual,rows["stereo.auto_pct"],bass]){
        if(!row) continue;
        row.inert=unavailable||!on||!!power;
        row.classList.toggle("nc-locked",unavailable||!on);
      }
    };
    grid.paintCards=w=>{
      const db=document.documentElement.lang==="ru"?" дБ":" dB";
      const values=w?.cards,active=authoritativeBypassOn(lastState)!==1;
      const live=lastState?.block_live?.by_name;
      const absent=(id)=>!find(id.split(".")[0]) || lastState?.meter_list?.card_missing?.includes(id);
      const a=active?values?.["stereo.in_db"]:null;
      const g=active&&live?.stereo?.enabled?values?.["stereo.gain_db"]:null;
      change.textContent=Number.isFinite(g)?(g>0?"+":"")+num(g,db):"—";
      input(a,-40,10,absent("stereo.in_db"),db);
      output(Number.isFinite(a)&&Number.isFinite(g)?a+g:null,-40,10,absent("stereo.in_db")||absent("stereo.gain_db"),db);
      corr(w?.mono?.["mono.corr"],-1,1,absent("mono.corr"),"");
      loss(w?.mono?.["mono.loss_db"],0,-12,absent("mono.loss_db"),db);
      const enabled=active&&live?.bass_punch?.enabled;
      const h=enabled?values?.["bass_punch.hit_db"]:null;
      hitValue.textContent=Number.isFinite(h)?num(h,db):"—";
      lit.style.height=(Number.isFinite(h)?Math.min(100,Math.max(0,h/12*100)):0)+"%";
      hitMissing.hidden=!absent("bass_punch.hit_db");
      auto(enabled?values?.["bass_punch.auto_pct"]:null,0,100,absent("bass_punch.auto_pct"),"%");
    };
    grid.paintCards(null);
    grid.syncCards();
  }

  function studioDashboard() {
    studioFeedback();
    const grid = els.strips;
    grid.classList.add("studio");
    watchMeterWidths(grid);
    const presets = els.devicePresetsPanel;
    if (presets && presets.querySelector("header") && !presets.querySelector(".sg-presets")) {
      const toggle = document.createElement("button");
      toggle.className = "sg-presets";
      toggle.type = "button";
      toggle.textContent = localText("Показать");
      toggle.setAttribute("aria-expanded", "false");
      toggle.onclick = () => {
        const open = presets.classList.toggle("sg-expanded");
        toggle.setAttribute("aria-expanded",String(open));
        toggle.textContent = open ? localText("Свернуть") : localText("Показать");
      };
      presets.querySelector("header").appendChild(toggle);
    }
    function fitEditor() {
      const box = grid.getBoundingClientRect();
      grid.style.setProperty("--sg-top", (box.top+5)+"px");
      grid.style.setProperty("--sg-bottom", (window.innerHeight-box.bottom+5)+"px");
    }
    if (!grid._studioSize && typeof ResizeObserver !== "undefined") {
      grid._studioSize = new ResizeObserver(fitEditor);
      grid._studioSize.observe(grid);
    }
    let active = null;
    function closeEditor() {
      if (!active) return;
      const card = active;
      card._sgGraph?.cancel();
      card._quick?.(false);
      active = null;
      card.classList.remove("sg-editor");
      languages.bind(card.querySelector(".sg-open"), "open", "Параметры ›");
      grid.classList.remove("sg-editing");
      for (const other of grid.children) other.inert = false;
      grid.querySelector(".sg-space")?.remove();
      grid._fitMeters();
      card.querySelector(".sg-open").focus({preventScroll:true});
    }
    grid.classList.remove("sg-editing");
    grid.onkeydown = e => {
      if (e.key === "Escape" && !e.defaultPrevented) {
        if (active?.querySelector(".sg-dot.moving")) active._sgGraph.cancel();
        else closeEditor();
      }
    };
    grid.onclick = e => {
      if (e.target === grid) closeEditor();
    };
    for (const card of Array.from(grid.children)) {
      card.inert = false;
      card.classList.remove("sg-editor");
      const header = card.querySelector(".strip-h");
      if (!header) continue;
      header.querySelector(".sg-open")?.remove();
      const button = document.createElement("button");
      button.type = "button";
      button.className = "sg-open";
      languages.bind(button, "open", "Параметры ›");
      header.appendChild(button);
      if(card.classList.contains("absent") && card.dataset.strip==="bass_punch"){
        button.disabled=true;
        button.title=languages.t("ncMissing");
        continue;
      }
      if(!card.classList.contains("peaks")) studioQuick(card);
      card.onclick = e => {
        if (active) {
          if (e.target === button) closeEditor();
          return;
        }
        if (e.target.closest(".pk-fields,.nc-controls,.nc-punch .nc-field,.sg-quick,[data-strip=adaptive_eq] .plab") || card._compressing) return;
        if (e.target !== button && e.target.closest("input,select,button,.pchip,.tog,.gear,label")) return;
        fitEditor();
        active = card;
        const spacer = document.createElement("div");
        spacer.className = "sg-space";
        spacer.style.gridColumn = getComputedStyle(card).gridColumn;
        grid.insertBefore(spacer,card);
        for (const other of grid.children) other.inert = other !== card;
        grid.classList.add("sg-editing");
        card._quick?.(true);
        card.classList.add("sg-editor");
        if (card.dataset.strip==="multiband") paintBandLevels(null);
        if (card._toneInModel) {
          studioGraph(card);
          card._sgGraph?.sync();
        }
        card.scrollTop = 0;
        languages.bind(button, "close", "Закрыть ×");
        button.focus({preventScroll:true});

      };
    }
  }

  // Handles represent individual parameter settings, not samples of EQ_CURVE.
  function studioGraph(section) {
    const plot = section.querySelector(".eq-plot");
    const model = section._toneInModel;
    if (!plot || !model || !plot.getBoundingClientRect || section._sgGraph) return;
    const layer = document.createElement("div");
    layer.className = "sg-handles";
    plot.closest(".eq-curve").removeAttribute("aria-hidden");
    plot.appendChild(layer);
    const tip = document.createElement("span");
    tip.className = "sg-legend";
    layer.appendChild(tip);
    const handles = new Map();
    const read = id => liveItemForId(id)?.value;
    const axis = () => {
      const curve = lastState?.eq_curve;
      const lo = Number(curve?.f_min_hz), hi = Number(curve?.f_max_hz);
      return lo > 0 && hi > lo ? [lo,hi] : [20,20000];
    };
    let drag = null;
    function valid(d) {
      const ctx = paramContextForIntent(d.band.gain);
      return section.isConnected && section.classList.contains("sg-editor")
        && section.dataset.eqSelected === d.band.key && blockWritesAllowed(lastState)
        && ctx.session_id === d.ctx.session_id && ctx.epoch === d.ctx.epoch
        && axis().join() === d.axis.join()
        && d.ids.every(id => read(id) === d.start[id] && liveItemForId(id)?.pending == null
          && !paramLocalById[id] && d.ranges[id].isConnected && !d.ranges[id].disabled);
    }
    function finish(commit) {
      const d = drag;
      if (!d) return;
      drag = null;
      if (d.el.hasPointerCapture(d.pointer)) d.el.releasePointerCapture(d.pointer);
      const send = commit && valid(d);
      for (const id of d.ids) {
        const input = d.ranges[id];
        const row = input.closest(".prow");
        if (!row || !input.isConnected) continue;
        if (send && d.value[id] !== d.start[id]) {
          armParamGesture(input);
          input.value = String(sliderPositionFromValue(d.value[id],model[id]));
          input.dispatchEvent(new Event("input",{bubbles:true}));
          input.dispatchEvent(new Event("change",{bubbles:true}));
        } else if (liveItemForId(id)) {
          paintParamRowDisplay(row,liveItemForId(id),{});
        }
      }
      if (section._sgGraph) studioSync(section);
    }
    function begin(e,band,el) {
      if (drag || e.button !== 0) return;
      el.focus({preventScroll:true});
      setToneEqSelection(section,band.key);
      const ranges = {}, start = {};
      for (const id of [band.freq,band.gain]) {
        const range = section.querySelector('.prow[data-id="'+id+'"] input[type=range]');
        if (!range || model[id]?.read_only !== false || range.disabled || !Number.isFinite(read(id))) continue;
        ranges[id] = range;
        start[id] = read(id);
      }
      const ids = Object.keys(start);
      const d = {el,band,ids,ranges,start,value:{...start},pointer:e.pointerId,
        x:e.clientX,y:e.clientY,axis:axis(),box:layer.getBoundingClientRect(),
        ctx:paramContextForIntent(band.gain)};
      if (!ids.length || !valid(d)) return;
      if (e.isTrusted) el.setPointerCapture(e.pointerId);
      drag = d;
    }
    function move(e) {
      const d = drag;
      if (!d || d.pointer !== e.pointerId) return;
      if (!valid(d)) return finish(false);
      for (const id of d.ids) {
        const p = model[id];
        const freq = id === d.band.freq;
        const delta = freq ? e.clientX-d.x : d.y-e.clientY;
        let x = d.start[id];
        if (Math.abs(delta) >= 2) {
          x = freq ? x*Math.pow(d.axis[1]/d.axis[0],delta/d.box.width)
            : x + 30*delta/d.box.height;
          if (freq) {
            x = Math.round(x);
            const j = TONE_EQ_FADER_BANDS.indexOf(d.band);
            if (j>=1 && j<=6) {
              const low = j>1 ? read(TONE_EQ_FADER_BANDS[j-1].freq) : null;
              const high = j<6 ? read(TONE_EQ_FADER_BANDS[j+1].freq) : null;
              if (low != null) x = Math.max(x,Math.min(d.start[id],low+1));
              if (high != null) x = Math.min(x,Math.max(d.start[id],high-1));
            }
          }
          x = quantizeParamValue(x,p.min,p.max,p.step);
        }
        d.value[id] = x;
      }
      sync();
    }
    function sync() {
      if (drag && !valid(drag)) return finish(false);
      if (!section.classList.contains("sg-editor")) return;
      const [lo,hi] = axis();
      const selected = section.dataset.eqSelected;
      const value = id => drag?.value[id] ?? liveItemForId(id)?.pending ?? paramLocalById[id]?.preview ?? read(id);
      for (const [band,el] of handles) {
        const hz = value(band.freq), db = value(band.gain);
        el.hidden = !Number.isFinite(hz) || !Number.isFinite(db) || hz < lo || hz > hi;
        if (el.hidden) continue;
        el.style.left = 100*Math.log(hz/lo)/Math.log(hi/lo)+"%";
        el.style.top = (50-100*db/30)+"%";
        el.classList.toggle("selected",selected===band.key);
        el.classList.toggle("enabled",Number(read(band.on))>=.5);
        el.classList.toggle("moving",drag?.band===band);
        el.classList.toggle("waiting",[band.freq,band.gain].some(id=>liveItemForId(id)?.pending!=null || paramLocalById[id]));
        el.title = band.label+" · "+Math.round(hz)+" Hz · "+db.toFixed(1)+" dB";
      }
      tip.textContent = drag ? localText("Предпросмотр · Esc отменяет") : localText("Точки — настройки полос");
      if (!drag) return;
      for (const id of drag.ids) {
        const range = drag.ranges[id];
        range.value = String(sliderPositionFromValue(drag.value[id],model[id]));
        const field = section.querySelector('.sg-number[data-param="'+id+'"]');
        if (field) field.value = String(+drag.value[id].toFixed(paramDecimals(model[id])));
        if (id===drag.band.gain) paintParamPreviewCell(range.closest(".prow"),liveItemForId(id),drag.value[id]);
      }
    }
    for (const band of TONE_EQ_FADER_BANDS) {
      if (!model[band.freq] || !model[band.gain]) continue;
      const el = document.createElement("button");
      el.type = "button";
      el.className = "sg-dot";
      el.dataset.band = band.key;
      el.hidden = true;
      el.onpointerdown = e=>begin(e,band,el);
      el.onpointermove = move;
      el.onpointerup = e=>{if (drag?.pointer===e.pointerId) finish(true);};
      el.onlostpointercapture = el.onpointercancel = ()=>finish(false);
      el.onclick = e=>{if (e.detail===0) setToneEqSelection(section,band.key);};
      layer.appendChild(el);
      handles.set(band,el);
    }
    const cancel = ()=>finish(false);
    window.addEventListener("blur",cancel);
    section._sgGraph = {sync,cancel, dispose(){
      window.removeEventListener("blur",cancel);
      drag = null;
      layer.remove();
      section._sgGraph = null;
    }};
  }

  function studioNumber(section, host, p, label) {
    const row = Array.from(section.querySelectorAll(".prow")).find(el => el.dataset.id === p.id);
    const range = row && row.querySelector('input[type="range"]');
    if (!range) return;
    const wrap = document.createElement("label");
    wrap.className = "sg-field";
    wrap.append(label);
    const input = document.createElement("input");
    input.className = "sg-number";
    input.type = "number";
    input.dataset.param = p.id;
    input.makeTooltip = row.makeTooltip;
    input.title = row.title;
    input.min = p.min;
    input.max = p.max;
    input.step = p.step > 0 ? p.step : "any";
    input.disabled = range.disabled;
    wrap.append(input, localText(p.unit) || "");
    host.appendChild(wrap);
    input.onkeydown = e => {
      if (e.key === "Escape") {
        e.preventDefault();
        input.value = "";
        input.blur();
      } else if (e.key === "Enter") input.blur();
    };
    input.onchange = () => {
      if (range.disabled || !range.isConnected || !Number.isFinite(input.valueAsNumber)) return;
      const n = quantizeParamValue(input.valueAsNumber,p.min,p.max,p.step);
      armParamGesture(range);
      range.value = String(sliderPositionFromValue(n,p));
      range.dispatchEvent(new Event("input",{bubbles:true}));
      range.dispatchEvent(new Event("change",{bubbles:true}));
    };
    input.onblur = () => studioSync(section);
  }

  function studioSync(section) {
    if (!section) return;
    for (const number of section.querySelectorAll(".sg-number")) {
      const id = number.dataset.param;
      const row = section.querySelector('.prow[data-id="'+id+'"]');
      const range = row && row.querySelector('input[type="range"]');
      if (!range) continue;
      if (row.classList.contains("sg-dial")) {
        const ratio = (Number(range.value)-Number(range.min))/(Number(range.max)-Number(range.min) || 1);
        row.style.setProperty("--angle", (ratio*270-135)+"deg");
      }
      number.disabled = range.disabled;
      if (document.activeElement === number) continue;
      const p = section._toneInModel[id];
      const item = liveItemForId(id);
      const val = item && item.value != null || row.matches(".param-preview,.param-pending")
        ? previewValueFromControl(row,range) : null;
      number.value = val == null ? "" : Number(Number(val).toFixed(paramDecimals(p)));
    }
    for (const band of TONE_EQ_FADER_BANDS) {
      const button = section.querySelector('.eq-f-sel[data-eq-sel="'+band.key+'"]');
      const item = liveItemForId(band.freq);
      const caption = band.label + (item && item.value != null ? " · " + formatEqFreqLabel(item) : "");
      if (button && button.textContent !== caption) button.textContent = caption;
    }
    section._sgGraph?.sync();
  }

  function renderModel(model) {
    if (!els.strips || !model || !model.columns) return;
    if (model.epoch !== modelEpoch && modelEpoch >= 0) {
      applyWidgetMeters(null);
    }
    keepNeutralStrips();
    // Replace every column except the Output strip: that one owns the live meter
    // bars and the volume/balance controls, which are v0 features that keep
    // working with a v0.1 model (volume is DSP_SET_VOLUME, not SET_PARAM). Losing
    // them would break working functionality, so its node is reused and only the
    // model's parameter list inside it is rebuilt.
    els.strips.innerHTML = "";
    for (let i = 0; i < model.columns.length; i++) {
      const col = model.columns[i];
      if (col.slot_name==="stereo" || (["prelimiter","clipper"].includes(col.slot_name) && model.columns.some(c=>c.slot_name==="limiter"))) continue;
      const neutralKey = neutralStripKey(col.slot_name);
      const neutralStrip = findNeutralStrip(neutralKey);
      if (col.slot_name === "out" && neutralStrip) {
        els.strips.appendChild(buildOutputColumn(col, neutralStrip));
      } else if (col.slot_name === "tone" && neutralStrip) {
        els.strips.appendChild(buildToneColumn(col, neutralStrip));
      } else if (
        neutralStrip &&
        (col.slot_name === "agc2" || col.slot_name === "multiband" || col.slot_name === "limiter")
      ) {
        els.strips.appendChild(buildMeterStripColumn(col, neutralStrip));
      } else {
        els.strips.appendChild(buildColumn(col));
      }
    }
    modelEpoch = model.epoch;
    setStripsColumns(true);
    setupNewCards(model);
    setupPeaks(model);
    studioDashboard();

    let note = document.getElementById("modelNote");
    if (!note) {
      note = document.createElement("div");
      note.id = "modelNote";
      note.className = "model-note";
      const bar = document.querySelector(".topbar");
      if (bar) bar.appendChild(note);
    }
    note.innerHTML = "";
    const chip = document.createElement("span");
    note.appendChild(chip);
    document.removeEventListener("languagechange-ui", note.refreshLanguage);
    note.refreshLanguage = () => {
      chip.textContent = localText("модель v") + model.proto + " · " + model.param_count + localText(" п.");
      note.title = localText("Прочитано из модуля, только для чтения") + "\n" +
        localText("протокол v") + model.proto +
        localText(" · параметров ") + model.param_count +
        localText(" · слотов ") + model.slot_count +
        "\nlayout_fp 0x" + (Number(model.layout_fp) >>> 0).toString(16).toUpperCase().padStart(8, "0");
    };
    note.refreshLanguage();
    document.addEventListener("languagechange-ui", note.refreshLanguage);

    // Test hooks: what the page actually built, without scraping the DOM.
    window.__pultModel = {
      epoch: modelEpoch,
      columns: model.columns.length,
      slots: model.columns.map(function (c) { return c.slot_name; }),
      params: model.columns.reduce(function (n, c) { return n + c.params.length; }, 0),
      readOnly: model.read_only !== false,
    };
  }

  function findNeutralStrip(slot) {
    if (!neutralStrips) return null;
    stampNeutralKeys();
    for (let i = 0; i < neutralStrips.length; i++) {
      const s = neutralStrips[i];
      if (s.dataset && s.dataset.neutralKey === slot) return s;
    }
    return null;
  }

  /**
   * Step-4a placeholders (disabled sliders, chips, gear) are misleading once the
   * model owns the column. They are detached into `_pultNeutralStash` and put back
   * on restoreNeutralStrips(), so no duplicate controls remain on screen.
   */
  function takeNeutralChrome(node) {
    if (!node) return;
    if (node._pultNeutralStash && node._pultNeutralStash.length) return;
    const stash = [];
    function takeEl(el) {
      const par = el && (el.parentNode || el.parent);
      if (!par || !par.removeChild) return;
      const next = el.nextSibling;
      par.removeChild(el);
      stash.push({ el: el, parent: par, next: next });
    }
    // Walk direct body children: avoids relying on querySelectorAll quirks in
    // headless regressions; step-4a stubs are always immediate column children.
    const bodyKids = node.children;
    for (let i = bodyKids.length - 1; i >= 0; i--) {
      const ch = bodyKids[i];
      if (!ch.classList) continue;
      if (ch.classList.contains("bal-row")) continue;
      if (ch.classList.contains("need") || ch.classList.contains("chip-row") ||
          ch.classList.contains("eq-btns") || ch.classList.contains("hslider")) {
        takeEl(ch);
      }
    }
    const head = node.querySelector(".strip-h");
    if (head) {
      const headKids = head.children;
      for (let h = headKids.length - 1; h >= 0; h--) {
        const el = headKids[h];
        if (!el.classList) continue;
        if (el.classList.contains("tog") || el.classList.contains("gear")) takeEl(el);
        else if (el.classList.contains("cpu-badge") && !el.classList.contains("ro-badge")) {
          takeEl(el);
        }
      }
    }
    if (stash.length) node._pultNeutralStash = stash;
  }

  function restoreNeutralChrome(node) {
    const stash = node && node._pultNeutralStash;
    if (!stash || !stash.length) return;
    for (let i = 0; i < stash.length; i++) {
      const item = stash[i];
      const el = item.el || item;
      const par = item.parent || node;
      const next = item.next;
      if (par && par.insertBefore) par.insertBefore(el, next);
      else if (next && next.parent === node) node.insertBefore(el, next);
      else node.appendChild(el);
    }
    delete node._pultNeutralStash;
  }

  /**
   * The Output column keeps its step-4a body (meters, fader, balance) and gains
   * the model's parameter list underneath. Everything already wired in app.js
   * (`els.peakL`, `els.volFader`, ...) therefore keeps pointing at a live node.
   *
   * The body is wrapped in `.out-fixed`: a block that never flexes and never
   * shrinks, so the parameter list below it cannot take space from the fader.
   * A parameter the model has also REPLACES its step-4a placeholder toggle, so
   * "Нормализация" is shown once, from the model, in the placeholder's place.
   */
  /**
   * AGC2, multiband and limiter keep their step-4a meter widgets; the model's
   * parameter list is appended underneath. `els.agcMeters` and friends therefore
   * keep pointing at live nodes after every renderModel().
   */
  /**
   * Meter widgets (multiband / AGC2 / limiter) sit above the model parameter list.
   * Without a non-shrinking wrapper the list's flex:1 steals the column height and
   * GR bar tracks collapse to a few pixels — same failure mode as Output without
   * `.out-fixed` (see buildOutputColumn).
   */
  function wrapMeterWidgetBlock(node) {
    if (!node || node.querySelector(".meter-fixed")) return;
    var wrap = document.createElement("div");
    wrap.className = "meter-fixed";
    var head = node.querySelector(".strip-h");
    var sep = node.querySelector(".strip-sep");
    var kids = [];
    for (var i = 0; i < node.children.length; i++) {
      var ch = node.children[i];
      if (ch === head || ch === sep) continue;
      kids.push(ch);
    }
    for (var j = 0; j < kids.length; j++) wrap.appendChild(kids[j]);
    if (!wrap.children.length) return;
    var anchor = sep ? sep.nextSibling : (head ? head.nextSibling : node.firstChild);
    node.insertBefore(wrap, anchor);
  }

  function setupLimiter(card) {
    const labels = {
      ceiling_db: ["Ceiling",localText("Максимальный уровень на выходе лимитера.")],
      lookahead_ms: ["Lookahead",localText("Даёт лимитеру время отреагировать до пика сигнала.")],
      hold_ms: ["Hold",localText("Как долго сохраняется ослабление после пика.")],
      release_ms: ["Release",localText("Как быстро громкость восстанавливается после ослабления.")]
    };
    for (const [key,[name,hint]] of Object.entries(labels)) {
      const row = card.querySelector('.prow[data-id="limiter.'+key+'"]');
      const label = row?.querySelector(".plab");
      if (!label) continue;
      label.textContent = name;
      label.title = hint;
      row.dataset.lim = key;
      const range = row.querySelector("input[type=range]");
      if (!range) continue;
      range.setAttribute("aria-label",name);
      if (key!=="ceiling_db") continue;
      const scale = document.createElement("div");
      scale.className = "sg-ceiling-scale";
      scale.setAttribute("aria-hidden","true");
      for (let i=0;i<=6;i++) {
        const tick = document.createElement("span");
        const val = Number(range.max)-(range.max-range.min)*i/6;
        tick.textContent = String(+val.toFixed(2));
        scale.append(tick);
      }
      range.parentElement.append(scale);
    }
  }

  function setupMultiband(card) {
    const list = card.querySelector(".plist");
    const rows = new Map(Array.from(list.querySelectorAll(".prow"), r=>[r.dataset.id,r]));
    const box = (parent, name) => {
      const el = document.createElement("div");
      el.className = name;
      parent.append(el);
      return el;
    };
    function place(parent,id,title) {
      const row = rows.get("multiband."+id);
      if (!row) return null;
      const label = row.querySelector(".plab");
      if (label) {
        label.title = label.textContent;
        // Keep the short panel caption when changing languages.
        if (parent.closest(".mb-band,.mb-cross")) delete label.dataset.sourceLabel;
        label.textContent = title;
      }
      parent.append(row);
      return row;
    }
    const quality = box(list,"mb-quality");
    const q = place(quality,"quality","Mode");
    const select = q?.querySelector("select");
    if (select?.options.length) {
      select.hidden = true;
      for (const opt of select.options) {
        const button = document.createElement("button");
        button.type = "button";
        button.value = opt.value;
        button.textContent = ({eco:"Eco 3",normal:"Normal 4",hq:"HQ 6"})[opt.dataset.enumKey] || opt.text;
        button.disabled = select.disabled;
        button.onclick = () => {
          if (select.disabled || select.value===button.value) return;
          armParamGesture(select);
          select.value = button.value;
          select.dispatchEvent(new Event("change",{bubbles:true}));
          disarmParamGesture(select,select._paramGestureToken);
        };
        select.parentNode.append(button);
      }
    }
    const rack = box(list,"mb-rack");
    for (let i=1;i<=6;i++) {
      const band = box(rack,"mb-band");
      box(band,"mb-title").textContent = "Band "+i;
      const top = box(band,"mb-top");
      for (const key of ["in","gr","out"]) {
        const level = box(top,"mb-level "+key);
        level.dataset.key = key+"_db";
        level.title = key==="gr" ? localText("Ослабление от 0 до −24 дБ") : localText("Уровень от −60 до 0 dBFS");
        level.innerHTML = "<span>"+key.toUpperCase()+"</span><i></i><output>—</output>";
      }
      place(top,"thr_"+i+"_ofs_db","Offset")?.classList.add("mb-offset");
      place(band,"ratio_"+i,"Ratio");
      place(band,"attack_"+i+"_ms","Attack");
      place(band,"release_"+i+"_ms","Release");
      place(band,"makeup_"+i+"_db","Makeup");
    }
    const cross = box(list,"mb-cross");
    box(cross,"mb-title").textContent = "Crossover · oct";
    for (let i=1;i<=5;i++) {
      const row = place(cross,"xover_"+i+"_ofs_oct",i+" / "+(i+1));
      if (row) row.dataset.boundary = i;
    }
    const master = box(list,"mb-master");
    place(master,"knee_db","Knee");
    place(master,"master_attack","Master Attack");
    place(master,"master_release","Master Release");
    for (const r of rows.values()) if (r.parentElement===list) list.append(r);
    syncMultiband(card,lastState?.param_live?.by_id?.["multiband.quality"]);
  }

  // SB16 Core, blocks/multiband/multiband.cpp: resolve_xovers().
  // The protocol reports offsets in octaves, not measured crossover Hz.
  function bandEdges(mode, offsets) {
    const base = {eco:[200,3000], normal:[120,700,5000], hq:[100,250,800,2500,7000]}[mode];
    if (!base || base.length!==offsets.length || !offsets.every(Number.isFinite)) return null;
    let previous = 0;
    return base.map((hz,i)=>{
      const oct = Math.max(-1,Math.min(1,offsets[i]));
      previous = Math.min(16000,Math.max(40,previous*1.01,hz*2**oct));
      return Math.round(previous);
    });
  }

  function syncBandRanges(card, mode, count) {
    const offsets = Array.from({length:count-1},(_,i)=>{
      const item = liveItemForId("multiband.xover_"+(i+1)+"_ofs_oct");
      return item?.value;
    });
    const edges = bandEdges(mode, offsets);
    const ru = document.documentElement.lang==="ru";
    const unit = ru ? " Гц" : " Hz";
    const set = (el,s)=>{if (el && el.textContent!==s) el.textContent=s;};
    const signature = [mode,ru,edges].join("|");
    if (card._bandSignature===signature && card._bandPanel===card.querySelector(".mb-band") &&
        card._lastGR===card.querySelector(".gr-col:last-child")) return;
    card._bandSignature = signature;
    card._bandPanel = card.querySelector(".mb-band");
    card._lastGR = card.querySelector(".gr-col:last-child");
    const panels = card.querySelectorAll(".mb-band");
    const cols = card.querySelectorAll(".gr-col");
    for (let i=0;i<6;i++) {
      const a = edges?.[i-1], b = edges?.[i];
      const range = !edges || i>=count ? "" : !a ? "<"+b : !b ? ">"+a : a+"–"+b;
      const title = (ru?"Полоса ":"Band ")+(i+1)+(range ? " · "+range+unit : "");
      const centre = Math.sqrt((a||30)*(b||18000));
      const key = centre<110?"bass":centre<400?"body":centre<1500?"mid":centre<5000?"presence":"air";
      const tip = range ? title+" · "+languages.t("mbSound."+key,"") : "";
      const panel = panels[i], col = cols[i];
      if (panel) {
        const heading = panel.querySelector(".mb-title");
        set(heading,range ? title.replace(" · ","\n") : title);
        heading.title = panel.dataset.bandHint = tip;
      }
      if (col) {
        const label = col.querySelector(".m-lab");
        set(label,range || String(i+1));
        label.classList.toggle("frequency",!!range);
        col.dataset.bandHint = tip;
        col.title = studioMeterHint(col);
      }
    }
    for (const row of card.querySelectorAll("[data-boundary]")) {
      const i = Number(row.dataset.boundary);
      set(row.querySelector(".plab"),edges?.[i-1] ? edges[i-1]+unit : i+" / "+(i+1));
    }
  }

  function syncMultiband(card,item) {
    if (!card) return;
    const select = card.querySelector(".mb-quality select");
    for (const button of card.querySelectorAll(".mb-quality button")) {
      button.disabled = !select || select.disabled;
      button.setAttribute("aria-pressed",String(item?.value!=null && Number(button.value)===Number(item.value)));
    }
    card._syncCompression?.();
    const name = item?.value!=null ? select?.options[Number(item.value)]?.dataset.enumKey || item.text : null;
    const count = ({eco:3,normal:4,hq:6})[name] || 6;
    card.querySelectorAll(".mb-band").forEach((band,i)=>{band.hidden=i>=count;});
    syncBandRanges(card,name,count);
    for (const row of card.querySelectorAll("[data-boundary]")) row.hidden=Number(row.dataset.boundary)>=count;
  }

  function paintBandLevels(w) {
    const card = els.mbMeters?.closest(".sg-editor");
    if (!card) return;
    card.querySelectorAll(".mb-band").forEach((panel,i)=>{
      const band = i<w?.active_bands && w.bands?.[i];
      for (const el of panel.querySelectorAll(".mb-level")) {
        const db = band && !band.neutral ? band[el.dataset.key] : null;
        const valid = Number.isFinite(db);
        const ratio = el.dataset.key==="gr_db" ? -db/24 : 1+db/60;
        el.style.setProperty("--level",valid ? Math.min(1,Math.max(0,ratio)) : 0);
        el.querySelector("output").textContent = valid ? dbText(db) : "—";
      }
    });
  }

  function setupAgc(card) {
    const list = card.querySelector(".plist");
    const rows = new Map(Array.from(list.querySelectorAll(".prow"), r=>[r.dataset.id,r]));
    const main = document.createElement("div");
    main.className = "sg-agc-main";
    list.prepend(main);
    const details = document.createElement("div");
    details.className = "sg-agc-details";
    list.append(details);
    function group(title, fields) {
      const box = document.createElement("div");
      box.className = "sg-agc-group";
      const cap = document.createElement("strong");
      cap.textContent = title;
      box.append(cap);
      for (const [key,label] of Object.entries(fields)) {
        const row = rows.get("agc2."+key);
        if (!row) continue;
        const lab = row.querySelector(".plab");
        lab.title = lab.textContent;
        lab.textContent = label;
        row.dataset.role = key;
        (title ? box : main).append(row);
      }
      if (title && box.childElementCount>1) details.append(box);
    }
    group("",{mode:"Mode",target_db:"Target",amount:"Amount"});
    group("Frequency",{crossover_hz:"Crossover",low_offset_db:"Low Offset",high_offset_db:"High Offset"});
    group("Gain Limits",{max_boost_db:"Max Boost",max_cut_db:"Max Cut"});
    group("Timing",{attack_low_s:"Attack Low",attack_high_s:"Attack High",release_s:"Release"});
    group("Detector",{rms_ms:"RMS Window",gate_db:"Gate",band_gate_db:"Band Gate"});
    group("Linking",{band_link_db:"Band Link",ms_width_db:"M/S Width"});
    group("Source Change",{station_ramp_ms:"Station Ramp",capture_s:"Capture",capture_speed:"Speed",silence_reset_s:"Silence Reset"});
    for (const row of rows.values()) if (row.parentElement===list) details.append(row);
    const sel = main.querySelector("[data-role=mode] select");
    if (sel && sel.options.length) {
      sel.hidden = true;
      for (const opt of sel.options) {
        const button = document.createElement("button");
        button.type = "button";
        button.dataset.mode = opt.dataset.enumKey.toLowerCase().replace("/","");
        button.value = opt.value;
        button.textContent = ({ms:"M/S",linked:"Linked"})[button.dataset.mode] || opt.text;
        button.disabled = sel.disabled;
        button.onclick = () => {
          if (sel.disabled || sel.value === button.value) return;
          armParamGesture(sel);
          sel.value = button.value;
          sel.dispatchEvent(new Event("change",{bubbles:true}));
          disarmParamGesture(sel,sel._paramGestureToken);
        };
        sel.parentNode.append(button);
      }
    }
    syncAgc(card,lastState?.param_live?.by_id?.["agc2.mode"]);
  }

  function syncAgc(card,item) {
    if (!card) return;
    const sel = card.querySelector("[data-role=mode] select");
    let ms = false;
    for (const button of card.querySelectorAll("button[data-mode]")) {
      button.disabled = !sel || sel.disabled;
      const active = item?.value != null && Number(button.value) === Number(item.value);
      button.setAttribute("aria-pressed",String(active));
      if (active && button.dataset.mode==="ms") ms = true;
    }
    card.classList.toggle("sg-ms",ms);
    for (const col of card.querySelectorAll(".agc-col")) {
      const text = studioMeterHint(col);
      if (col.title!==text) col.title = text;
    }
  }

  function buildMeterStripColumn(col, node) {
    node.classList.add("strip-model");
    node.classList.toggle("strip-generic", !col.known);
    node.classList.remove("disabled-block");
    node.dataset.slot = String(col.slot);
    node.dataset.strip = col.slot_name;
    stripModelAdditions(node);
    takeNeutralChrome(node);
    decorateModelStripHead(node, col);
    wrapMeterWidgetBlock(node);
    node.appendChild(buildParamList(col));
    if (col.slot_name==="agc2") setupAgc(node);
    if (col.slot_name==="limiter") setupLimiter(node);
    if (col.slot_name==="multiband") setupMultiband(node);
    const adv = buildAdvancedToggle(col, node);
    if (adv) node.appendChild(adv);
    applyAdvancedVisibility(col.slot_name, node);
    return node;
  }

  function decorateModelStripHead(node, col) {
    const head = node.querySelector(".strip-h");
    if (!head) return;
    const badge = document.createElement("span");
    badge.className = "cpu-badge ro-badge" + (col.read_only ? " is-readonly" : "");
    badge.textContent = col.read_only ? localText("только чтение") : localText("управление");
    badge.title = col.read_only ? localText(READ_ONLY_TIP) : localText(WRITE_TIP);
    head.appendChild(badge);
  }

  /** Parametric bands + shelves shown as vertical gain columns (D-106 tone slot). */
  const TONE_EQ_FADER_BANDS = [
    { key: "ls", label: "LS", gain: "tone.ls_gain", on: "tone.ls_on", freq: "tone.ls_freq", q: "tone.ls_q" },
    { key: "p1", label: "P1", gain: "tone.p1_gain", on: "tone.p1_on", freq: "tone.p1_freq", q: "tone.p1_q" },
    { key: "p2", label: "P2", gain: "tone.p2_gain", on: "tone.p2_on", freq: "tone.p2_freq", q: "tone.p2_q" },
    { key: "p3", label: "P3", gain: "tone.p3_gain", on: "tone.p3_on", freq: "tone.p3_freq", q: "tone.p3_q" },
    { key: "p4", label: "P4", gain: "tone.p4_gain", on: "tone.p4_on", freq: "tone.p4_freq", q: "tone.p4_q" },
    { key: "p5", label: "P5", gain: "tone.p5_gain", on: "tone.p5_on", freq: "tone.p5_freq", q: "tone.p5_q" },
    { key: "p6", label: "P6", gain: "tone.p6_gain", on: "tone.p6_on", freq: "tone.p6_freq", q: "tone.p6_q" },
    { key: "hs", label: "HS", gain: "tone.hs_gain", on: "tone.hs_on", freq: "tone.hs_freq", q: "tone.hs_q" },
  ];

  const TONE_EQ_SPECIAL = [
    { key: "hpf", label: "HPF", on: "tone.hpf_on", freq: "tone.hpf_freq", slope: "tone.hpf_slope" },
    { key: "lpf", label: "LPF", on: "tone.lpf_on", freq: "tone.lpf_freq", slope: "tone.lpf_slope" },
    { key: "tilt", label: "Tilt", on: "tone.tilt_on", gain: "tone.tilt_gain", freq: "tone.tilt_freq" },
  ];

  function toneEqBandByKey(key) {
    for (let i = 0; i < TONE_EQ_FADER_BANDS.length; i++) {
      if (TONE_EQ_FADER_BANDS[i].key === key) return TONE_EQ_FADER_BANDS[i];
    }
    for (let j = 0; j < TONE_EQ_SPECIAL.length; j++) {
      if (TONE_EQ_SPECIAL[j].key === key) return TONE_EQ_SPECIAL[j];
    }
    return null;
  }

  function advancedParamsRemaining(col, skip) {
    let n = 0;
    for (let i = 0; i < col.params.length; i++) {
      const p = col.params[i];
      if (skip && skip[p.id]) continue;
      if (p.advanced) n++;
    }
    return n;
  }

  function mountToneParamRow(host, param, swapped, rowClass) {
    if (!param || !host) return null;
    const row = buildParamRow(param);
    row.classList.add("eq-embed");
    if (rowClass) row.classList.add(rowClass);
    swapped[param.id] = true;
    host.appendChild(row);
    return row;
  }

  function ensureEqCurveBlock(node) {
    let curve = node.querySelector(".eq-curve");
    if (!curve) {
      curve = document.createElement("div");
      curve.className = "eq-curve";
      curve.setAttribute("aria-hidden", "true");
      curve.innerHTML =
        '<div class="eq-y"><span>+12</span><span>+6</span><span>0</span>'
        + '<span>−6</span><span>−12</span></div>'
        + '<div class="eq-plot"></div>'
        + '<div class="eq-x">'
        + '<span style="left:0%">20</span>'
        + '<span style="left:23.3%">100</span>'
        + '<span style="left:46.7%">500</span>'
        + '<span style="left:56.7%">1k</span>'
        + '<span style="left:80%">5k</span>'
        + '<span style="left:100%">20k</span>'
        + "</div>";
      node.appendChild(curve);
    }
    return curve;
  }

  function formatEqFreqLabel(item) {
    if (!item || item.text == null || item.text === "—") return "";
    const t = String(item.text).trim();
    return t ? (" " + t) : "";
  }

  function toneEqBox(el) {
    if (!el || !el.getBoundingClientRect) return null;
    const r = el.getBoundingClientRect();
    return { l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height };
  }

  function toneRectsOverlap(a, b) {
    if (!a || !b) return false;
    return a.l < b.r - 0.5 && a.r > b.l + 0.5 && a.t < b.b - 0.5 && a.b > b.t + 0.5;
  }

  function toneEqCurveYSpread(section) {
    const poly = section.querySelector(".eq-plot svg.eq-line polyline");
    if (!poly) return 0;
    const pts = String(poly.getAttribute("points") || "").trim();
    if (!pts) return 0;
    const ys = [];
    const chunks = pts.split(/\s+/);
    for (let i = 0; i < chunks.length; i++) {
      const pair = chunks[i].split(",");
      if (pair.length < 2) continue;
      const y = Number(pair[1]);
      if (isFinite(y)) ys.push(y);
    }
    if (!ys.length) return 0;
    let lo = ys[0];
    let hi = ys[0];
    for (let j = 1; j < ys.length; j++) {
      if (ys[j] < lo) lo = ys[j];
      if (ys[j] > hi) hi = ys[j];
    }
    return hi - lo;
  }

  function toneEqAcceptanceMetrics(section) {
    section = section || document.querySelector('section[data-strip="tone"]');
    if (!section) return null;
    const plot = toneEqBox(section.querySelector(".eq-plot"));
    const xaxis = toneEqBox(section.querySelector(".eq-x"));
    const btns = toneEqBox(section.querySelector(".eq-btns"));
    const gainVal = toneEqBox(section.querySelector(".eq-gain-row .pval"));
    const detailRow = toneEqBox(section.querySelector(".eq-detail-body .prow:last-child"));
    const controls = section.querySelector(".eq-controls");
    const mb = document.getElementById("mbMeters");
    const mbBar = toneEqBox(mb && mb.querySelector(".gr-col .seg-bar"));
    return {
      plot: plot,
      xaxis: xaxis,
      plotOverlapsX: toneRectsOverlap(plot, xaxis),
      plotOverlapsBtns: toneRectsOverlap(plot, btns),
      curveYSpread: toneEqCurveYSpread(section),
      gainVal: gainVal,
      gainValReadable: !!(gainVal && gainVal.h >= 9 && gainVal.w >= 16),
      detailClipped: (function () {
        const row = section.querySelector(".eq-detail-body .prow:last-child");
        const host = section.querySelector(".eq-fixed");
        if (!row || !host) return false;
        const prev = host.scrollTop;
        host.scrollTop = host.scrollHeight;
        const h = host.getBoundingClientRect();
        const r = row.getBoundingClientRect();
        const clipped = r.bottom > h.bottom + 2 || r.top < h.top - 2;
        host.scrollTop = prev;
        return clipped;
      })(),
      detailRow: detailRow,
      mbScroll: mb ? { sw: mb.scrollWidth, cw: mb.clientWidth } : null,
      mbBar: mbBar,
    };
  }

  function layoutToneEqPanel(section) {
    if (!section) return;
    const fixed = section.querySelector(".eq-fixed");
    const detail = section.querySelector(".eq-detail");
    if (fixed && detail && detail.parentElement !== fixed) {
      fixed.appendChild(detail);
    }
  }

  function syncFilterPanels(section, live) {
    for (const panel of section.querySelectorAll(".eq-special[data-filter]")) {
      const spec = toneEqBandByKey(panel.dataset.filter);
      panel.classList.toggle("inactive", Number(live?.by_id?.[spec.on]?.value) === 0);
      const select = panel.querySelector("select");
      if (select) for (const btn of panel.querySelectorAll(".sg-slope")) {
        btn.disabled = select.disabled;
        btn.setAttribute("aria-pressed", String(btn.value === select.value));
      }
    }
  }

  function setToneEqSelection(section, key) {
    if (!section || !key) return;
    section = section.closest ? section.closest("section") || section : section;
    if (TONE_EQ_SPECIAL.some(spec => spec.key === key)) return;
    section.dataset.eqSelected = key;
    const all = section.querySelectorAll("[data-eq-sel]");
    for (let i = 0; i < all.length; i++) {
      all[i].classList.toggle("eq-selected", all[i].dataset.eqSel === key);
    }
    const band = toneEqBandByKey(key);
    const detail = section.querySelector(".eq-detail-body");
    if (!detail || !band) return;
    detail.innerHTML = "";
    const inModel = section._toneInModel || {};
    const swapped = section._toneSwapped || {};
    const fields = [];
    if (band.freq) fields.push(band.freq);
    if (band.q) fields.push(band.q);
    if (band.slope) fields.push(band.slope);
    if (band.gain && band.key === "tilt") fields.push(band.gain);
    for (let f = 0; f < fields.length; f++) {
      const pid = fields[f];
      if (inModel[pid]) mountToneParamRow(detail, inModel[pid], swapped, "eq-detail-row");
    }
    const numeric = document.createElement("div");
    numeric.className = "sg-numbers";
    detail.appendChild(numeric);
    for (const [pid,label] of [[band.freq,"Frequency"],[band.gain,"Gain"],[band.q,"Q"]]) {
      if (pid && inModel[pid]) studioNumber(section,numeric,inModel[pid],label);
    }
    const cap = section.querySelector(".eq-detail-cap");
    if (cap) cap.textContent = band.label;
    if (lastState && lastState.param_live) {
      applyAuthoritativeParams(lastState);
    }
  }

  function toneEqSwappedIds(section) {
    section = section || document.querySelector('section[data-strip="tone"]');
    const swapped = (section && section._toneSwapped) || {};
    return Object.keys(swapped);
  }

  function buildToneFilterPanels(node, inModel, swapped) {
    let row = node.querySelector(".eq-btns");
    if (!row) {
      row = document.createElement("div");
      row.className = "eq-btns";
      node.appendChild(row);
    }
    row.innerHTML = "";
    const section = node.closest("section");
    for (const key of ["hpf", "tilt", "lpf"]) {
      const spec = toneEqBandByKey(key);
      if (![spec.on,spec.freq,spec.gain,spec.slope].some(id => inModel[id])) continue;
      const panel = document.createElement("div");
      panel.className = "eq-special";
      panel.dataset.filter = key;
      row.appendChild(panel);
      const head = document.createElement("div");
      head.className = "sg-filter-head";
      panel.appendChild(head);
      mountToneParamRow(head,inModel[spec.on],swapped,"eq-special-on-row");
      head.append({hpf:"HPF · Low Cut",tilt:"TILT",lpf:"LPF · High Cut"}[key]);
      for (const id of [spec.gain,spec.freq,spec.slope]) {
        const p = inModel[id];
        if (!p) continue;
        const line = document.createElement("div");
        line.className = "sg-filter-line";
        panel.appendChild(line);
        const control = mountToneParamRow(line,p,swapped,"sg-filter-control");
        const range = control.querySelector("input[type=range]");
        const select = control.querySelector("select");
        if (range) {
          const label = id === spec.gain ? "Gain" : key === "tilt" ? "Pivot" : "Cutoff";
          range.setAttribute("aria-label",spec.label+" "+label);
          if (label === "Pivot") control.classList.add("sg-pivot");
          if (label === "Cutoff") {
            control.classList.add("sg-dial");
            range.addEventListener("wheel", e=>{
              if (range.disabled || document.activeElement!==range || !e.deltaY || e.ctrlKey) return;
              e.preventDefault();
              const direction = -Math.sign(e.deltaY);
              const current = paramUsesLogScale(p) ? valueFromSliderPosition(range.valueAsNumber,p) : range.valueAsNumber;
              const delta = Math.max(Number(p.step)||1, e.shiftKey ? 0 : current*.02);
              const next = sliderPositionFromValue(current+direction*delta,p);
              if (next===range.valueAsNumber) return;
              armParamGesture(range);
              range.value = String(next);
              range.dispatchEvent(new Event("input",{bubbles:true}));
              range.dispatchEvent(new Event("change",{bubbles:true}));
            },{passive:false});
          }
          studioNumber(section,line,p,label);
        } else if (select && select.options.length) {
          select.hidden = true;
          for (const opt of select.options) {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "sg-slope";
            btn.value = opt.value;
            btn.textContent = opt.text + (/^\d+$/.test(opt.dataset.enumKey) ? " dB/oct" : "");
            const icon = document.createElementNS("http://www.w3.org/2000/svg","svg");
            icon.setAttribute("viewBox","0 0 28 16");
            icon.setAttribute("aria-hidden","true");
            const path = document.createElementNS(icon.namespaceURI,"path");
            path.setAttribute("d","M1 15 L"+(parseFloat(opt.dataset.enumKey)>=24 ? 7 : 15)+" 2 H27");
            icon.appendChild(path);
            btn.prepend(icon);
            btn.disabled = select.disabled;
            btn.onclick = () => {
              if (select.disabled || select.value === btn.value) return;
              armParamGesture(select);
              select.value = btn.value;
              select.dispatchEvent(new Event("change",{bubbles:true}));
              disarmParamGesture(select,select._paramGestureToken);
            };
            line.appendChild(btn);
          }
        }
      }
    }
  }

  function buildToneEqFaders(node, inModel, swapped) {
    let faders = node.querySelector(".eq-faders");
    if (!faders) {
      faders = document.createElement("div");
      faders.className = "eq-faders";
      node.appendChild(faders);
    }
    faders.innerHTML = "";
    for (let i = 0; i < TONE_EQ_FADER_BANDS.length; i++) {
      const band = TONE_EQ_FADER_BANDS[i];
      const colEl = document.createElement("div");
      colEl.className = "eq-f-col";
      colEl.dataset.eqSel = band.key;
      const sel = document.createElement("button");
      sel.type = "button";
      sel.className = "eq-f-sel";
      sel.dataset.eqSel = band.key;
      sel.textContent = band.label;
      sel.title = localText("Выбрать ") + band.label + localText(" для частоты и Q");
      sel.addEventListener("click", function () { setToneEqSelection(node, band.key); });
      colEl.appendChild(sel);
      const gainHost = document.createElement("div");
      gainHost.className = "eq-f-gain";
      colEl.appendChild(gainHost);
      const enHost = document.createElement("div");
      enHost.className = "eq-f-en";
      colEl.prepend(enHost);
      if (inModel[band.gain]) {
        const p = inModel[band.gain];
        const gainRow = mountToneParamRow(gainHost,p,swapped,"eq-gain-row");
        const slider = gainRow.querySelector("input[type=range]");
        gainRow.addEventListener("dblclick",e=>{
          if (!slider || slider.disabled || !slider.isConnected || p.min>0 || p.max<0) return;
          e.preventDefault();
          armParamGesture(slider);
          slider.value = String(sliderPositionFromValue(0,p));
          slider.dispatchEvent(new Event("input",{bubbles:true}));
          slider.dispatchEvent(new Event("change",{bubbles:true}));
        });
      }
      if (inModel[band.on]) mountToneParamRow(enHost, inModel[band.on], swapped, "eq-on-row");
      if (inModel[band.freq]) swapped[band.freq] = true;
      if (inModel[band.q]) swapped[band.q] = true;
      function chooseBand() {
        const section = colEl.closest("section");
        if (section && section.dataset.eqSelected !== band.key) setToneEqSelection(section, band.key);
      }
      colEl.addEventListener("focusin", chooseBand);
      colEl.addEventListener("pointerdown", chooseBand);
      faders.appendChild(colEl);
    }
  }

  function ensureEqControls(host) {
    let controls = host.querySelector(".eq-controls");
    if (!controls) {
      controls = document.createElement("div");
      controls.className = "eq-controls";
      host.appendChild(controls);
    }
    return controls;
  }

  function buildToneEqDetail(host) {
    let detail = host.querySelector(".eq-detail");
    if (!detail) {
      detail = document.createElement("div");
      detail.className = "eq-detail";
      const cap = document.createElement("div");
      cap.className = "eq-detail-cap";
      detail.appendChild(cap);
      const body = document.createElement("div");
      body.className = "eq-detail-body";
      detail.appendChild(body);
      host.appendChild(detail);
    }
    return detail;
  }

  function wrapEqFixed(node) {
    if (!node || node.querySelector(".eq-fixed")) return;
    const head = node.querySelector(".strip-h");
    const sep = node.querySelector(".strip-sep");
    const fixed = document.createElement("div");
    fixed.className = "eq-fixed";
    const kids = [];
    for (let i = 0; i < node.children.length; i++) {
      const ch = node.children[i];
      if (ch === head || ch === sep || ch.classList.contains("plist")
          || ch.classList.contains("adv-toggle")) continue;
      kids.push(ch);
    }
    for (let j = 0; j < kids.length; j++) fixed.appendChild(kids[j]);
    if (!fixed.children.length) {
      fixed.remove();
      return;
    }
    const anchor = sep ? sep.nextSibling : (head ? head.nextSibling : node.firstChild);
    node.insertBefore(fixed, anchor);
  }

  function fillToneEqPanel(node, col, inModel, swapped) {
    node._toneInModel = inModel;
    node._toneSwapped = swapped;
    ensureEqCurveBlock(node);
    node.querySelectorAll(".eq-y span").forEach((tick,i)=>{tick.textContent=["+15","+7.5","0","−7.5","−15"][i];});
    const controls = ensureEqControls(node);
    // Discard neutral placeholder controls; retain the original curve receiver.
    for (const el of node.querySelectorAll(":scope > .eq-faders,:scope > .eq-btns")) el.remove();
    buildToneEqFaders(controls, inModel, swapped);
    buildToneFilterPanels(controls, inModel, swapped);
    buildToneEqDetail(node);
    const defaultSel = node.dataset.eqSelected || "p3";
    if (!TONE_EQ_FADER_BANDS.some(band => band.key === defaultSel)) node.dataset.eqSelected = "p3";
    setToneEqSelection(node, node.dataset.eqSelected || "p3");
    syncFilterPanels(node, lastState && lastState.param_live);
  }

  function buildToneColumn(col, node) {
    node.classList.add("strip-model");
    node.classList.remove("disabled-block");
    node.dataset.slot = String(col.slot);
    node.dataset.strip = "tone";
    stripModelAdditions(node);
    restoreNeutralChrome(node);
    takeNeutralChrome(node);
    decorateModelStripHead(node, col);
    const inModel = {};
    for (let i = 0; i < col.params.length; i++) inModel[col.params[i].id] = col.params[i];
    col.swapped = {};
    fillToneEqPanel(node, col, inModel, col.swapped);
    wrapEqFixed(node);
    layoutToneEqPanel(node);
    node.appendChild(buildParamList(col, col.swapped));
    setupOutput(node);
    const advCol = Object.assign({}, col, {
      advanced_count: advancedParamsRemaining(col, col.swapped),
    });
    const adv = buildAdvancedToggle(advCol, node);
    if (adv) node.appendChild(adv);
    applyAdvancedVisibility(col.slot_name, node);
    return node;
  }

  function setupOutput(card) {
    const list = card.querySelector(".plist");
    const rows = new Map(Array.from(card.querySelectorAll(".prow"),r=>[r.dataset.id,r]));
    const names = {
      lufs_mode:"Measure LUFS",
      norm_on:"Normalization", norm_target_lufs:"Target", norm_max_db:"Max Boost",
      norm_fast_db_s:"Fast Rate", norm_fast_s:"Fast Time", norm_slow_db_s:"Slow Rate",
      norm_deadzone_db:"Dead Zone", norm_capture_silence_s:"Capture Silence",
      norm_silence_reset_s:"Silence Reset", norm_regate_s:"Re-gate", norm_jump_lu:"Jump",
      norm_jump_s:"Jump Time", norm_fast_down_db_s:"Fast Down", norm_reset_ramp_ms:"Reset Ramp",
      loud_on:"Loudness", loud_bass_db:"Bass Boost", loud_high_db:"Treble Boost",
      loud_bass_hz:"Bass Freq", loud_high_hz:"Treble Freq", loud_start_db:"Start", loud_full_db:"Full",
      night_on:"Night Mode", night_thr_db:"Threshold", night_max_db:"Max Boost",
      night_ratio:"Ratio", night_attack_ms:"Attack", night_release_ms:"Release",
      night_gate_db:"Gate", night_full_db:"Full"
    };
    function place(parent,key) {
      const row = rows.get("out."+key);
      if (!row) return;
      const label = row.querySelector(".plab");
      if (label && names[key]) {
        label.title = label.textContent;
        label.textContent = names[key];
        row.querySelector("input,select")?.setAttribute("aria-label",names[key]);
      }
      row.classList.remove("hidden");
      parent.append(row);
    }
    place(list,"lufs_mode");
    for (const [prefix,keys] of [["norm",["target_lufs","max_db"]],["loud",["bass_db","high_db"]],["night",["thr_db","max_db"]]]) {
      const box = document.createElement("div");
      box.className = "sg-output-group";
      place(box,prefix+"_on");
      for (const key of keys) place(box,prefix+"_"+key);
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent = localText("Дополнительно");
      const fields = document.createElement("div");
      fields.className = "sg-output-fields";
      details.append(summary,fields);
      for (const [id,row] of rows) {
        if (row.parentElement===list && id.startsWith("out."+prefix+"_")) place(fields,id.slice(4));
      }
      if (fields.childElementCount) {
        box.append(details);
        details.addEventListener("toggle",()=>{
          if (details.open && card.classList.contains("sg-editor")) list.scrollTop +=
            box.getBoundingClientRect().top-list.getBoundingClientRect().top;
        });
      }
      if (box.childElementCount) list.append(box);
    }
  }

  function buildOutputColumn(col, node) {
    node.classList.add("strip-model");
    node.classList.toggle("strip-generic", !col.known);
    node.dataset.slot = String(col.slot);
    // Drop a list left by a previous model before adding the new one: no stale
    // value may survive a rebuild.
    stripModelAdditions(node);
    restoreNeutralChrome(node);
    takeNeutralChrome(node);

    const head = node.querySelector(".strip-h");
    if (head) {
      const badge = document.createElement("span");
      badge.className = "cpu-badge ro-badge" + (col.read_only ? " is-readonly" : "");
      badge.textContent = col.read_only ? localText("только чтение") : localText("управление");
      badge.title = col.read_only ? localText(READ_ONLY_TIP) : localText(WRITE_TIP);
      head.appendChild(badge);
    }

    // A parameter that owns a step-4a placeholder is rendered in the placeholder.
    const inModel = {};
    for (let i = 0; i < col.params.length; i++) inModel[col.params[i].id] = col.params[i];
    // `swapped` collects ONLY the ids that moved into a placeholder: those must
    // be skipped by the list, everything else of the slot still belongs in it.
    col.swapped = {};
    fillOutputPlaceholders(node, col, inModel);

    // Wrap the step-4a body FIRST, before the list exists: the loop takes every
    // remaining child into .out-fixed, so the list must be appended afterwards,
    // as a sibling. (Appending it first put it INSIDE the flexing block, where it
    // collapsed to a few pixels and showed no parameters at all.)
    const fixed = document.createElement("div");
    fixed.className = "out-fixed";
    while (node.children.length > 2) {
      fixed.appendChild(node.children[2]);
    }
    node.appendChild(fixed);

    // The list and the ADVANCED control are siblings of .out-fixed, not part of
    // it, so they can never take space from the meters or the fader.
    node.appendChild(buildParamList(col, col.swapped));
    setupOutput(node);
    const adv = buildAdvancedToggle(col, node);
    if (adv) node.appendChild(adv);
    applyAdvancedVisibility(col.slot_name, node);
    return node;
  }

  /** Map a step-4a output placeholder to the model parameter that replaces it. */
  const OUT_PLACEHOLDERS = [
    { sel: '.out-toggles .sw:nth-child(1)', id: "out.norm_on" },
    { sel: '.out-toggles .sw:nth-child(2)', id: "out.loud_on" },
    { sel: '.out-toggles .sw:nth-child(3)', id: "out.night_on" },
    { sel: ".lufs-box .lufs-val", id: null }, // LUFS is a meter, not a parameter
  ];

  /**
   * Replace each placeholder toggle with the model's control for the same
   * parameter, in the same place, when the model has it. The placeholder is
   * removed, never left next to the model row: one parameter, one control.
   */
  function fillOutputPlaceholders(node, col, inModel) {
    for (let i = 0; i < OUT_PLACEHOLDERS.length; i++) {
      const spec = OUT_PLACEHOLDERS[i];
      if (!spec.id) continue;
      const el = node.querySelector(spec.sel);
      if (!el) continue;
      const param = inModel[spec.id];
      if (!param) continue;
      const sw = el.closest ? el.closest(".sw") || el : el;
      const row = buildParamRow(param);
      row.classList.add("placeholder-swap");
      if (sw && sw.parentNode) sw.parentNode.replaceChild(row, sw);
      col.swapped[spec.id] = true;
    }
  }

  function ingestLogLines(lines) {
    if (!lines || !lines.length) return 0;
    const fresh = [];
    for (let i = 0; i < lines.length; i++) {
      const entry = lines[i];
      const seq = entry.seq || 0;
      if (seq <= lastLogSeq) continue;
      lastLogSeq = seq;
      fresh.push(entry);
    }
    if (!fresh.length) {
      updateLogTitle(lastState);
      return 0;
    }
    // Paused: DOM is frozen; queue bounded lines for resume.
    if (logPaused) {
      for (let i = 0; i < fresh.length; i++) enqueuePaused(fresh[i]);
      // The collapsed preview must keep following the newest line even while
      // the view is paused — otherwise collapsing shows a stale line.
      setLogPreviewFromEntry(fresh[fresh.length - 1]);
      return fresh.length;
    }
    if (isLogCollapsed()) appendToBacklog(fresh);
    else renderLogBatch(fresh);
    updateLogTitle(lastState);
    return fresh.length;
  }

  // Test hooks (filter / pause) — no behavior change for users.
  window.__pultLog = {
    matchesFilter: logMatchesFilter,
    normalizeLevel: normalizeLogLevel,
    getLastSeq: function () { return lastLogSeq; },
    getPaused: function () { return logPaused; },
    getPausedArrived: function () { return logPausedArrived; },
    getPausedOverflow: function () { return logPausedOverflow; },
    getQueued: function () { return logPausedQueue.length; },
    getPending: function () { return logPending.length; },
    getEvicted: function () { return evictedTotal(); },
    getDomCount: function () { return els.logBody ? els.logBody.children.length : 0; },
    getTopSeq: function () {
      const first = els.logBody && els.logBody.firstElementChild;
      return first ? Number(first.dataset.seq) : 0;
    },
    getScrollTop: function () { return els.logBody ? els.logBody.scrollTop : 0; },
    getHeight: function () { return logHeightPx; },
    getGeneration: function () { return logGeneration; },
    getTitle: function () { return logTitleText; },
    getEvictedLabel: function () {
      return els.logEvicted ? els.logEvicted.textContent : "";
    },
    getPausedLabel: function () {
      return els.logPausedCount ? els.logPausedCount.textContent : "";
    },
    getVisibleCount: function () {
      const body = els.logBody;
      if (!body) return 0;
      let n = 0;
      for (let i = 0; i < body.children.length; i++) {
        if (!body.children[i].classList.contains("hidden")) n++;
      }
      return n;
    },
    ingestLines: ingestLogLines,
    // Simulate a get_logs reply that arrives after "Очистить".
    applyReply: applyLogReply,
    isOpen: function () {
      return els.logDrawer && !els.logDrawer.classList.contains("collapsed");
    },
    getMissed: function () { return logMissed; },
    getPreview: function () { return els.logPreview ? els.logPreview.textContent : ""; },
    setMissed: function (n) { logMissed = Number(n) || 0; updateEvictedLabel(); },
    getCatsOn: function () { return Object.assign({}, logCatsOn); },
    getConsoleMode: function () { return logConsoleMode; },
    getConsoleHidden: function () {
      return els.logConsoleHidden ? els.logConsoleHidden.textContent : "";
    },
    getUartCount: function () {
      const body = els.logBody;
      if (!body) return 0;
      let n = 0;
      for (let i = 0; i < body.children.length; i++) {
        if (body.children[i].dataset.cat === "console") n++;
      }
      return n;
    },
  };

  // Console test hooks (no behaviour change for users).
  window.__pultConsole = {
    isModalOpen: consoleModalOpen,
    /** Connect without touching the modal (simulates an outside click path). */
    connect: function () { return connectConsoleFlow(); },
    cancel: function () { closeConsoleModal(false); },
    ok: function () { closeConsoleModal(true); },
    getChoice: function () { return consoleChoice; },
    getPort: function () { return consolePort; },
    getOptions: function () {
      const sel = els.consoleSelect;
      if (!sel) return [];
      const out = [];
      for (let i = 0; i < sel.options.length; i++) {
        out.push({
          value: sel.options[i].value,
          text: sel.options[i].textContent,
          disabled: !!sel.options[i].disabled,
        });
      }
      return out;
    },
    getStatusText: function () {
      return els.consoleStatus ? els.consoleStatus.textContent : "";
    },
    getTitle: function () { return logTitleText; },
    isConnectVisible: function () {
      return !!(els.consoleConnect && !els.consoleConnect.classList.contains("hidden"));
    },
    isDisconnectVisible: function () {
      return !!(els.consoleDisconnect && !els.consoleDisconnect.classList.contains("hidden"));
    },
    /** Last state applied to the UI (evaluate_js cannot await JS promises). */
    getState: function () {
      if (!lastState) return null;
      return {
        console: lastState.console || null,
        log_meta: lastState.log_meta || null,
        demo: !!lastState.demo,
      };
    },
  };

  function applyVolumeUi(ui) {
    if (lastState) lastState.volume_ui = ui;
    const locked = !ui || ui.locked;
    if (els.volBlock) {
      els.volBlock.classList.toggle("vol-locked", locked);
      els.volBlock.title = locked ? (ui && ui.hint) || "" : "";
    }
    if (els.volHint) {
      els.volHint.textContent = (ui && ui.hint) || localText("Модуль ещё не сообщил громкость");
    }
    if (els.volReadout) {
      els.volReadout.textContent = (ui && ui.readout) || "—";
    }
    const disable = locked;
    [els.volFader, els.volPlus, els.volMinus, els.volMute, els.balSlider].forEach(function (el) {
      if (el) el.disabled = disable;
    });
    if (els.balRow) els.balRow.classList.toggle("disabled-block", locked);

    if (!ui || locked) {
      if (els.balReadout) els.balReadout.textContent = "—";
      if (els.volMute) els.volMute.classList.remove("on");
      return;
    }
    if (!volGesture && els.volFader && ui.fader_cdb != null) {
      els.volFader.value = String(ui.fader_cdb);
    }
    if (els.volMute) {
      els.volMute.classList.toggle("on", !!ui.mute);
      els.volMute.textContent = ui.mute ? "Mute ●" : "Mute";
    }
    // Follow module whenever the user is not actively dragging balance
    // (focus alone must not freeze the thumb).
    if (els.balSlider && ui.balance_thumb != null && !balGesture) {
      els.balSlider.value = String(ui.balance_thumb);
    }
    if (els.balReadout && ui.balance_db != null && !balGesture) {
      const b = ui.balance_db;
      els.balReadout.textContent = (b > 0 ? "+" : "") + String(b);
    }
  }

  function api() {
    return window.pywebview && window.pywebview.api;
  }

  let stopping = false;
  let activeCalls = 0;
  window.stopUiPolling = () => {
    stopping = true;
    return activeCalls;
  };
  async function call(method) {
    if (stopping) return null;
    const a = api();
    if (!a || !a[method]) return null;
    const args = Array.prototype.slice.call(arguments, 1);
    activeCalls++;
    try { return await a[method].apply(a, args); }
    finally { activeCalls--; }
  }

  function scheduleState() {
    setTimeout(pollState, STATE_MS);
  }

  var meterPollTimer = null;
  function scheduleMeters() {
    if (meterPollTimer) clearTimeout(meterPollTimer);
    meterPollTimer = setTimeout(pollMeters, METERS_MS);
  }
  function stopMeterPoll() {
    if (meterPollTimer) {
      clearTimeout(meterPollTimer);
      meterPollTimer = null;
    }
  }

  function scheduleDevicePresets() {
    setTimeout(pollDevicePresets, DEVICE_PRESETS_MS);
  }

  function presetStatusText(dp) {
    if (!dp) return "";
    if (dp.status === "list") return localText("Загрузка списка…");
    if (dp.status === "preview") return localText("Чтение пресета…");
    if (dp.status === "applying") {
      if (dp.apply_ack && !dp.apply_synced) return localText("ACK получен, ожидание синхронизации…");
      return localText("Применение…");
    }
    if (dp.status === "error" && localText(dp.error)) return String(localText(dp.error));
    if (dp.last_applied_id) return localText("Применён: ") + dp.last_applied_id;
    return "";
  }

  function formatPresetPreview(dp) {
    const p = dp && dp.preview;
    if (!p || !p.summary) return localText("Просмотр: выберите пресет");
  try {
    return JSON.stringify(p.summary, null, 2);
  } catch (e) {
    return localText("Просмотр недоступен");
  }
  }

  function applyDevicePresets(dp) {
    if (!els.devicePresetsPanel) return;
    const avail = !!(dp && dp.available);
    els.devicePresetsPanel.classList.toggle("is-active", avail);
    els.devicePresetsPanel.classList.toggle("disabled-block", !avail);
    if (els.devicePresetsGate) {
      els.devicePresetsGate.textContent = avail
        ? (dp.items && dp.items.length ? dp.items.length + localText(" пресет(ов)") : localText("список пуст"))
        : (dp && localText(dp.gate_reason)) || localText("недоступно");
    }
    const busy = dp && ["list", "preview", "applying"].indexOf(dp.status) >= 0;
    if (els.btnDevicePresetRefresh) {
      els.btnDevicePresetRefresh.disabled = !avail || busy;
    }
    if (els.devicePresetSelect) {
      const prev = els.devicePresetSelect.value;
      els.devicePresetSelect.disabled = !avail || busy;
      const items = (dp && dp.items) || [];
      let html = '<option value="">—</option>';
      for (let i = 0; i < items.length; i++) {
        const it = items[i];
        const id = it.id || "";
        const name = it.name || id.slice(0, 8);
        html += '<option value="' + id + '">' + name + "</option>";
      }
      els.devicePresetSelect.innerHTML = html;
      if (prev && items.some(function (x) { return x.id === prev; })) {
        els.devicePresetSelect.value = prev;
      } else if (dp && dp.selected_id) {
        els.devicePresetSelect.value = dp.selected_id;
      }
    }
    const canApply = !!(dp && dp.can_apply);
    if (els.btnDevicePresetApply) {
      const sel = els.devicePresetSelect && els.devicePresetSelect.value;
      els.btnDevicePresetApply.disabled = !avail || !canApply || busy || !sel;
      const deny = (dp && dp.apply_denied_reason) || localText("нужен Admin");
      els.btnDevicePresetApply.title =
        avail && !canApply ? deny : localText("Применить выбранный пресет на устройстве");
    }
    if (els.devicePresetPreview) {
      els.devicePresetPreview.textContent = formatPresetPreview(dp);
    }
    if (els.devicePresetStatus) {
      els.devicePresetStatus.textContent = presetStatusText(dp);
    }
  }

  async function pollDevicePresets() {
    if (stopping) return;
    try {
      const dp = await call("get_device_presets");
      if (dp) applyDevicePresets(dp);
    } catch (e) { /* survive */ }
    scheduleDevicePresets();
  }

  async function pollState() {
    if (stopping) return;
    const seq = actionSeq;
    try {
      const st = await call("get_state");
      // Ignore a poll that finished after a newer user action (out-of-order js_api).
      if (seq !== actionSeq) {
        scheduleState();
        return;
      }
      if (st) applyState(st);
    } catch (e) { /* survive */ }
    try {
      await fetchNewLogs();
    } catch (e2) { /* survive */ }
    scheduleState();
  }

  async function pollMeters() {
    if (stopping) return;
    try {
      const m = await call("get_meters");
      applyMeters(m);
    } catch (e) {
      applyMeters(null);
    }
    scheduleMeters();
  }

  els.btnRefresh.addEventListener("click", async function () {
    await call("refresh_ports");
    try {
      const st = await call("get_state");
      if (st) applyState(st);
    } catch (e) { /* ignore */ }
  });

  els.portSelect.addEventListener("change", async function () {
    const v = els.portSelect.value;
    if (v === "auto") await call("set_port", "auto", "");
    else if (v.indexOf("manual:") === 0) await call("set_port", "manual", v.slice(7));
    try {
      const st = await call("get_state");
      if (st) applyState(st);
    } catch (e) { /* ignore */ }
  });

  els.logBody.addEventListener("scroll", function () {
    if (logPaused) return;
    logFollow = nearLogBottom();
  });

  if (els.logCatToggles) {
    els.logCatToggles.addEventListener("click", function (ev) {
      const btn = ev.target.closest(".log-cat");
      if (!btn) return;
      const cat = btn.getAttribute("data-cat");
      if (!cat) return;
      logCatsOn[cat] = !btn.classList.contains("on");
      btn.classList.toggle("on", logCatsOn[cat]);
      applyLogFilters();
      persistLogUiSettings();
    });
  }
  if (els.logConsoleMode) {
    els.logConsoleMode.addEventListener("change", function () {
      logConsoleMode = els.logConsoleMode.value === "all" ? "all" : "important";
      applyLogFilters();
      persistLogUiSettings();
    });
  }

  // ---- console controls -------------------------------------------------
  if (els.consoleSelect) {
    els.consoleSelect.addEventListener("change", async function () {
      const v = els.consoleSelect.value;
      let mode = "off";
      let port = "";
      if (v === "auto") mode = "auto";
      else if (v.indexOf("port:") === 0) {
        mode = "manual";
        port = v.slice(5);
      }
      try { await call("set_console_choice", mode, port); } catch (e) { /* ignore */ }
      try {
        const st = await call("get_state");
        if (st) applyState(st);
      } catch (e2) { /* ignore */ }
    });
  }
  if (els.consoleConnect) {
    els.consoleConnect.addEventListener("click", function () {
      connectConsoleFlow();
    });
  }
  if (els.consoleDisconnect) {
    els.consoleDisconnect.addEventListener("click", async function () {
      try { await call("disconnect_console"); } catch (e) { /* ignore */ }
      try {
        const st = await call("get_state");
        if (st) applyState(st);
      } catch (e2) { /* ignore */ }
    });
  }
  if (els.consoleModalOk) {
    els.consoleModalOk.addEventListener("click", function () { closeConsoleModal(true); });
  }
  if (els.consoleModalCancel) {
    els.consoleModalCancel.addEventListener("click", function () { closeConsoleModal(false); });
  }
  if (els.consoleModal) {
    els.consoleModal.addEventListener("click", function (ev) {
      // Click on the dimmed backdrop = cancel.
      if (ev.target === els.consoleModal) closeConsoleModal(false);
    });
  }
  document.addEventListener("keydown", function (ev) {
    if (!consoleModalOpen()) return;
    if (ev.key === "Escape") {
      ev.preventDefault();
      closeConsoleModal(false);
    } else if (ev.key === "Enter") {
      ev.preventDefault();
      closeConsoleModal(true);
    }
  });

  els.logToggle.addEventListener("click", function () {
    const open = els.logDrawer.classList.contains("collapsed");
    setLogDrawerOpen(open, true);
  });

  if (els.logLevel) {
    els.logLevel.addEventListener("change", applyLogFilters);
  }
  if (els.logSearch) {
    els.logSearch.addEventListener("input", applyLogFilters);
  }
  if (els.logPause) {
    els.logPause.addEventListener("click", function () {
      logPaused = !logPaused;
      els.logPause.textContent = logPaused ? localText("Продолжить") : localText("Пауза");
      els.logPause.classList.toggle("on", logPaused);
      if (!logPaused) {
        // Resume: one batch, then jump to the end.
        const queued = logPausedQueue;
        logPausedQueue = [];
        logPausedArrived = 0;
        // Lines pushed out of the paused queue are gone for good — keep them
        // in the evicted total after leaving pause.
        logEvicted += logPausedOverflow;
        logPausedOverflow = 0;
        updatePausedCount();
        logFollow = true;
        if (queued.length) {
          if (isLogCollapsed()) appendToBacklog(queued);
          else {
            logDomCount = els.logBody.children.length;
            renderLogBatch(queued);
          }
        }
        els.logBody.scrollTop = els.logBody.scrollHeight;
        updateEvictedLabel();
      } else {
        logFollow = false;
      }
    });
  }
  if (els.logClear) {
    els.logClear.addEventListener("click", async function () {
      // Invalidate any in-flight get_logs before it can re-add cleared lines.
      logGeneration += 1;
      try {
        await call("clear_logs");
      } catch (e) { /* ignore */ }
      els.logBody.innerHTML = "";
      logDomCount = 0;
      logPending = [];
      logPausedQueue = [];
      logEvicted = 0;
      logMissed = 0;
      logPausedOverflow = 0;
      logPausedArrived = 0;
      updatePausedCount();
      updateConsoleHiddenLabel(0);
      setLogPreviewFromEntry(null);
      try {
        const res = await call("get_logs", 0);
        if (res && typeof res.last_seq === "number") lastLogSeq = res.last_seq;
        if (res && typeof res.missed === "number") logMissed = res.missed;
      } catch (e2) { /* ignore */ }
      updateEvictedLabel();
      updateLogTitle(lastState);
    });
  }

  if (els.logResize) {
    els.logResize.addEventListener("pointerdown", function (ev) {
      if (els.logDrawer.classList.contains("collapsed")) return;
      ev.preventDefault();
      const startY = ev.clientY;
      const startH = logHeightPx;
      const ptr = ev.pointerId;
      try { els.logResize.setPointerCapture(ptr); } catch (e) { /* ignore */ }

      function onMove(e) {
        // Dragging the top edge up increases height.
        const next = startH + (startY - e.clientY);
        applyLogHeight(next, false);
      }
      function onUp() {
        els.logResize.removeEventListener("pointermove", onMove);
        els.logResize.removeEventListener("pointerup", onUp);
        els.logResize.removeEventListener("pointercancel", onUp);
        applyLogHeight(logHeightPx, true);
      }
      els.logResize.addEventListener("pointermove", onMove);
      els.logResize.addEventListener("pointerup", onUp);
      els.logResize.addEventListener("pointercancel", onUp);
    });
  }

  window.addEventListener("resize", function () {
    if (!els.logDrawer.classList.contains("collapsed")) {
      applyLogHeight(logHeightPx, false);
    }
  });

  function enqueueVolume(opts) {
    const seq = ++actionSeq;
    volChain = volChain.then(async function () {
      const res = await call(
        "apply_volume",
        opts.volume_cdb,
        opts.mute,
        opts.balance_db,
        opts.gesture || null
      );
      if (seq !== actionSeq) return null;
      if (res && res.volume_ui) applyVolumeUi(res.volume_ui);
      return res;
    }).catch(function () { return null; });
    return volChain;
  }

  function enqueueNudge(delta) {
    const seq = ++actionSeq;
    volChain = volChain.then(async function () {
      const res = await call("nudge_volume", delta);
      if (seq !== actionSeq) return null;
      if (res && res.volume_ui) applyVolumeUi(res.volume_ui);
      return res;
    }).catch(function () { return null; });
    return volChain;
  }

  function enqueueMuteToggle() {
    const seq = ++actionSeq;
    volChain = volChain.then(async function () {
      const res = await call("toggle_mute");
      if (seq !== actionSeq) return null;
      if (res && res.volume_ui) applyVolumeUi(res.volume_ui);
      return res;
    }).catch(function () { return null; });
    return volChain;
  }

  /** Pure geometry helpers (also used by automated UI tests). */
  window.__pult_slider_hit_thumb = function (el, clientX, clientY, vertical) {
    const rect = el.getBoundingClientRect();
    const min = Number(el.min);
    const max = Number(el.max);
    const val = Number(el.value);
    const t = max === min ? 0 : (val - min) / (max - min);
    const half = 12;
    // Not laid out yet (zero or tiny track): every press would count as the thumb.
    if ((vertical ? rect.height : rect.width) <= 2 * half) return false;
    if (vertical) {
      // writing-mode:vertical-lr + direction:rtl → max at top.
      const y = rect.top + (1 - t) * rect.height;
      return (
        Math.abs(clientY - y) <= half &&
        clientX >= rect.left - 4 &&
        clientX <= rect.right + 4
      );
    }
    const x = rect.left + t * rect.width;
    return (
      Math.abs(clientX - x) <= half &&
      clientY >= rect.top - 4 &&
      clientY <= rect.bottom + 4
    );
  };

  window.__pult_slider_value_from_delta = function (el, startVal, dx, dy, vertical) {
    const rect = el.getBoundingClientRect();
    const min = Number(el.min);
    const max = Number(el.max);
    const step = Number(el.step) || 1;
    const span = max - min;
    let raw;
    if (vertical) {
      const h = Math.max(1, rect.height);
      // Pointer down → lower value (toward min / quieter on this fader).
      raw = startVal - (dy / h) * span;
    } else {
      const w = Math.max(1, rect.width);
      raw = startVal + (dx / w) * span;
    }
    const snapped = Math.round(raw / step) * step;
    return Math.max(min, Math.min(max, snapped));
  };

  function bindCustomSlider(el, opts) {
    if (!el) return;
    const vertical = !!opts.vertical;
    let dragging = false;
    let startVal = 0;
    let startX = 0;
    let startY = 0;
    let moved = false;
    let lastVal = 0;

    function setGesture(on) {
      if (opts.setGesture) opts.setGesture(on);
    }

    function onDown(e) {
      if (el.disabled) return;
      // Own all pointer behaviour — never let the native range seek to the click.
      e.preventDefault();
      if (!window.__pult_slider_hit_thumb(el, e.clientX, e.clientY, vertical)) {
        return; // track press: ignore entirely, even if the pointer later moves
      }
      // preventDefault would leave the control unfocused; restore focus for keys.
      try {
        el.focus({ preventScroll: true });
      } catch (err) {
        el.focus();
      }
      dragging = true;
      moved = false;
      startVal = Number(el.value);
      lastVal = startVal;
      startX = e.clientX;
      startY = e.clientY;
      setGesture(true);
      try {
        el.setPointerCapture(e.pointerId);
      } catch (err) { /* ignore */ }
      if (opts.onStart) opts.onStart();
    }

    function onMove(e) {
      if (!dragging) return;
      e.preventDefault();
      const dx = e.clientX - startX;
      const dy = e.clientY - startY;
      if (!moved && Math.abs(dx) < 1 && Math.abs(dy) < 1) return;
      moved = true;
      const next = window.__pult_slider_value_from_delta(el, startVal, dx, dy, vertical);
      if (next === lastVal) return;
      lastVal = next;
      el.value = String(next);
      if (opts.onMove) opts.onMove(next);
    }

    function onUp(e) {
      if (!dragging) return;
      dragging = false;
      setGesture(false);
      try {
        el.releasePointerCapture(e.pointerId);
      } catch (err) { /* ignore */ }
      if (opts.onEnd) opts.onEnd(moved, lastVal, startVal);
    }

    el.addEventListener("pointerdown", onDown);
    el.addEventListener("pointermove", onMove);
    el.addEventListener("pointerup", onUp);
    el.addEventListener("pointercancel", onUp);
    // Block native input/change from keyboard or leftover browser behaviour.
    el.addEventListener("input", function (e) {
      e.preventDefault();
    });
    el.addEventListener("change", function (e) {
      e.preventDefault();
    });

    el.addEventListener("keydown", function (e) {
      if (el.disabled) return;
      const step = Number(el.step) || 1;
      let delta = 0;
      // Every key is one slider step (no Home/End/Page jump).
      if (vertical) {
        if (e.key === "ArrowUp" || e.key === "ArrowRight" || e.key === "PageUp" || e.key === "End") {
          delta = step;
        } else if (e.key === "ArrowDown" || e.key === "ArrowLeft" || e.key === "PageDown" || e.key === "Home") {
          delta = -step;
        } else {
          return;
        }
      } else {
        if (e.key === "ArrowRight" || e.key === "ArrowUp" || e.key === "PageUp" || e.key === "End") {
          delta = step;
        } else if (e.key === "ArrowLeft" || e.key === "ArrowDown" || e.key === "PageDown" || e.key === "Home") {
          delta = -step;
        } else {
          return;
        }
      }
      e.preventDefault();
      const min = Number(el.min);
      const max = Number(el.max);
      const next = Math.max(min, Math.min(max, Number(el.value) + delta));
      el.value = String(next);
      // Complete discrete action — never leave gesture flags stuck.
      setGesture(false);
      if (opts.onKey) opts.onKey(next);
    });
  }

  function bindVolume() {
    if (!els.volFader) return;

    bindCustomSlider(els.volFader, {
      vertical: true,
      setGesture: function (on) { volGesture = on; },
      onStart: function () {
        enqueueVolume({ gesture: "start" });
      },
      onMove: function (cdb) {
        enqueueVolume({ volume_cdb: cdb, gesture: "move" });
      },
      onEnd: function (moved, cdb) {
        if (moved) enqueueVolume({ volume_cdb: cdb, gesture: "end" });
        else enqueueVolume({ gesture: "end" });
      },
      onKey: function (cdb) {
        enqueueVolume({ volume_cdb: cdb });
      },
    });

    if (els.volPlus) {
      els.volPlus.addEventListener("click", function () {
        enqueueNudge(1.0);
      });
    }
    if (els.volMinus) {
      els.volMinus.addEventListener("click", function () {
        enqueueNudge(-1.0);
      });
    }
    if (els.volMute) {
      els.volMute.addEventListener("click", function () {
        enqueueMuteToggle();
      });
    }
    if (els.balSlider) {
      bindCustomSlider(els.balSlider, {
        vertical: false,
        setGesture: function (on) { balGesture = on; },
        onStart: function () {
          enqueueVolume({ gesture: "start" });
        },
        onMove: function (b) {
          if (els.balReadout) {
            els.balReadout.textContent = (b > 0 ? "+" : "") + String(b);
          }
          enqueueVolume({ balance_db: b, gesture: "move" });
        },
        onEnd: function (moved, b) {
          if (moved) enqueueVolume({ balance_db: b, gesture: "end" });
          else enqueueVolume({ gesture: "end" });
        },
        onKey: function (b) {
          if (els.balReadout) {
            els.balReadout.textContent = (b > 0 ? "+" : "") + String(b);
          }
          enqueueVolume({ balance_db: b });
        },
      });
    }
  }
  bindVolume();

  function bindDemo() {
    document.getElementById("demoSilence").addEventListener("change", function (e) {
      call("demo_action", "silence", e.target.checked);
    });
    document.getElementById("demoStopMeters").addEventListener("change", function (e) {
      call("demo_action", "stop_meters", e.target.checked);
    });
    document.getElementById("demoUnplug").addEventListener("click", function () {
      call("demo_action", "unplug");
    });
    document.getElementById("demoReplug").addEventListener("click", function () {
      call("demo_action", "replug");
    });
    document.getElementById("demoReboot").addEventListener("click", function () {
      call("demo_action", "reboot");
    });
    document.getElementById("demoFormat").addEventListener("click", function () {
      call("demo_action", "format", { rate_hz: 48000, slot_bits: 16 });
    });
    document.getElementById("demoVolKey").addEventListener("click", function () {
      call("demo_action", "volume_key", 1.0);
    });
    document.getElementById("demoLog").addEventListener("click", function () {
      call("demo_action", "log", localText("демо: событие журнала"));
    });
  }
  bindDemo();

  function bindDevicePresets() {
    if (els.btnDevicePresetRefresh) {
      els.btnDevicePresetRefresh.addEventListener("click", async function () {
        try { await call("refresh_device_presets"); } catch (e) { /* ignore */ }
        try {
          const dp = await call("get_device_presets");
          if (dp) applyDevicePresets(dp);
        } catch (e2) { /* ignore */ }
      });
    }
    if (els.devicePresetSelect) {
      els.devicePresetSelect.addEventListener("change", async function () {
        const id = els.devicePresetSelect.value;
        if (!id) return;
        try { await call("read_device_preset", id); } catch (e) { /* ignore */ }
      });
    }
  let presetApplyId = "";
    function closePresetModal(ok) {
      if (els.presetApplyModal) els.presetApplyModal.classList.add("hidden");
      const id = presetApplyId;
      presetApplyId = "";
      if (ok && id) {
        call("apply_device_preset", id).then(function () {
          return call("get_device_presets");
        }).then(function (dp) {
          if (dp) applyDevicePresets(dp);
        }).catch(function () { /* ignore */ });
      }
    }
    if (els.btnDevicePresetApply) {
      els.btnDevicePresetApply.addEventListener("click", function () {
        const id = els.devicePresetSelect && els.devicePresetSelect.value;
        if (!id) return;
        presetApplyId = id;
        const opt = els.devicePresetSelect.selectedOptions[0];
        const label = opt ? opt.textContent : id;
        if (els.presetApplyModalText) {
          els.presetApplyModalText.textContent =
            localText("Применить пресет «") + label + localText("» на устройстве?");
        }
        if (els.presetApplyModal) els.presetApplyModal.classList.remove("hidden");
      });
    }
    if (els.presetApplyModalOk) {
      els.presetApplyModalOk.addEventListener("click", function () { closePresetModal(true); });
    }
    if (els.presetApplyModalCancel) {
      els.presetApplyModalCancel.addEventListener("click", function () { closePresetModal(false); });
    }
    if (els.presetApplyModal) {
      els.presetApplyModal.addEventListener("click", function (ev) {
        if (ev.target === els.presetApplyModal) closePresetModal(false);
      });
    }
  }
  bindDevicePresets();

  window.addEventListener("pywebviewready", function () {
    // Start polling immediately; settings load must not delay log/meters.
    pollState();
    pollMeters();
    pollDevicePresets();
    loadUiSettings();
  });

  applyState({
    demo: false,
    connected: false,
    link_status: "offline",
    port_open: false,
    ports: [],
    port_mode: "auto",
    format: null,
    meters: null,
    volume: null,
    firmware: "",
    opened_port: "",
  });
  updateLogTitle({ demo: false, opened_port: "" });

  // DOM regression hook: the real render/apply functions, not a reimplementation.
  window.__pultUi = {
    renderModel: renderModel,
    applyState: applyState,
    applyMeters: applyMeters,
    applyWidgetMeters: applyWidgetMeters,
    applyModelSummary: applyModelSummary,
    applyAuthoritativeParams: applyAuthoritativeParams,
    applyState: applyState,
    getParamGesture: function () { return paramGesture; },
    getParamLocal: function (id) {
      const loc = paramLocalById[id];
      return loc ? Object.assign({}, loc) : null;
    },
    seedParamLocal: function (id, loc) {
      if (loc) paramLocalById[id] = loc;
      else delete paramLocalById[id];
    },
    disarmParamGesture: disarmParamGesture,
    pollState: pollState,
    paintParamValueCell: paintParamValueCell,
    pollMeters: pollMeters,
    stopMeterPoll: stopMeterPoll,
    selectToneEq: function (key) {
      const section = document.querySelector('section[data-strip="tone"]');
      if (section) setToneEqSelection(section, key);
    },
    toneEqAcceptanceMetrics: toneEqAcceptanceMetrics,
    toneEqSwappedIds: toneEqSwappedIds,
    toneEqGeometry: function () {
      const section = document.querySelector('section[data-strip="tone"]');
      if (!section) return null;
      const accept = toneEqAcceptanceMetrics(section);
      const fixed = section.querySelector(".eq-fixed");
      const gain = section.querySelector(".eq-gain-row input[type=range]");
      const plot = section.querySelector(".eq-plot");
      const pb = toneEqBox(plot);
      const gb = toneEqBox(gain);
      return {
        eqFixed: !!fixed,
        plot: pb ? { w: pb.w, h: pb.h } : { w: 0, h: 0 },
        gainSlider: gb ? { w: gb.w, h: gb.h } : { w: 0, h: 0 },
        selected: section.dataset.eqSelected || "",
        detailRows: section.querySelectorAll(".eq-detail-body .prow").length,
        acceptance: accept,
      };
    },
    paramScale: {
      PARAM_SCALE_LOG: PARAM_SCALE_LOG,
      logScaleOk: logScaleOk,
      paramUsesLogScale: paramUsesLogScale,
      sliderPositionFromValue: sliderPositionFromValue,
      valueFromSliderPosition: valueFromSliderPosition,
      quantizeParamValue: quantizeParamValue,
    },
  };
})();
