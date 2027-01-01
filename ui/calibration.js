(() => {
  const open=document.querySelector("#calOpen"), box=document.createElement("dialog");
  box.id="calBox";
  box.setAttribute("aria-labelledby","calTitle");
  document.body.append(box);
  let call,ru,info,state,profile,profiles,session,step,busy=false,epoch=0;
  let signal,channels,inverted,level,freq,trial,message;
  let stopping=false,closing=false,bypass=false;
  const interrupted=Symbol("priority request");
  const t=(a,b)=>ru?a:b;
  const title=()=>t("Калибровка акустики","Speaker calibration");
  const hz=()=>t(" Гц"," Hz"), db=()=>t(" дБ"," dB");
  const names=()=>t(["Встроенная","Внешняя","Своя"],["Internal","External","Custom"]);
  const steps=()=>t(["Каналы","Срез","Поправки","На музыке"],["Channels","Low cut","Corrections","Music"]);
  function node(parent,tag,text="",cls=""){
    const e=document.createElement(tag);
    e.textContent=text;
    e.className=cls;
    parent.append(e);
    return e;
  }
  function button(parent,text,fn,cls=""){
    const b=node(parent,"button",text,cls);
    b.type="button";
    b.onclick=()=>{
      if(fn===leave || fn===stop) priority(fn===leave);
      else run(()=>b.isConnected?fn():undefined);
    };
    return b;
  }
  async function rpc(a,data=null){
    // Do not start a second RPC in a multi-command action ahead of STOP.
    if((stopping || closing) && a!==6) throw interrupted;
    const stamp=epoch;
    const r=await call("calibration_command",a,data);
    if(stamp!==epoch) throw Error(t("Связь прервана","Disconnected"));
    if(r?.code!==0) throw Error(t(["","Проверь параметры","Модуль занят","Недоступно","Ошибка записи. Повтори сохранение."],
      ["","Check settings","Module busy","Unavailable","Write failed. Retry saving."])[r?.code]||t("Нет подтверждения","No confirmation"));
    return r.value;
  }
  const cmd=(a,...args)=>rpc(a,{session,args});
  function priority(close){
    closing ||= close;
    stopping ||= !close || session!=null;
    message=t("Останавливаю…","Stopping…");
    status();
    if(!busy) run(drain);
  }
  async function confirmedStop(){
    const stamp=epoch;
    while(box.open && epoch===stamp){
      try {
        await rpc(6);
        stopping=false;
        message="";
        return;
      } catch {
        if(epoch!==stamp) break;
        message=t("Стоп не подтверждён. Повторяю…","Stop not confirmed. Retrying…");
        status();
        await new Promise(resolve=>setTimeout(resolve,300));
      }
    }
    throw interrupted;
  }
  async function drain(){
    if(!box.open) return;
    if(stopping || (closing && session!=null)) await confirmedStop();
    if(closing){
      closing=false;
      await leave();
    } else {
      state=await rpc(8);
      draw();
    }
  }
  async function run(fn,poll=false){
    if(busy){
      if(!poll && busy==="poll"){
        const stamp=epoch;
        setTimeout(()=>{if(stamp===epoch && box.open && !stopping && !closing) run(fn);},30);
      }
      return;
    }
    busy=poll?"poll":true;
    if(!poll && fn!==drain) message="";
    try { await fn(); }
    catch(e){
      if(e===interrupted || stopping || closing) return;
      message=e.message;
      if(poll && session!=null){
        try {
          state=await rpc(8);
          if(state.mode===4){await home();message=t("Сеанс завершён","Session ended");}
        } catch { /* leave control to the module watchdog */ }
      }
    }
    finally {
      busy=false;
      box.querySelector("section")?.removeAttribute("inert");
      if(box.open && (stopping || closing)) run(drain);
      else status();
    }
  }
  async function home(){
    session=null;
    box.querySelector("section")?.setAttribute("inert","");
    info=await rpc(1);
    if(info.version!==1||info.size!==84) throw Error(t("Версия профиля не поддержана","Unsupported profile version"));
    state=await rpc(8);
    profiles=await rpc(10);
    profile=await rpc(11,state.active);
    step=-1;
    draw();
  }
  async function leave(){
    if(session!=null) await cmd(3);
    session=null;
    epoch++;
    box.close();
  }
  box.oncancel=e=>{e.preventDefault();priority(true);};
  open.onclick=()=>run(async()=>{
    box.replaceChildren();
    node(box,"p",title());
    node(box,"div").id="calStatus";
    button(box,t("Закрыть","Close"),leave);
    box.showModal();
    await home();
  });
  const row=p=>node(p,"div","","calRow");
  function summary(p){
    const g=row(p);
    for(const entry of profiles){
      const id=entry.id;
      button(g,entry.name||names()[id],async()=>{await rpc(12,id);await home();},
        state.active===id?"sel":"").disabled=state.active===id;
    }
    const off=!!(state.flags&128);
    const sw=button(p,t("Применять профиль","Apply profile"),
      async()=>{await rpc(17,off?1:0);await home();},off?"off":"sel");
    node(sw,"strong",off?t("Выключен","Off"):t("Включён","On"));
    sw.setAttribute("role","switch");
    sw.setAttribute("aria-checked",String(!off));
    node(p,"small",off?t("Слушаешь без профиля. После перезапуска питания он включится снова.",
      "All profile settings are bypassed until enabled or power cycled."):t("Выключи для сравнения без записи во флеш.","Switch off to compare without a flash write."));
    const grid=row(p);
    const speakers=node(grid,"div","","speakers");
    for(const key of ["L","R"]) node(speakers,"div",key,"speaker");
    const table=node(grid,"div","","calTable");
    for(const [k,v] of [
      [steps()[0],profile.flags&1?t("Моно","Mono"):profile.flags&4?"R / L":t("Стерео","Stereo")],
      [steps()[1],profile.slope?profile.cut/10+hz()+" · "+profile.slope+t(" дБ/окт"," dB/oct"):"—"],
      [steps()[2],profile.rows.length+" / "+info.count],
      [t("Полярность","Polarity"),profile.flags&2?t("Инверсия R","Invert R"):t("Обычная","Normal")]]){
      const r=row(table);node(r,"span",k);node(r,"b",v);
    }
    const actions=row(p);
    if(profile.id===2){
      const name=node(actions,"input");
      name.value=profile.name;
      name.placeholder=names()[2];
      name.setAttribute("aria-label",t("Имя","Name"));
      button(actions,t("Переименовать","Rename"),async()=>{
        const s=name.value.trim();
        if(!s||new TextEncoder().encode(s).length>31) throw Error(t("Имя от 1 до 31 байта","Name must be 1–31 bytes"));
        await rpc(16,s);await home();
      });
    }
    button(actions,t("Сбросить","Reset"),async()=>{
      if(confirm(t("Сбросить выбранный профиль?","Reset the selected profile?"))){await rpc(15,profile.id);await home();}
    });
    node(p,"small",t("При запуске калибровки музыка затихнет.","Music will fade out when calibration starts."));
  }
  function selector(p,labels,selected,set){
    const r=row(p);
    return labels.map((x,i)=>button(r,x,()=>{set(i);draw();},selected===i?"sel":""));
  }
  function number(p,label,v,min,max,scale,set){
    const l=node(p,"label",label);
    const e=node(l,"input");
    e.type="number";e.min=min/scale;e.max=max/scale;e.step=1/scale;e.value=v/scale;
    e.onchange=()=>{
      if(e.value!==""&&e.validity.valid) set(Math.round(+e.value*scale));
      else e.value=v/scale;
    };
    return e;
  }
  function check(p,label,on,set){
    const l=node(p,"label",label),e=node(l,"input");
    e.type="checkbox";e.checked=!!on;e.onchange=()=>set(e.checked);
    return e;
  }
  function generator(p){
    node(p,"small",t("Проверь, с какой стороны слышен шум.","Check which side the noise comes from."));
    const g=node(p,"fieldset");g.id="calGenerator";
    selector(g,t(["Розовый шум","Низкий шум","Тон"],["Pink noise","Bass noise","Tone"]),signal-1,i=>signal=i+1)
      .forEach((b,i)=>b.disabled=!(info.signals&(1<<i)));
    selector(g,t(["Левый","Правый","Оба"],["Left","Right","Both"]),channels-1,i=>{
      channels=i+1;if(channels!==3) inverted=false;
    });
    check(g,t("Противофаза","Out of phase"),inverted,v=>inverted=v).disabled=channels!==3;
    signalControls(p,false);
    const opts=row(p);
    for(const [i,label] of t(["Моно","Инверсия R","Поменять L/R"],["Mono","Invert R","Swap L/R"]).entries())
      check(opts,label,profile.flags&(1<<i),v=>profile.flags=v?profile.flags|(1<<i):profile.flags&~(1<<i));
  }
  function signalControls(p,cutTone){
    const tone=cutTone || signal===3;
    const controls=row(p);
    const l=node(controls,"label",t("Относительно предела","Relative to limit"));
    const slider=node(l,"input");
    slider.type="range";slider.min=info.low;slider.max=info.high;slider.value=level;
    const display=node(l,"b",level/10+db());
    slider.oninput=()=>{display.textContent=slider.value/10+db();};
    const tune=async()=>{if(state.mode===2) await cmd(5,level,tone?freq:0);};
    slider.onchange=()=>run(async()=>{level=+slider.value;await tune();});
    if(tone) number(controls,t("Тон, Гц","Tone, Hz"),freq,info.fmin,info.fmax,10,v=>{
      freq=v;
      if(state.mode===2) run(tune);
    }).id="calFrequency";
    const actions=row(p);
    button(actions,t("▶ Запустить","▶ Start"),async()=>{
      level=info.low;
      await cmd(4,cutTone?3:signal,cutTone?3:channels,cutTone?0:+inverted,level,tone?freq:0);
      state=await rpc(8);draw();
    },"sel").id="calStart";
    button(actions,t("■ Стоп","■ Stop"),stop,"stop");
    node(p,"small",t("Каждый запуск с минимального уровня. Автостоп через ","Each start uses minimum level. Auto stop after ")+info.seconds+t(" с."," s."));
  }
  async function stop(){
    await confirmedStop();
    state=await rpc(8);
    draw();
  }
  function cut(p){
    node(p,"p",t("Убери бас ниже частоты, которую колонки воспроизводят чисто.","Cut bass below the lowest frequency your speakers reproduce cleanly."));
    selector(p,[t("Выкл","Off"),"12"+db()+t("/окт","/oct"),"24"+db()+t("/окт","/oct")],
      [0,12,24].indexOf(profile.slope),i=>{
        profile.slope=[0,12,24][i];
        profile.cut=i?profile.cut||info.cutmin:0;
      });
    if(profile.slope) number(p,t("Срез, Гц","Cut, Hz"),profile.cut,info.cutmin,info.cutmax,10,v=>profile.cut=v).id="calCut";
    if(info.signals&4){
      signalControls(p,true);
      button(p,t("Взять эту частоту для среза","Use this frequency for the cut"),()=>{
        if(freq<info.cutmin || freq>info.cutmax) throw Error(t("Вне диапазона среза","Outside cut range"));
        profile.slope ||= info.slope;
        profile.cut=freq;
        draw();
      }).id="calUseTone";
    }
  }
  function corrections(p){
    node(p,"small",t("Можно пропустить. Сумма подъёмов до ","Optional. Total boost up to ")+info.boost/10+db());
    for(const [i,band] of profile.rows.entries()){
      const r=row(p);
      number(r,hz(),band[0],info.hzmin,info.hzmax,1,v=>band[0]=v);
      number(r,db(),band[1],info.floor,info.boost,10,v=>band[1]=v);
      number(r,"Q",band[2],info.qmin,info.qmax,100,v=>band[2]=v);
      button(r,"×",()=>{profile.rows.splice(i,1);draw();}).title=t("Удалить","Remove");
    }
    if(profile.rows.length<info.count) button(p,t("+ Поправка","+ Correction"),()=>{
      profile.rows.push([Math.min(1000,info.hzmax),0,Math.min(info.qmax,Math.max(100,info.qmin))]);draw();
    });
  }
  async function move(next){
    if(state.mode===2||state.mode===3) await stop();
    if(next===3){
      if(profile.rows.reduce((s,b)=>s+Math.max(0,b[1]),0)>info.boost ||
        profile.rows.some(([f,g])=>g>0&&10*f<profile.cut))
        throw Error(t("Проверь сумму подъёмов и частоты ниже среза.","Check total boost and frequencies below the cut."));
      await rpc(13,{session,profile});
      await cmd(9,1);
      trial=true;
      state=await rpc(8);
    }
    step=next;
    draw();
  }
  function draw(){
    box.replaceChildren();
    const h=node(box,"header","","calRow");
    node(h,"strong",title()).id="calTitle";
    node(h,"span",info.rate/1000+t(" кГц"," kHz"));
    button(h,"×",leave);
    const p=node(box,"section");
    if(step<0) summary(p);
    else {
      const tabs=row(p);
      steps().forEach((label,i)=>node(tabs,"span",(i+1)+" "+label,i===step?"current":""));
      if(step===3){
        const note=node(p,"small",t("Включён полный обход DSP. Подъёмы профиля сейчас не слышны. Срез и вырезы работают.",
          "Full DSP bypass is on. Profile boosts are inaudible. The low cut and frequency cuts still work."),"off");
        note.id="calBypass";
        note.hidden=!bypass;
        node(p,"p",t("Сравни настройки на одной и той же музыке.","Compare profiles on the same music."));
        const r=row(p);
        t(["До","После"],["Before","After"]).forEach((label,i)=>button(r,label,async()=>{
          await cmd(9,i);state=await rpc(8);trial=!!(state.flags&16);draw();
        },+trial===i?"sel":""));
      } else [generator,cut,corrections][step](p);
    }
    node(p,"div").id="calStatus";
    const f=row(p);
    button(f,step<0?t("Закрыть","Close"):t("Выйти без сохранения","Discard and exit"),leave);
    if(step>0) button(f,t("Назад","Back"),()=>move(step-1));
    if(step<0) button(f,t("Начать калибровку","Start calibration"),async()=>{
      session=await rpc(2);
      step=0;signal=1;channels=1;level=info.low;freq=info.fmin;inverted=false;
      state=await rpc(8);
      draw();
    },"sel").disabled=state.mode!==4||!!(state.flags&36);
    else if(step<3) button(f,step===2&&!profile.rows.length?t("Пропустить","Skip"):t("Далее →","Next →"),()=>move(step+1),"sel");
    else button(f,t("Сохранить","Save"),async()=>{
      await rpc(14,{session,profile});
      session=null;
      await home();
      message=t("Профиль сохранён","Profile saved");
    },"sel");
    box.scrollTop=0;
    status();
  }
  function status(){
    const out=box.querySelector("#calStatus");
    if(!out) return;
    if(!state){out.textContent=message;return;}
    const start=box.querySelector("#calStart");
    if(start){
      start.disabled=state.mode!==1||!(state.flags&2);
      const generator=box.querySelector("#calGenerator");
      if(generator) generator.disabled=state.mode===2;
      box.querySelector("input[type=range]").disabled=state.mode!==2;
    }
    const reason=t(["","","Нет тактов","Громкость изменилась","Время вышло","Связь потеряна","Ошибка записи","Частота изменилась"],
      ["","","No clock","Volume changed","Time elapsed","Connection lost","Write failed","Sample rate changed"])[state.reason];
    out.textContent=message || (state.flags&64?t("Ошибка записи","Write failed"):
      state.flags&32?t("Запись ждёт тишины","Waiting for silence to write"):
      state.mode===2?t("Сигнал · осталось ","Signal · remaining ")+state.left+t(" с"," s"):
      state.mode===3?t("Играет музыка","Playing music"):
      state.mode===1?reason||t("Тишина","Silent"):"");
  }
  setInterval(async()=>{
    if(!box.open||busy||!state) return;
    await run(async()=>{
      const old=state;
      state=await rpc(8,session==null?null:{session});
      if(session!=null&&state.mode===4){
        await home();message=t("Сеанс завершён","Session ended");
      } else if(step<0 && (old.flags!==state.flags||old.active!==state.active||old.mode!==state.mode)) await home();
    },true);
  },400);
  window.calPanel={update(st,fn){
    bypass=!!(st.bypass?.available && Number(st.bypass.on)===1);
    const note=box.querySelector("#calBypass");
    if(note) note.hidden=!bypass;
    call=fn;ru=document.documentElement.lang==="ru";
    open.hidden=!st.calibration||st.link_status!=="online";
    open.textContent=t("Калибровка","Calibrate");
    if(open.hidden&&box.open){epoch++;stopping=closing=false;session=null;state=null;box.close();}
  }};
})();
