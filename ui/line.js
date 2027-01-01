(() => {
  const button=document.querySelector("#lineOpen");
  const box=document.createElement("dialog");
  box.id="linePanel";
  box.setAttribute("aria-labelledby","lineTitle");
  document.body.append(box);
  // Hidden controls should not retain tooltips in the previous language.
  box.addEventListener("close",()=>{if(!box.open) box.replaceChildren();});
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
    const hint=t("По счётчикам обрыв DIN не виден. Тишина не означает обрыв.",
      "Counters cannot detect a broken DIN wire. Silence does not mean the wire is broken.");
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
    const counts=add(body,"div","","lineRow lineCounts");
    row(counts,t("Найдено","Detected"),seen(d.found));
    row(counts,t("Исправлено","Repaired"),seen(d.fixed));
    row(counts,t("Поздно","Too late"),seen(d.late));
    if(idle) add(body,"small",d.found?
      t("Поиск выключен. Показаны прежние результаты.","Detection off. Showing earlier counts."):
      t("Щелчки не искали. Исправление выключено.","Clicks not checked. Repair is off.")).id="lineIdle";
    const details=add(body,"details");
    details.open=!!expanded;
    add(details,"summary",t("Подробности","Details")).id="lineMore";
    for(const key of [d.control?"rate":"fps","clk_good","clk_bad","clk_skip","clk_last","skipped","lost_steps"])
      row(details,key,d[key]);
    add(details,"small",hint);
    const repair=t("Исправление щелчков","Click repair");
    const on=t("Вкл","On"), off=t("Выкл","Off");
    if(demo){
      const simulation=add(details,"label",t("Демо без тактов ","Simulate missing clocks "));
      const clock=add(simulation,"input");
      clock.type="checkbox";
      clock.id="lineSimMissing";
      clock.checked=noClock;
      clock.onchange=()=>{noClock=clock.checked;checked=false;last=null;};
    }
    if(demo || d.control){
      const active=demo?enabled:d.repair;
      const toggle=add(body,"button",repair);
      toggle.id="lineRepair";
      toggle.setAttribute("role","switch");
      toggle.setAttribute("aria-checked",String(!!active));
      add(toggle,"strong",active==null?"—":active?on:off);
      toggle.disabled=d.repair==null||d.pending!=null;
      toggle.onclick=()=>{
        if(!demo) return ask("set_click_repair",!d.repair);
        enabled=!enabled;
        sample.repair=enabled;
        demoAt=performance.now();
        render();
      };
      const unavailable=active && d.working===false;
      if(unavailable) add(body,"small",t("На этой частоте не работает. Нужны 44,1 или 48 кГц.",
        "Inactive at this rate. Requires 44.1 or 48 kHz."),"lineWarning");
      const delay=d.working && d.delay!=null?d.delay:t("около 50","about 50");
      toggle.title=t("Задержка ","Audio delay: ")+delay+t(" мс. После перезапуска выключено."," ms. Off after restart.");
      add(body,"small",toggle.title);
      const test=add(body,"button",d.pending===2?t("Проверяю…","Checking…"):t("Проверить провода","Check wiring"));
      test.id="lineCheck";
      test.title=t("Для проверки DIN включи музыку.","Play music to check DIN.");
      test.disabled=toggle.disabled;
      test.onclick=()=>{
        if(!demo) return ask("check_i2s_wires");
        checked=true;
        render();
      };
      const clockResult=d.status==="missing"?"NO":"OK";
      const wires=demo?(checked?{BCLK:clockResult,LRCK:clockResult,DIN:d.music?"OK":"UNSURE"}:null):d.wires;
      if(wires && d.pending!==2){
        const results=add(body,"div","","lineRow");
        for(const pin of ["BCLK","LRCK","DIN"]){
          const value=wires[pin];
          add(results,"span",pin+"  "+value,"wire "+value).title={
            OK:t("Сигнал есть","Signal detected"),NO:t("Нет сигнала","No signal"),
            UNSURE:t("Не удалось определить","Inconclusive")
          }[value];
        }
        add(body,"small",test.title);
      }
      const why=refused?"failed":d.error;
      if(why) add(body,"small",({busy:t("Модуль занят. Попробуй ещё раз.","The module is busy, try again."),
        timeout:t("Модуль не ответил. Попробуй ещё раз.","No answer from the module, try again."),
        denied:t("Управляет другой пульт.","Another remote is in control.")}[why])||
        t("Не удалось выполнить команду. Попробуй ещё раз.","That did not work, try again.")).id="lineError";
    } else {
      row(body,repair,d.repair==null?"—":d.repair?on:off);
    }
    body.append(details);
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
      noClock=enabled=checked=refused=false;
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
