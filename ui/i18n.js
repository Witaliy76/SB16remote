// Local UI only. Never rebuild a DSP control or send a device command here.
window.languages = (() => {
  const menu = document.getElementById("language");
  let catalogs = {}, current = "ru";
  const t = (key, fallback) => catalogs[current]?.[key] ?? catalogs.en?.[key] ?? fallback ?? key;

  let source = new Map();
  function translate(value, index = source) {
    if (typeof value !== "string") return value;
    const raw = value.trim(), key = index.get(raw);
    return key ? value.replace(raw, () => t(key, raw)) : value;
  }

  // Refresh existing controls in place, without touching user data or event listeners.
  const original = new WeakMap();
  function refresh(previous) {
    const index = new Map(Object.entries(previous).map(([k, v]) => [v, k]));
    const skip = ".mono-choice button,.mono-choice option,#devicePresetSelect,#portSelect option:not([value=auto]),#consoleSelect option[value^=port],#logBody,#logPreview,#language,script,style,[contenteditable],#fwLabel,#aboutFirmware";
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode;
      if (!node.data.trim() || node.parentElement.closest(skip)) continue;
      const saved = original.get(node);
      const raw = node.parentElement.dataset.sourceLabel || (saved && saved.last === node.data ? saved.raw : node.data);
      // Preserve native audio terms such as Release when returning to Russian.
      const result = translate(raw, source);
      if (source.has(raw.trim())) original.set(node, {raw, last: result});
      else if (index.has(raw.trim()) && !node.parentElement.closest(".plab,.sg-knob")) {
        node.data = translate(raw, index);
        continue;
      }
      if (result !== node.data) node.data = result;
    }
    const chunks = [...index.keys()].filter(str => str && str.length > 2)
      .sort((a,b) => b.length - a.length);
    const escape = s => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const pattern = new RegExp("(?<![\\p{L}\\p{N}_.])(" + chunks.map(escape).join("|") + ")(?![\\p{L}\\p{N}_])", "gu");
    const message = str => str.replace(pattern, match => translate(match,index));
    for (const el of document.querySelectorAll("[placeholder],[title],[aria-label]")) {
      if (el.closest(skip)) continue;
      for (const attr of ["placeholder","title","aria-label"]) {
        const old = el.getAttribute(attr);
        if (old) el.setAttribute(attr, message(old));
      }
    }
    for (const el of document.querySelectorAll("#studioEntries li,#logTitle,#studioHint")) {
      if (!el.children.length) el.textContent = message(el.textContent);
    }
    document.dispatchEvent(new Event("languagechange-ui"));
    const hint = document.getElementById("studioHint");
    if (hint) {
      hint.classList.remove("active");
      hint.textContent = translate("Наведи указатель на регулятор, чтобы узнать, что изменится на слух.");
      hint.title = hint.textContent;
    }
    document.title = t("brand");
    for (const key of ["session","mandatory","station"]) {
      document.documentElement.style.setProperty("--msg-"+key, JSON.stringify(t(key)));
    }
  }

  function bind(node, key, fallback) {
    if (node.dataset.msg !== key) node.dataset.msg = key;
    const message = t(key, fallback);
    if (node.textContent !== message) node.textContent = message;
  }

  function render() {
    const previous = catalogs[current];
    const system = navigator.language.toLowerCase().split("-")[0];
    current = menu.value === "auto" ? (Object.hasOwn(catalogs, system) ? system : "en") : menu.value;
    document.documentElement.lang = current;
    refresh(previous);
    document.querySelectorAll("[data-msg]").forEach(node => bind(node, node.dataset.msg, node.textContent));
    for (const id of ["language","portSelect","btnRefreshPorts","connStatus","studioAbout"]) {
      const node = document.getElementById(id);
      if (node) node.title = t(id, node.title);
    }
    menu.setAttribute("aria-label", t("language"));
    menu.options[0].text = t("auto");
    const count = document.querySelector("#studioEntries")?.childElementCount;
    if (count) document.getElementById("studioEvents").textContent = t("actions") + " · " + count;
  }

  async function init(call, saved) {
    catalogs = await call("get_ui_languages") || {};
    if (!catalogs.en || !catalogs.ru) return;
    source = new Map(Object.entries(catalogs.ru).map(([k,v]) => [v,k]));
    for (const [code, messages] of Object.entries(catalogs)) {
      menu.add(new Option(messages.name, code));
    }
    menu.value = Object.hasOwn(catalogs, saved) ? saved : "auto";
    render();
    menu.disabled = false;
    menu.onchange = async () => {
      const language = menu.value;
      delete menu.dataset.error;
      menu.disabled = true;
      try {
        render();
        const result = await call("set_ui_settings", {language});
        if (!result?.ok) throw new Error();
      } catch (error) {
        menu.dataset.error = String(error.stack || error);
        menu.title = t("failed");
        console.warn(menu.title);
      } finally {
        menu.disabled = false;
      }
    };
  }
  return {init, bind, t, translate};
})();
