(() => {
  const button=document.querySelector("#lineOpen");
  const box=document.createElement("dialog");
  box.id="linePanel";
  box.setAttribute("aria-labelledby","lineTitle");
  document.body.append(box);
  let sample={}, demo=false, enabled=false, checked=false, boot, ru, last;
  let noClock=false, demoAt=0, found=18, fixed=16, flash=0, refused=false;
  const t=(a,b)=>ru?a:b;
  function add(parent,tag,text="",cls=""){
    const e=document.createElement(tag);
    e.textContent=text;
    e.className=cls;
    parent.append(e);
    return e;
  }
  function row(parent,key,value){
    const r=add(parent,"div","","lineRow");
    add(r,"span",key);
    add(r,"b",value??"—");
    return r;
  }
  function render(){
    const d=sample;
    const label=t("Линия I²S","I²S line");
    const status={
      unknown:t("Нет данных","No data"),ok:t("Такты стабильны","Clocks stable"),
      fault:t("Сбой тактов линии","Clock fault"),missing:t("Нет тактов от источника","No source clock"),
      click:t("Обнаружены щелчки","Clicks detected")
    }[d.status];
    const hint=t("По журналу нельзя определить обрыв DIN. Тишина не означает обрыв.",
      "The log cannot detect a broken DIN wire. Silence does not mean a broken wire.");
    button.dataset.line=box.dataset.line=d.status;
    button.title=label+" · "+status+(d.last_bad?" · "+t("Последний сбой ","Last fault ")+d.last_bad:"")+"\n"+hint;
    button.setAttribute("aria-label",button.title);
    if(!box.open) return;
    const expanded=box.querySelector("details")?.open;
    const scroll=box.scrollTop, focus=document.activeElement?.id;
    box.replaceChildren();
    const h=add(box,"header","","lineRow");
    add(h,"strong",label).id="lineTitle";
    if(demo) add(h,"small",t("ДЕМО","DEMO"));
    const close=add(h,"button","×");
    close.id="lineClose";
    close.title=t("Закрыть","Close");
    close.onclick=()=>box.close();
    const body=add(box,"section");
    const state=add(body,"div","","lineState");
    add(state,"i"); add(state,"strong",status);
    if(d.last_bad) row(body,t("Последний сбой тактов","Last clock fault"),d.last_bad);
    if(d.status==="unknown") add(body,"small",d.control?t("Модуль пока не ответил.","No answer from the module yet."):
      t("Эта прошивка передаёт данные только через консоль: выберите порт консоли внизу, в журнале, и нажмите «Подключить».",
        "This firmware reports only through the console: pick the console port in the log below and press Connect."));
    add(body,"h4",t("Щелчки","Clicks"));
    /* The module looks for clicks only while repair is on. Zero while it is
     * off means "not searched", not "no clicks". */
    const idle=d.repair===false, seen=v=>idle&&!d.found?null:v;
    row(body,t("Найдено","Detected"),seen(d.found));
    row(body,t("Исправлено","Repaired"),seen(d.fixed));
    row(body,t("Поздно","Too late"),seen(d.late));
    if(idle) add(body,"small",t("Поиск идёт только при включённом исправлении.",
      "Clicks are searched only while repair is on.")).id="lineIdle";
    const details=add(body,"details");
    details.open=!!expanded;
    add(details,"summary",t("Подробности","Details")).id="lineMore";
    for(const key of [d.control?"rate":"fps","clk_good","clk_bad","clk_skip","clk_last","skipped","lost_steps"])
      row(details,key,d[key]);
    add(details,"small",hint);
    const repair=t("Исправление щелчков","Click repair");
    if(!demo && d.control){
      const toggle=add(body,"button",repair);
      toggle.id="lineRepair";
      toggle.setAttribute("role","switch");
      toggle.setAttribute("aria-checked",String(!!d.repair));
      toggle.disabled=d.repair==null||d.pending!=null;
      toggle.onclick=()=>ask("set_click_repair",!d.repair);
      add(body,"small",d.repair&&!d.working?
        t("На этой частоте исправление не работает, нужны 44,1 или 48 кГц.","Repair works at 44.1 and 48 kHz only."):
        d.working?t("Звук задержан на ","Sound is delayed by ")+d.delay+t(" мс. После перезапуска выключено."," ms. Off after restart."):
        t("Задержка около 50 мс. После перезапуска выключено.","Adds about 50 ms of latency. Off after restart."));
      const test=add(body,"button",d.pending===2?t("Проверяю…","Checking…"):t("Проверить провода","Check wiring"));
      test.id="lineCheck";
      test.disabled=d.repair==null||d.pending!=null;
      test.onclick=()=>ask("check_i2s_wires");
      if(d.wires){
        const results=add(body,"div","","lineRow");
        for(const pin of ["BCLK","LRCK","DIN"]) add(results,"span",pin+"  "+d.wires[pin],"wire "+d.wires[pin]);
        add(body,"small",t("DIN проверяется только при музыке.","DIN requires music for testing."));
      }
      const why=refused?"failed":d.error;
      if(why) add(body,"small",({busy:t("Модуль занят, повторите.","The module is busy, try again."),
        timeout:t("Модуль не ответил, повторите.","No answer from the module, try again."),
        denied:t("Управляет другой пульт.","Another remote is in control.")}[why])||
        t("Не получилось, повторите.","That did not work, try again.")).id="lineError";
    } else if(!demo){
      row(body,repair,d.repair==null?"—":d.repair?t("Вкл","On"):t("Выкл","Off"));
    } else {
      const simulation=add(details,"label",t("Демо без тактов ","Simulate missing clocks "));
      const clock=add(simulation,"input");
      clock.type="checkbox";
      clock.id="lineSimMissing";
      clock.checked=noClock;
      clock.onchange=()=>{noClock=clock.checked;checked=false;last=null;};
      const toggle=add(body,"button",repair);
      toggle.id="lineRepair";
      toggle.setAttribute("role","switch");
      toggle.setAttribute("aria-checked",String(enabled));
      toggle.title=t("Задержка около 50 мс. После перезапуска выключено.",
        "Adds about 50 ms of latency. Off after restart.");
      toggle.onclick=()=>{enabled=!enabled;sample.repair=enabled;demoAt=performance.now();render();};
      add(body,"small",toggle.title);
      const test=add(body,"button",t("Проверить провода","Check wiring"));
      test.id="lineCheck";
      test.disabled=d.status==="unknown";
      test.onclick=()=>{checked=true;render();};
      if(checked){
        const results=add(body,"div","","lineRow");
        for(const pin of ["BCLK","LRCK","DIN"]){
          const value=pin==="DIN"?(d.music?"OK":"UNSURE"):d.status==="missing"?"NO":"OK";
          add(results,"span",pin+"  "+value,"wire "+value);
        }
        add(body,"small",t("DIN проверяется только при музыке.","DIN requires music for testing."));
      }
    }
    box.scrollTop=scroll;
    if(focus) box.querySelector("#"+CSS.escape(focus))?.focus({preventScroll:true});
  }
  async function ask(name,...args){
    refused=false;
    for(const e of box.querySelectorAll("#lineRepair,#lineCheck")) e.disabled=true;
    let ok=false;
    try{ok=await window.pywebview.api[name](...args);}catch(_){}
    refused=!ok;
    last=null;
  }
  button.onclick=()=>{refused=false;box.showModal();render();box.querySelector("#lineClose").focus();};
  window.linePanel={update(st){
    ru=document.documentElement.lang==="ru";
    if(demo!==!!st.demo || boot!==st.i2s_boot){
      noClock=enabled=checked=false;
      boot=st.i2s_boot;
      demoAt=performance.now(); found=18; fixed=16; flash=0;
    }
    demo=!!st.demo;
    sample=st.i2s||{status:"unknown"};
    if(demo && st.link_status==="online"){
      const now=performance.now(), music=!document.querySelector("#demoSilence")?.checked;
      if(now-demoAt>=10000){
        demoAt=now;
        if(enabled && music && !noClock){
          found++;
          fixed++;
          flash=now+1500;
        }
      }
      sample={status:noClock?"missing":now<flash?"click":"ok",repair:enabled,found,fixed,late:2,skipped:found-fixed-2,
        lost_steps:0,clk_good:220+found,clk_bad:0,clk_skip:1,clk_last:0,
        fps:noClock?0:(st.format?.rate_hz||48000),music:music&&!noClock};
    } else if(demo) {
      checked=false;
    }
    const key=JSON.stringify([ru,demo,sample,boot]);
    if(last!==key){last=key;render();}
  }};
})();
