// Pack ui/ and js/ into one file for the radio: js/dist/dfe.html.gz. Run: node js/tools/make_page.mjs
// Needs esbuild: npx downloads it, or set ESBUILD to its path.
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { gzipSync } from "node:zlib";

const root = new URL("../../", import.meta.url).pathname;
const read = (name) => readFileSync(`${root}ui/${name}`, "utf8");
const esbuild = (args, input) => {
  const own = process.env.ESBUILD;
  return execFileSync(own ?? "npx", [...(own ? [] : ["--yes", "esbuild@0.28.2"]), "--minify", "--charset=utf8", ...args],
    { input, encoding: "utf8", maxBuffer: 1 << 26 });
};
const script = (code, attrs = "") => `<script${attrs}>${code.replaceAll("</script", "<\\/script")}</script>`;

const languages = Object.fromEntries(["en", "ru"].map((name) => [name, JSON.parse(read(`locales/${name}.json`))]));
const main = esbuild(["--bundle", "--format=esm", `${root}js/web/main.js`]);
const phone = esbuild(["--loader=css"], readFileSync(`${root}js/web/phone.css`, "utf8"));
const html = read("index.html")
  .replace(/<link rel="stylesheet" href="([^"]+)"\s*\/?>/g, (_, name) => `<style>${esbuild(["--loader=css"], read(name))}</style>`)
  .replace(/<script src="([^"]+)"><\/script>/g, (_, name) => script(esbuild(["--loader=js"], read(name))))
  .replace("</head>", () => `<style>${phone}</style></head>`)
  .replace("</body>", () => script(`globalThis.DFE_LANGUAGES=${JSON.stringify(languages)}`) + script(main, ' type="module"') + "</body>");
const packed = gzipSync(html, { level: 9 });
mkdirSync(`${root}js/dist`, { recursive: true });
writeFileSync(`${root}js/dist/dfe.html.gz`, packed);
console.log(`dfe.html.gz: ${packed.length} bytes, unpacked ${Buffer.byteLength(html)}`);
