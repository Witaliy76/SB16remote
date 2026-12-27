// Run with node --test tests/studio_compression.test.js
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const src = fs.readFileSync(path.join(__dirname, "../ui/app.js"), "utf8");
const start = src.indexOf("  function studioCompression(");
const end = src.indexOf("  function studioMeterHint(", start);
assert.ok(start >= 0 && end > start);

for (const event of ["pointerdown", "input"]) {
  test("Compression ignores " + event + " between confirmed bands", async () => {
    const slider = { valueAsNumber: 0 };
    const host = { isConnected: true, querySelector: s => s === "input" ? slider : {} };
    const values = { "multiband.quality": {value: 0} };
    const controls = [1,2,3].map(i => {
      const id = "multiband.thr_" + i + "_ofs_db";
      values[id] = {value: 0};
      return {min:-12, max:12, step:0.1, closest: () => ({dataset:{id}})};
    });
    const card = {
      querySelectorAll: () => controls,
      querySelector: () => ({options:[{dataset:{enumKey:"eco"}}]})
    };
    let writes = 0;
    const context = {
      performance, lastState: {}, document: {documentElement: {lang:"en"}},
      localText: s => s, studioEvent: () => {}, blockWritesAllowed: () => true,
      paramWriteSettled: item => !!item, liveItemForId: id => values[id],
      quantizeParamValue: v => v, setTimeout: resolve => resolve(),
      async sendParam(id, value) {
        values[id] = {value, generation: ++writes};
        // All controls are readable again but the group is still writing.
        if (writes === 1) {
          assert.ok(slider.disabled && card._compressing);
          slider["on" + event]();
          slider.onpointerup();
        }
        return {ok:true, generation:writes};
      }
    };
    vm.runInNewContext(src.slice(start, end) + "\nstudioCompression", context)(card, host);
    slider.onpointerdown();
    slider.valueAsNumber = 10;
    slider.oninput();
    await slider.onchange();
    assert.equal(writes, 3);
    assert.equal(slider.disabled, false);
    assert.equal(slider.value, 0);
  });
}
