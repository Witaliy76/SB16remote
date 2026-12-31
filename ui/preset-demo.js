// Demo-only preset store. No module storage commands before visual approval.
window.presetDemo = (() => {
  const $ = s => document.querySelector(s);
  let en, state, row, modal, scene, slots, active, dirty, job, note, timer, key;
  let mode = localStorage.getItem("demoWriteMode") || "now";
  const t = (ru,eng) => en ? eng : ru;
  const factory = () => ({default:t("Обычный","Default"),flat:t("Чистый","Flat"),gentle:t("Мягкий","Gentle")});
  const name = id => factory()[id] || slots[id] || t("Без пресета","No preset");
  const user = id => Object.hasOwn(slots,id);
  const supported = () => scene!=="legacy";
  const immediate = () => scene!=="pauseOnly";
  const scenarios = {
    normal:["Обычная запись","Success"], slow:["Долгая запись","Long write"],
    fail:["Ошибка","Failure"], lost:["Обрыв связи","Disconnect"], pause:["В паузе","Deferred"],
    wait:["После запуска","Startup delay"], busyWait:["Занято · пауза","Busy · pause"],
    busyRun:["Занято · запись","Busy · writing"], busyDone:["Уже свободен","Busy · cleared"],
    empty:["Все пустые","Empty slots"], full:["Все заняты","Full slots"], dirty:["Есть правки","Modified"],
    none:["Без пресета","No preset"], legacy:["Без пресетов","No presets"],
    pauseOnly:["Без «Сразу»","No immediate write"], old:["Без переименования","No rename"],
    muted:["Без звука","Silent"], timeout:["Нет события","No event"]
  };
  function reset(next) {
    scene=next; job=null; note=""; clearTimeout(timer);
    slots={user1:t("Мой звук","My sound"),user2:t("Вечер","Evening"),user3:""};
    if(scene==="full") slots.user3=t("Студия","Studio");
    if(scene==="empty") for(const id in slots) slots[id]="";
    active=!supported()||scene==="none"?null:["empty","full"].includes(scene)?"default":"user1";
    dirty=scene==="dirty"; close(); paint();
  }
  function node(parent,tag,text,cls="") {
    const el=document.createElement(tag);el.className=cls;el.textContent=text;parent.append(el);return el;
  }
  function button(parent,label,fn,cls="",reason="") {
    const b=node(parent,"button",label,cls);
    b.type="button";b.onclick=fn;b.disabled=!!reason;b.title=reason;return b;
  }
  function close(){modal.close();modal.replaceChildren()}
  function open(title,kind="") {
    modal.replaceChildren();modal.className="pr "+kind;
    const h=node(modal,"header","");
    node(h,"strong",title);
    if(kind!=="writing")button(h,"×",close,"cross").ariaLabel=t("Закрыть","Close");
    modal.style.margin="";
    if(kind==="menu"){
      const pos=key.getBoundingClientRect();
      modal.style.margin=(pos.bottom+4)+"px 0 0 "+Math.min(innerWidth-322,pos.left)+"px";
    }
    if(!modal.open)modal.showModal();
    return node(modal,"section","");
  }
  function actions(body,label,fn) {
    const f=node(body,"footer","");
    button(f,t("Отмена","Cancel"),close);
    return button(f,label,fn,"primary");
  }
  function message(title,text,retry) {
    const body=open(title,"notice");node(body,"p",text);
    const f=node(body,"footer","");
    button(f,t("Закрыть","Close"),close);
    if(retry)button(f,t("Повторить","Retry"),retry,"primary");
  }
  function apply(id) {
    active=id;dirty=false;close();paint();
  }
  function choose(id) {
    if(!dirty)return apply(id);
    const body=open(t("Сохранить изменения?","Save changes?"));
    node(body,"p",name(active)+" → "+name(id));
    const f=node(body,"footer","");
    button(f,t("Отмена","Cancel"),close);
    button(f,t("Не сохранять","Discard"),()=>apply(id));
    button(f,t("Сохранить","Save"),()=>user(active)?
      start({op:"save",id:active,value:name(active),next:id,now:immediate()}):edit("save",null,id),"primary");
  }
  function menu() {
    const body=open(t("Пресеты","Presets"),"menu");
    for(const [label,items] of [[t("Заводские","Factory"),factory()],[t("Мои","Mine"),slots]]) {
      node(body,"small",label);
      for(const [id,value] of Object.entries(items)) {
        const r=node(body,"div","","item");
        button(r,(active===id?"✓  ":"")+(value||t("Пусто","Empty")),()=>choose(id),
          active===id?"selected":"",value?"":t("Пустое место","Empty slot")).dataset.slot=id;
        if(user(id)&&value)button(r,"•••",()=>{
          const p=open(value);
          button(p,t("Переименовать","Rename"),()=>edit("rename",id),"wide",scene==="old"?unsupported():"");
          button(p,t("Удалить","Delete"),()=>edit("delete",id),"wide danger");
        },"more").title=t("Действия","Actions");
      }
    }
    button(body,t("Вернуть как было","Revert changes"),()=>apply(active),"wide",dirty&&active?"":t("Нет изменений","No changes"));
  }
  const unsupported=()=>t("Нет в этой прошивке","Unavailable in this firmware");
  const saveLabel=()=>t("Сохранить","Save");
  function edit(op,id,next) {
    const save=op==="save",del=op==="delete";
    const title=save?saveLabel():del?t("Удалить","Delete"):t("Переименовать","Rename");
    const body=open(title,"editor");
    if(save)id=user(active)?active:Object.keys(slots).find(k=>!slots[k]);
    let input,valid=true,now=immediate()&&(next||mode==="now")&&(next||scene!=="pause");
    if(save) {
      node(body,"small",t("Место в модуле","Device slot"));
      const group=node(body,"div","","choices");
      Object.entries(slots).forEach(([k,v],i)=>{
        button(group,(i+1)+" · "+(v||t("Пусто","Empty")),e=>{
          id=k;group.querySelectorAll("button").forEach(b=>b.classList.toggle("selected",b===e.currentTarget));
          input.value=v;input.oninput();input.focus();
        },id===k?"selected":"").title=v;
      });
    }
    if(del)node(body,"p",t("Удалить «","Delete “")+name(id)+t("»?","”?"));
    else {
      const lab=node(body,"label",t("Имя пресета","Preset name"));
      const count=node(lab,"span","");
      input=node(lab,"input","");input.value=slots[id]||"";
      input.placeholder=t("Введи имя","Enter a name");
      input.oninput=()=>{
        let value="",bytes=0;
        for(const ch of input.value){
          if(/[\x00-\x1f\x7f]/.test(ch))continue;
          const size=new TextEncoder().encode(ch).length;
          if(bytes+size>31)break;
          bytes+=size;value+=ch;
        }
        input.value=value; count.textContent=bytes+" / 31 "+t("байт","bytes");
        valid=bytes>0;ok.disabled=!id||!valid;
      };
    }
    node(body,"small",t("Когда записать","Write timing"));
    const group=node(body,"div","","choices");
    const a=button(group,t("Сразу","Now"),()=>setMode(true),"",immediate()?"":unsupported());
    const b=button(group,t("В паузе","On pause"),()=>setMode(false),"",next&&immediate()?t("Смена пресета","Preset change"):"");
    const hint=node(body,"p","");
    function setMode(v,remember=true){
      now=!!v;
      if(remember){mode=now?"now":"pause";localStorage.setItem("demoWriteMode",mode)}
      a.classList.toggle("selected",now);b.classList.toggle("selected",!now);
      hint.textContent=now?t("Звук ненадолго выключится","Audio will briefly mute"):
        t("Музыка не прервётся. Запишется при остановке или Mute","Music continues. Writes on stop or Mute");
    }
    setMode(now,false);
    const ok=actions(body,title,()=>{
      const work={op,id,value:input?.value,next,now};
      if(save&&slots[id]){
        const confirm=open(t("Замена пресета","Overwrite preset"));
        node(confirm,"p",t("Заменить «","Replace “")+slots[id]+t("»?","”?"));
        actions(confirm,t("Заменить","Replace"),()=>start(work));
      }else start(work);
    });
    if(input){input.oninput();input.focus()}
  }
  function busy(flags,phase){
    message(t("Запись пресета","Preset storage"),!(flags&1)?t("Модуль был занят. Повтори","Device was busy. Try again"):
      phase===2?t("Прежнее сохранение ждёт паузы. Останови музыку или включи Mute, оно запишется, затем повтори","Previous save is waiting for a pause. Stop playback or mute, then try again"):
      t("Предыдущая запись ещё выполняется","Previous write is still in progress"));
  }
  function start(work){
    if(job||scene.startsWith("busy"))return busy(scene==="busyDone"?0:1,job?.deferred||scene==="busyWait"?2:1);
    clearTimeout(timer);
    const token=crypto.randomUUID();
    job={...work,token,started:performance.now(),deferred:!work.now};
    if(!work.now){
      close();note=work.next?t("Запишется в паузе, потом выбери пресет снова","Writes on pause. Select the preset again afterwards"):t("Ждёт паузы","Waiting for pause");
      job.next=null;paint();
      if(work.next)message(t("Ждёт паузы","Waiting for pause"),note);
      return;
    }
    const waiting=scene==="wait";
    const title=waiting?t("ОЖИДАНИЕ ЗАПИСИ","WAITING TO WRITE"):
      work.op==="delete"?t("УДАЛЯЮ","DELETING"):work.op==="rename"?t("ПЕРЕИМЕНОВЫВАЮ","RENAMING"):t("СОХРАНЯЮ","SAVING");
    const body=open(title,"writing");
    node(body,"p",waiting?t("Звук ненадолго выключится","Audio will briefly mute"):
      scene==="muted"||state.volume?.mute?t("Не отключай питание","Keep the power on"):
      t("Звук выключен на время записи","Audio is muted while writing"));
    node(body,"div","","pulse");
    const outcome=({fail:"FAILED",lost:"lost",timeout:"timeout"})[scene]||"SAVED";
    setTimeout(()=>finish(token,outcome),({slow:4700,wait:3300,timeout:10000})[scene]||1050);
  }
  function finish(token,result){
    if(!job||job.token!==token||!["SAVED","FAILED","lost","timeout"].includes(result))return;
    const w=job;
    if(!w.deferred&&performance.now()-w.started<600){
      setTimeout(()=>finish(token,result),600-(performance.now()-w.started));return;
    }
    job=null;note="";close();paint();
    if(result==="lost")return message(t("Связь потеряна","Connection lost"),t("Модуль сам вернёт звук","The device will restore audio automatically"));
    if(result==="timeout")return message(t("Нет подтверждения","No confirmation"),t("Результат неизвестен, проверь список","Result unknown. Check the list"));
    if(result==="FAILED")return message(t("Не сохранено","Not saved"),t("Прежний пресет цел","Previous preset is intact"),()=>start(w));
    slots[w.id]=w.op==="delete"?"":w.value;
    if(w.op==="delete"&&active===w.id){active=null;dirty=false}
    if(w.now&&w.op==="save")apply(w.next||w.id);
    note=t("Сохранено","Saved");paint();
    clearTimeout(timer);timer=setTimeout(()=>{note="";paint()},2000);
  }
  function paint(){
    const reason=!state.connected?t("Нет связи","Disconnected"):!supported()?t("Модуль не умеет сохранять","Device cannot save"):
      state.link?.can_write===false?t("Нет права записи","No write permission"):"";
    const label=name(active)+(dirty?" •":"");
    key.textContent=label+"  ▾";key.title=label;key.disabled=!supported();
    row.querySelector(".pr-save").disabled=!!reason;
    row.querySelector(".pr-save").title=reason;
    const status=row.querySelector("span");
    status.textContent=note.length>20?t("Ждёт паузы","Waiting for pause"):note;
    status.title=note;
    key.classList.toggle("noted",!!note);
    for(const b of row.querySelectorAll("[data-toggle]")){
      const item=state.param_live?.by_id?.[b.dataset.toggle];
      b.disabled=!state.connected||item?.value==null||item.pending!=null;
      b.classList.toggle("selected",!!item?.value);
    }
    $("#prScenario").disabled=!!job;
    $("#prPause").hidden=!job?.deferred;
  }
  function update(st){
    if(!st.demo){if(row){row.remove();modal.remove();$("#prTools").remove();row=null;job=null;document.body.classList.remove("preset-demo")}return}
    state=st;
    const english=document.documentElement.lang.startsWith("en")||$("#language")?.value==="en";
    if(!row||english!==en&&!job){
      en=english;
      document.body.classList.add("preset-demo");
      if(!row){
        row=document.createElement("div");row.className="pr-row";
        $(".topbar .presets").after(row);
        modal=node(document.body,"dialog","","pr");modal.oncancel=e=>{if(job&&!job.deferred)e.preventDefault()};
      }
      row.replaceChildren();
      key=button(row,"",menu,"pr-name");
      button(row,saveLabel(),()=>edit("save"),"pr-save");
      for(const [id,title] of [["out.loud_on","Loud"],["out.night_on",t("Ночь","Night")]]){
        const b=button(row,title,()=>window.pywebview.api.set_param(id,state.param_live.by_id[id].value?0:1));
        b.dataset.toggle=id;
      }
      node(row,"span","");
      $("#prTools")?.remove();
      const tools=node($("#demoPanel"),"div","");tools.id="prTools";
      const select=node(tools,"select","");select.id="prScenario";
      select.title=t("Демо пресетов","Preset demo");
      for(const [id,pair] of Object.entries(scenarios))node(select,"option",pair[+en]).value=id;
      select.onchange=()=>reset(select.value);
      button(tools,t("Пауза","Pause"),()=>finish(job?.token,"SAVED")).id="prPause";
      select.value=scene||"normal";
      if(!scene)reset(select.value);
      else if(slots.user1==="Мой звук"||slots.user1==="My sound")reset(scene);
    }
    paint();
  }
  return {update,finish,get request(){return job?.token}};
})();