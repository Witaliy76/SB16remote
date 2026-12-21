"use strict";
const assert = require("node:assert/strict");
const {bootApp} = require("./pult_d164_meter_display_dom.js");
bootApp();
const ui = window.__pultUi;
const id = "tone.hpf_on";
ui.renderModel({epoch:1, proto:1, layout_fp:1, param_count:1, slot_count:1,
  read_only:false, columns:[{slot:0, slot_name:"tone", title:"tone", known:true,
  params:[{id, name:"HPF",has_label:true,advanced:false,value:0,text:"off",
    type:2,scale:0,min:0,max:1,step:1,read_only:false}],
  expected:[],advanced_count:0,read_only:false,block:{can_disable:true,enabled:true}}]});
let reply;
window.pywebview = {api:{set_param:()=>new Promise(resolve=>{reply=resolve;})}};
document.querySelector('.prow[data-id="tone.hpf_on"]').querySelector(".pchip").click();
assert.ok(ui.getParamLocal(id));
assert.equal(typeof reply,"function");
ui.applyState({demo:true,port_open:false,link_status:"offline",param_live:null,volume_ui:null});
assert.equal(ui.getParamLocal(id),null);
reply({ok:true,generation:1});
setImmediate(()=>{
  assert.equal(ui.getParamLocal(id),null,"late bridge reply restored offline intent");
  console.log("PASS late reply after disconnect");
});