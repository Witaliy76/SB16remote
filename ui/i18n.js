// Local UI only. Never rebuild a DSP control or send a device command here.
window.languages = (() => {
  const menu = document.getElementById("language");
  let catalogs = {}, current = "ru";
  const t = (key, fallback) => catalogs[current]?.[key] ?? catalogs.en?.[key] ?? fallback ?? key;

  function bind(node, key, fallback) {
    if (node.dataset.msg !== key) node.dataset.msg = key;
    const message = t(key, fallback);
    if (node.textContent !== message) node.textContent = message;
  }

  function render() {
    const system = navigator.language.toLowerCase().split("-")[0];
    current = menu.value === "auto" ? (Object.hasOwn(catalogs, system) ? system : "en") : menu.value;
    document.documentElement.lang = current;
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
    for (const [code, messages] of Object.entries(catalogs)) {
      menu.add(new Option(messages.name, code));
    }
    menu.value = Object.hasOwn(catalogs, saved) ? saved : "auto";
    render();
    menu.disabled = false;
    menu.onchange = async () => {
      render();
      menu.disabled = true;
      try {
        const result = await call("set_ui_settings", {language: menu.value});
        if (!result?.ok) throw new Error();
      } catch {
        menu.title = t("failed");
        console.warn(menu.title);
      } finally {
        menu.disabled = false;
      }
    };
  }
  return {init, bind, t};
})();
