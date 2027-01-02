// Lets the desktop page (ui/) run in a browser: same window.pywebview.api, data over WebSocket.
import { Pult } from "../pult.js";

const SETTINGS_KEY = "dfe-web-settings";
const DEFAULTS = {
  log_drawer_open: false, log_drawer_height_px: 220, console_mode: "off", console_port: "",
  log_cats: { action: true, link: true, sound: true, module: true, console: true },
  log_console_mode: "important", preset_write_mode: "now",
};

function settings() {
  try {
    return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(SETTINGS_KEY) ?? "{}") };
  } catch {
    return { ...DEFAULTS };
  }
}

function client_id() {
  // randomUUID() needs https; getRandomValues() works on a plain local address.
  return crypto.getRandomValues(new Uint8Array(16));
}

let socket = null;
const pult = new Pult((bytes) => {
  if (socket?.readyState === WebSocket.OPEN) socket.send(bytes);
}, { client_id: client_id() });

function connect() {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${scheme}://${location.host}/dfews`);
  socket.binaryType = "arraybuffer";
  socket.onopen = () => pult.opened();
  socket.onmessage = ({ data }) => {
    if (data instanceof ArrayBuffer) pult.receive(new Uint8Array(data));
  };
  socket.onclose = () => {
    pult.closed();
    setTimeout(connect, 1500);
  };
}

const local = {
  get_ui_settings: () => settings(),
  set_ui_settings: (changes) => {
    try {
      localStorage.setItem(SETTINGS_KEY, JSON.stringify({ ...settings(), ...changes }));
      return { ok: true };
    } catch {
      return { ok: false };
    }
  },
  get_ui_languages: async () => {
    if (globalThis.DFE_LANGUAGES) return globalThis.DFE_LANGUAGES; // put in by make_page.mjs
    const names = ["en", "ru"];
    const files = await Promise.all(names.map((name) => fetch(`locales/${name}.json`).then((r) => r.json())));
    return Object.fromEntries(names.map((name, i) => [name, files[i]]));
  },
};

const api = Object.fromEntries(
  Object.entries({ ...pult.api, ...local }).map(([name, answer]) => [name, async (...args) => answer(...args)]),
);
window.pywebview = { api };
document.documentElement.classList.add("web-view");
setInterval(() => pult.tick(), 20);
connect();
window.dispatchEvent(new Event("pywebviewready"));
