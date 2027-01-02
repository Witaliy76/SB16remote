// The pult core over stdin/stdout, for tests/js_view_parity.py.
// In:  {"rx": hex} or {"call": name, "args": [...]}. Out: {"tx": hex} or {"answer": ...}.
import { createInterface } from "node:readline";
import { Pult } from "../pult.js";

const say = (message) => process.stdout.write(`${JSON.stringify(message)}\n`);
const pult = new Pult((bytes) => say({ tx: Buffer.from(bytes).toString("hex") }));
pult.opened();
setInterval(() => pult.tick(), 10);
createInterface({ input: process.stdin }).on("line", (line) => {
  const { rx, call, args = [] } = JSON.parse(line);
  if (rx) pult.receive(Buffer.from(rx, "hex"));
  else say({ answer: pult.api[call](...args) ?? null });
}).on("close", () => process.exit());
