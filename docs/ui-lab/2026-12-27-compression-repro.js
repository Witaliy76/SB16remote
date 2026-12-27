// Runs the REAL studioCompression() from the reviewed pult in headless Edge.
// Usage (Windows, Node 22+): node docs/ui-lab/2026-12-27-compression-repro.js. Exit code 1 = the slider is stuck.
// Real mouse input goes through CDP; the module is replaced by a stub that confirms each band in 150 ms.
const fs = require("fs"), path = require("path"), { spawn } = require("child_process");
const src = fs.readFileSync(path.join(__dirname, "../../ui/app.js"), "utf8").replace(/\r\n/g, "\n");
const a = src.indexOf("  function studioCompression("), b = src.indexOf("\n  function studioMeterHint(", a);
if (a < 0 || b < 0) throw new Error("studioCompression not found");
const original = src.slice(a, b);
function page(fn) {
  return `<!doctype html><meta charset=utf-8><style>#sgComp{width:400px}</style><div id=card>
<div class=mb-quality><select><option data-enum-key=hq>hq</option></select></div>
${[1,2,3,4,5,6].map(i => `<div class=prow data-id="multiband.thr_${i}_ofs_db"><div class=mb-offset><input type=range min=-12 max=12 step=0.1 value=0></div></div>`).join("")}
<div id=host></div></div><script>
const by={"multiband.quality":{status:"live",value:0,generation:1,session_id:1,epoch:1}};
for(let i=1;i<=6;i++)by["multiband.thr_"+i+"_ofs_db"]={status:"live",value:0,generation:0};
let lastState={}, gen=1; window.moves=[]; window.downs=[];
const liveItemForId=id=>by[id], localText=s=>s, blockWritesAllowed=()=>true;
const paramWriteSettled=i=>!!i&&["live","confirmed","unchanged"].includes(i.status);
const quantizeParamValue=(v,lo,hi,st)=>Math.min(hi,Math.max(lo,Math.round(v/st)*st));
const studioEvent=(n,t)=>moves.push(t);
async function sendParam(id,v){const g=++gen;by[id]={...by[id],status:"pending",generation:g};
 setTimeout(()=>{by[id]={status:"confirmed",value:v,generation:g}},150);return {ok:true,generation:g};}
${fn}
const card=document.getElementById("card");studioCompression(card,document.getElementById("host"));
document.getElementById("sgComp").addEventListener("pointerdown",e=>downs.push(e.target.disabled));
setInterval(()=>card._syncCompression(),100);
window.st=()=>{const s=document.getElementById("sgComp");return {disabled:s.disabled,value:s.value,min:s.min,max:s.max,
 shown:document.querySelector("output").textContent,note:document.querySelector("small").textContent,compressing:!!card._compressing,moves,pointerdownWhileDisabled:downs}};
</script>`;
}
const sleep = ms => new Promise(r => setTimeout(r, ms));
(async () => {
  const dir = fs.mkdtempSync(path.join(require("os").tmpdir(), "sgcomp-")), prof = path.join(dir, "prof_" + Date.now());
  const edge = spawn("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    ["--headless=new", "--remote-debugging-port=0", "--no-first-run", "--user-data-dir=" + prof, "about:blank"], { stdio: "ignore" });
  try {
    const pf = path.join(prof, "DevToolsActivePort");
    for (let i = 0; i < 100 && !fs.existsSync(pf); i++) await sleep(100);
    await sleep(300);
    const port = fs.readFileSync(pf, "utf8").split("\n")[0].trim();
    const ver = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
    console.log(ver.Browser);
    const t = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find(x => x.type === "page");
    const ws = new WebSocket(t.webSocketDebuggerUrl);
    await new Promise(r => ws.onopen = r);
    let n = 0; const wait = new Map();
    ws.onmessage = m => { const d = JSON.parse(m.data); if (wait.has(d.id)) { wait.get(d.id)(d); wait.delete(d.id); } };
    const send = (method, params = {}) => new Promise(r => { wait.set(++n, r); ws.send(JSON.stringify({ id: n, method, params })); });
    const ev = async e => { const r = await send("Runtime.evaluate", { expression: e, returnByValue: true }); if (r.result.exceptionDetails) throw new Error(JSON.stringify(r.result.exceptionDetails)); return r.result.result.value; };
    const mouse = (type, x, y) => send("Input.dispatchMouseEvent", { type, x, y, button: "left", buttons: type === "mouseReleased" ? 0 : 1, clickCount: 1 });
    const name = "current", fn = original; let stuck = false; for (const again of [false, true]) {
      const f = path.join(dir, name + ".html"); fs.writeFileSync(f, page(fn));
      await send("Page.navigate", { url: "file:///" + f.replace(/\\/g, "/") }); await sleep(700);
      const r = JSON.parse(await ev("JSON.stringify(document.getElementById('sgComp').getBoundingClientRect())"));
      const y = r.y + r.height / 2, mid = r.x + r.width / 2;
      await mouse("mousePressed", mid, y); await mouse("mouseMoved", mid - 60, y); await mouse("mouseReleased", mid - 60, y);
      if (again) { await sleep(300); await mouse("mousePressed", mid - 60, y); await mouse("mouseReleased", mid - 60, y); }
      await sleep(3500);
      const st = await ev("st()"); stuck = stuck || st.disabled; console.log(st.disabled ? "FAIL" : "PASS", again ? "press again while writing:" : "single drag:", JSON.stringify(st));
    }
    if (stuck) process.exitCode = 1;
    ws.close();
  } finally { edge.kill(); }
})().catch(e => { console.error("FAIL", e); process.exitCode = 1; });
