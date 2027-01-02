window.presetDemo = (() => {
  const $ = s => document.querySelector(s);
  let en, state, row, modal, scene, slots, slotState={}, active, dirty, job, note='', timer, key;
  let replaced="", fileBusy=false;
  let mode = "now";
  const t = (ru,eng) => en ? eng : ru;
  const factory = () => ({default:t("Обычный","Default"),flat:t("Чистый","Flat"),gentle:t("Мягкий","Gentle")});
  const name = id => factory()[id] || slots[id] || t("Без пресета","No preset");
  const user = id => Object.hasOwn(slots,id);
  const damaged = id => slotState[id]==="error";
  const vacant = id => damaged(id)?t("Ошибка чтения","Read error"):slotState[id]==="unknown"?t("Нет данных","No data"):t("Пусто","Empty");
  const supported = () => state.demo?scene!=="legacy":dp.available&&cap(15);
  const immediate = () => state.demo?scene!=="pauseOnly":cap(24)&&cap(27);
  // A read is scheduled on connection, a completed operation or a quiet edit interval.
  const api=()=>window.pywebview.api;
  const factoryIds=Object.fromEntries(["default","flat","gentle"].map(id=>[id,
    Array.from(new TextEncoder().encode("dfepreset"+id),b=>b.toString(16).padStart(2,"0")).join("").padEnd(32,"0")]));
  let dp={},ids={},readNeeded=true,edited=0,stamp,refresh,signature,awaiting,applying=false,lost=false;
  document.addEventListener("change",e=>{
    if(!state?.demo && e.target.closest?.("#strips") && e.target.matches("input,select"))edited=Date.now();
  });
  const cap=bit=>!!(dp.features & (1<<bit));
  function editWatch(st){
    const params=Object.entries(st.param_live?.by_id||{}).filter(([id])=>!id.startsWith("out.night_"));
    const blocks=Object.values(st.block_live?.by_name||{});
    if(params.some(([,p])=>p.pending!=null)||blocks.some(b=>b.pending!=null))edited=Date.now();
    const sig=JSON.stringify([params.map(([,p])=>p.value),blocks.map(b=>b.enabled),st.coordinator]);
    if(signature&&sig!==signature)edited=Date.now();
    signature=sig;
  }
  function denied(code){
    return ({
      NOT_FOUND:t("Место пустое","Slot is empty"),BAD_ARG:t("Модуль не принял имя или место","Invalid name or slot"),
      UNAUTHORIZED:t("Нет права записи","No write permission"),CONFLICT:t("Звук изменился, повтори","Sound changed. Try again"),
      TOO_LARGE:t("Пресет не помещается","Preset too large"),FAILED:t("Не выполнено","Operation failed"),
      BUSY:t("Останови музыку или включи Mute и повтори","Stop playback or mute and try again")
    })[code]||t("Нет подтверждения. Проверь список","No confirmation. Check the list");
  }
  function reject(code){
    job=null;applying=false;readNeeded=true;note="";
    message(t("Пресеты","Presets"),denied(code));paint();
  }
  function loadList(data){
    if(lost)close();
    const m=data.meta||{};
    const entries=new Map(data.items.map(e=>[e.id,e.name]));
    ids={...factoryIds};slots={};slotState={};
    for(const [i,s] of (m.slots||[]).entries()){
      const id="user"+(i+1);
      ids[id]=s.id;slots[id]=s.populated?entries.get(s.id)||"User "+(i+1):"";slotState[id]=s.state;
    }
    active=Object.keys(ids).find(id=>ids[id]===m.active)||null;
    dirty=m.dirty===1;
    if(awaiting==="busy"){
      awaiting=null;busy(m.pending_flags,m.last?.phase);
    }else if(awaiting){
      const token=awaiting;awaiting=null;
      const match=m.last?.request_id===token;
      const marker=Object.values(m.committed||{}).some(e=>e.request_id===token);
      if(match&&m.last.phase===3)note=t("Сохранено","Saved");
      else if(match&&m.last.phase===4)message(t("Не сохранено","Not saved"),t("Прежний пресет цел","Previous preset is intact"));
      else if(match)note=m.last.phase===2?t("Ждёт паузы","Waiting for pause"):t("Идёт запись","Writing");
      else if(marker)note=t("Запись найдена в списке","Write found in list");
      else message(t("Пресеты","Presets"),t("Результат неизвестен, проверь список","Result unknown. Check the list"));
    }
  }
  async function sendApply(id){
    if(applying||!dp.can_apply||!ids[id])return;
    applying=true;close();
    try{
      const answer=await api().apply_device_preset(ids[id]);
      if(!answer?.ok)reject();
    }catch{reject()}
  }
  function disconnect(){
    if(transfers)return;
    unreadable.clear();replaced="";
    readNeeded=true;stamp=null;applying=false;dp={};ids={};active=null;slots={};slotState={};dirty=false;
    if(job){awaiting=job.token;job=null;note="";
      message(t("Связь потеряна","Connection lost"),t("Модуль сам вернёт звук","The device will restore audio automatically"));lost=true}
    else if(modal?.open&&!awaiting&&!modal.classList.contains("upload-error"))close();
  }
  async function receive(data){
    if(!state||state.demo||!row)return;
    if(transfers){
      if(data.status==="upload")showProgress(data.upload);
      return;
    }
    if(!data.available){
      if(!state.connected)disconnect();
      else {dp=data;readNeeded=true;}
      paint();return;
    }
    dp=data;
    if(data.refresh!==refresh){refresh=data.refresh;readNeeded=true}
    if(data.read_at&&stamp!==data.read_at){
      stamp=data.read_at;loadList(data);
    }
    if(applying&&data.status==="idle"&&data.apply_synced){
      replaced="";applying=false;readNeeded=true;
    }
    if(job&&!job.accepted&&performance.now()-job.started>10000){
      awaiting=job.token;job=null;readNeeded=true;close();
    }
    if(data.status==="error"&&(job||applying)){
      if(job&&data.error==="timeout")awaiting=job.token;
      reject(data.error);
    }
    if(job){
      const ack=data.store_ack,ev=data.storage;
      if(ack?.request_id===job.token){
        if(ack.result){
          if(ack.result===2&&!ack.legacy){
            job=null;awaiting="busy";readNeeded=true;close();
          }else reject(["OK","BAD_ARG","BUSY","UNSUPPORTED","FAILED","UNAUTHORIZED","CONFLICT","NOT_FOUND",,, "TOO_LARGE"][ack.result]);
        }else if(ack.legacy){
          job=null;readNeeded=true;close();
        }else{
          const phase=ev?.request_id===job.token?ev.phase:0;
          if(!job.accepted){
            job.accepted=true;job.started=performance.now();
            showAccepted(job,phase===2);
          }else if(phase===2&&!job.waiting&&job.now)showAccepted(job,true);
          if(phase===3||phase===4)finish(job.token,phase===3?"SAVED":"FAILED");
          else if(job.now&&performance.now()-job.started>10000){
            awaiting=job.token;job=null;readNeeded=true;close();
          }
        }
      }
    }
    paint();
    if((!job||awaiting==="busy")&&!applying&&["idle","error"].includes(data.status)&&
      (readNeeded||(edited&&Date.now()-edited>=1000&&!document.querySelector("input[type=range]:active")))){
      readNeeded=false;edited=0;
      try{if(!(await api().refresh_device_presets())?.ok)readNeeded=true}catch{readNeeded=true}
    }
  }
  async function submit(w){
    close();
    const token=w.token;
    try{
      const reply=await api().store_preset(w.op,ids[w.id],token,w.value||"",!!w.now);
      if(job?.token===token&&!reply?.ok)reject();
    }catch{if(job?.token===token)reject()}
  }
  const scenarios = {
    fileLoad:["Загрузка файла","File import"], fileReplace:["Замена","Replace slot"],
    fileUnknown:["Незнакомые параметры","Unknown parameters"], fileMusic:["Музыка играет","Playback active"],
    fileFail:["Сбой на втором","Second slot fails"], fileLost:["Обрыв записи","Upload disconnect"],
    fileLoud:["Громкий пресет","Loud preset"],
    longName:["Длинное имя","Long name"],normal:["Обычная запись","Success"], slow:["Долгая запись","Long write"],
    fail:["Ошибка","Failure"], lost:["Обрыв связи","Disconnect"], pause:["В паузе","Deferred"],
    wait:["После запуска","Startup delay"], busyWait:["Занято · пауза","Busy · pause"],
    busyRun:["Занято · запись","Busy · writing"], busyDone:["Уже свободен","Busy · cleared"],
    empty:["Все пустые","Empty slots"], full:["Все заняты","Full slots"], dirty:["Есть правки","Modified"],
    none:["Без пресета","No preset"], legacy:["Без пресетов","No presets"],
    pauseOnly:["Без «Сразу»","No immediate write"], old:["Без переименования","No rename"],
    muted:["Без звука","Silent"], timeout:["Нет события","No event"]
  };
  function reset(next) {
    replaced="";fileBusy=false;scene=next; job=null; note=""; clearTimeout(timer);
    slots={user1:t("Мой звук","My sound"),user2:t("Вечер","Evening"),user3:""};
    if(scene.startsWith("file"))slots={user1:"Мой звук",user2:"Вечер",user3:scene==="fileLoud"?"Drunken scream":""};
    if(scene==="longName")for(const id in slots)slots[id]="Клиппер выключен";
    if(scene==="full") slots.user3=t("Студия","Studio");
    if(scene==="empty") for(const id in slots) slots[id]="";
    active=!supported()||scene==="none"?null:["empty","full"].includes(scene)?"default":"user1";
    dirty=scene==="dirty"||scene==="longName"; close(); paint();
  }
  function node(parent,tag,text,cls="") {
    const el=document.createElement(tag);el.className=cls;el.textContent=text;parent.append(el);return el;
  }
  function button(parent,label,fn,cls="",reason="") {
    const b=node(parent,"button",label,cls);
    b.type="button";b.onclick=fn;b.disabled=!!reason;b.title=reason;return b;
  }
  function close(){lost=false;modal.close();modal.replaceChildren()}
  function open(title,kind="") {
    lost=false;
    modal.replaceChildren();modal.className="pr "+kind;
    const h=node(modal,"header","");
    node(h,"strong",title);
    if(!fileBusy&&kind!=="writing")button(h,"×",close,"cross").ariaLabel=t("Закрыть","Close");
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
  function apply(id,alreadyPlaying=false) {
    const select=()=>{if(!state.demo)return sendApply(id);replaced="";active=id;dirty=false;close();paint()};
    if(alreadyPlaying||name(id).trim().toLowerCase()!=="drunken scream")return select();
    const p=open(name(id),"pf");
    node(p,"p",t("Намного громче остальных. Убавь громкость. Слабый динамик можно сжечь","Much louder than the others. Turn the volume down. It can burn out a weak speaker"),"pf-alert");
    fileActions(p,t("Включить","Apply"),select);
  }
  function choose(id) {
    if(!dirty)return apply(id);
    const body=open(t("Сохранить изменения?","Save changes?"));
    node(body,"p",name(active)+" → "+name(id));
    if(immediate())node(body,"p",t("Звук ненадолго выключится","Audio will briefly mute"));
    const f=node(body,"footer","");
    button(f,t("Отмена","Cancel"),close);
    button(f,t("Не сохранять","Discard"),()=>apply(id));
    button(f,t("Сохранить","Save"),()=>user(active)&&slots[active]?
      start({op:"save",id:active,value:name(active),next:id,now:immediate()}):edit("save",null,id),"primary",!state.demo&&!cap(24)?unsupported():"");
  }
  // Scripted scenes stay isolated from the device and the serial simulator.
  const fileSet = ["Радио","Малая колонка","Drunken scream"];
  const fileLoad = () => t("Загрузить с компьютера…","Load from computer…");
  const fileSave = () => t("Сохранить на компьютер…","Save to computer…");
  const loadSetLabel = () => t("Загрузить 3 пресета SB16…","Load 3 SB16 presets…");
  function fileActions(body,label,fn) {
    actions(body,label,fn);
    body.querySelector("footer button").focus({preventScroll:true});
  }
  let prepared=[], transfers=null, lastProgress="", unreadable=new Set();
  function fileError(code){
    return ({
      changed:t("Список или модуль изменился. Выбери пресет ещё раз.","Device or slots changed. Select the preset again."),
      permission:t("Нет права записи","No write permission"),
      read:t("Модуль не отдал содержимое пресета","Preset content unavailable"),
      busy:t("Модуль занят. Останови музыку или включи Mute и повтори.","Device busy. Stop playback or mute and retry."),
      disconnected:t("Связь потеряна","Disconnected"),
      mismatch:t("Проверка записи не пройдена","Verification failed"),
      no_response:t("Модуль не ответил. Повтори запись.","Device did not respond. Retry."),
      rejected:t("Модуль отклонил запись","Device rejected the write"),
      file:t("Проверь файл и доступ к нему","Check file contents and permissions"),
      size:t("Проверь размер и содержимое пресета","Check preset size and contents"),
      cpu:t("Клиппер и пред-лимитер вместе перегрузят процессор","Clipper and pre-limiter together overload the processor")
    })[code]||t("Проверь пресет: ","Check preset: ")+(code||"JSON");
  }
  function exportFile(id,confirmed=false){
    if(dirty&&id===active&&!confirmed){
      const p=open(fileSave(),"pf");
      node(p,"p",t("В файл попадёт сохранённый пресет без текущих правок.","The file will contain the saved preset without your current edits."));
      return fileActions(p,saveLabel(),()=>exportFile(id,true));
    }
    close();
    if(state.demo)return message(t("Демо","Demo"),t("Для работы с файлами запусти демо с --v1 --demo-admin.","For file operations run the demo with --v1 --demo-admin."));
    const pid=ids[id];
    api().save_preset_file(pid).then(result=>{
      if(result.cancelled)return;
      if(result.error==="read")unreadable.add(pid);
      message(fileSave(),result.saved?t("Файл сохранён","File saved"):fileError(result.error));
    }).catch(()=>message(fileSave(),fileError("file")));
  }
  function exportButton(p,id){
    const reason=!id||damaged(id)||unreadable.has(ids[id])?fileError("read"):"";
    button(p,fileSave(),()=>exportFile(id),"wide pf-export",reason);
  }
  async function pickFiles(set){
    close();
    if(state.demo){
      prepared=[];
      return set?confirmFiles(fileSet.map((v,i)=>["user"+(i+1),v])):chooseSlot("Витрина");
    }
    const title=set?loadSetLabel():fileLoad();
    try{
      const answer=await (set?api().list_bundled_presets():api().pick_preset_file());
      if(answer.cancelled)return;
      if(!answer.ok)return message(title,fileError(answer.error));
      prepared=answer.items;
      const unknown=prepared.flatMap(e=>e.unknown);
      const skipped=prepared.flatMap(e=>e.warnings);
      const next=()=>set?confirmFiles(prepared.map((e,i)=>["user"+(i+1),e.name])):chooseSlot(prepared[0].name);
      if(!unknown.length&&!skipped.length)return next();
      const p=open(title,"pf");
      if(skipped.length)node(p,"p",t("Не входят в пресет: ","Excluded: ")+skipped.join(", "));
      if(unknown.length)node(p,"p",t("Модуль не знает: ","Device does not recognize: ")+unknown.join(", ")+t(". Загрузить без них?",". Load without them?"),"pf-alert");
      fileActions(p,t("Продолжить","Continue"),next);
    }catch{message(title,fileError("file"))}
  }
  function showProgress(u){
    if(!u||!transfers||u.phase==="error"||u.phase==="done")return;
    const key=u.step+u.phase;
    if(lastProgress===key)return;
    lastProgress=key;
    const p=open(loadTitle(),"pf");
    const text=({checking:t("Проверяю ячейку","Checking slot"),verify:t("Проверяю запись","Verifying"),
      no_reply:t("Ответа нет. Проверяю ячейку","No reply. Checking the slot")})[u.phase]
      ||t("Записываю ","Writing ")+u.step+t(" из "," of ")+u.total+": "+u.name;
    node(p,"p",text);
    node(p,"div","","pulse");
  }
  const loadTitle=()=>transfers?.length===3?loadSetLabel():fileLoad();
  async function upload(items){
    if(state.demo)return writeDemo(items);
    if(fileBusy||job||applying)return;
    const request=items.map(([id],i)=>({slot_id:ids[id],token:prepared[i].token,previous:slots[id]||""}));
    const original=name(active), current=active;
    transfers=items;fileBusy=true;lastProgress="";paint();
    showProgress({step:1,phase:"checking"});
    let result;
    try{result=await api().upload_presets(request,true)}
    catch{result={error:"disconnected",unknown:true}}
    const done=result.done?.length||0;
    for(const [id,value] of items.slice(0,done)){
      if(current===id&&!replaced)replaced=original;
      slots[id]=value;
      unreadable.delete(ids[id]);
    }
    fileBusy=false;transfers=null;readNeeded=true;paint();
    if(!result.ok)return fileFailure(items,done,result.unknown,fileError(result.error));
    message(t("Пресеты","Presets"),t("Сохранено. Звук не изменён","Saved. Sound is unchanged"));
  }
  function chooseSlot(value){
    const p=open(fileLoad(),"pf");
    node(p,"strong",value,"pf-name");
    node(p,"p",t("Выбери место в модуле","Choose a device slot"));
    for(const [id,previous] of Object.entries(slots)){
      const b=button(p,id.slice(-1)+"　"+(previous||vacant(id)),()=>confirmFiles([[id,value]]),"wide pf-slot",
          slotState[id]==="unknown"?fileError("read"):"");
      if(active===id&&!replaced)node(b,"span",t("Выбран","Selected"));
    }
  }
  function confirmFiles(items,accepted=false){
    const set=items.length>1, id=items[0][0];
    if(!set&&!accepted&&scene==="fileUnknown"){
      const p=open(t("Незнакомые параметры","Unknown parameters"),"pf");
      node(p,"p",t("Модуль не знает: ","Device does not recognize: ")+"tone.extra, bass.extra","pf-alert");
      fileActions(p,t("Загрузить без них","Load without them"),()=>confirmFiles(items,true));
      return;
    }
    const p=open(set?loadSetLabel():slots[id]?t("Заменить «","Replace “")+name(id)+t("»?","”?"):t("Загрузить пресет?","Load preset?"),"pf");
    const table=node(p,"div","","pf-grid");
    for(const text of ["№",t("Сейчас","Current"),"",t("После записи","After writing")])node(table,"small",text);
    for(const [key,value] of items){
      node(table,"span",key.slice(-1));
      node(table,"span",(key===active&&!replaced?"✓ ":"")+(slots[key]||vacant(key)));
      node(table,"span","→");
      node(table,"strong",value);
    }
    if(set)node(p,"p",t("Прежние пресеты в этих ячейках пропадут. Нужные сначала сохрани в файл.","Existing presets in these slots will be lost. Save any you need to a file first."));
    if(set&&!replaced&&items.some(([k])=>k===active))node(p,"p",t("Пресет с ✓ сейчас выбран. Звук не изменится, пока не включишь новый пресет.","The preset marked ✓ is selected. Sound stays the same until you apply a new preset."));
    else if(!replaced&&items.some(([k])=>k===active))node(p,"p","✓ "+t("Этот пресет сейчас выбран. Звук не изменится, пока не включишь его снова.","This preset is selected. Sound will not change until you apply it again."));
    else node(p,"p",t("Загрузка не меняет звучание.","Loading does not change the sound."));
    node(p,"p",t("Останови музыку и подожди 3 секунды или включи Mute","Stop playback and wait 3 seconds, or mute"),"pf-alert");
    fileActions(p,set?t("Загрузить 3 пресета","Load 3 presets"):slots[id]?t("Заменить","Replace"):t("Загрузить","Load"),()=>upload(items));
  }
  function writeDemo(items,i=0,verify=false){
    const [id,value]=items[i];
    if(!verify&&scene==="fileMusic"){
      const p=open(t("Музыка играет","Playback active"),"pf");
      node(p,"p",t("Останови музыку и подожди 3 секунды или включи Mute","Stop playback and wait 3 seconds, or mute"),"pf-alert");
      fileActions(p,t("Повторить","Retry"),()=>{scene="normal";writeDemo(items,i)});
      return;
    }
    fileBusy=true;paint();
    const p=open(t("Демо · запись","Demo · writing"),"pf");
    node(p,"p",verify?t("Проверяю запись","Verifying"):t("Записываю ","Writing ")+(i+1)+t(" из "," of ")+items.length+": "+value);
    node(p,"div","","pulse");
    setTimeout(()=>{
      if(!p.isConnected||!modal.open||!state.demo)return;
      if(scene==="fileLost"&&i===Math.min(1,items.length-1)||i===1&&scene==="fileFail")
        return fileFailure(items,i,scene==="fileLost");
      if(!verify)return writeDemo(items,i,true);
      if(active===id&&!replaced)replaced=name(id);
      slots[id]=value;paint();
      if(i+1<items.length)return writeDemo(items,i+1);
      fileBusy=false;paint();
      message(t("Демо","Demo"),t("Сохранено. Звук не изменён","Saved. Sound is unchanged"));
    },850);
  }
  function fileFailure(items,i,unknown,reason=""){
    fileBusy=false;paint();
    const p=open(unknown&&!reason?t("Связь потеряна","Disconnected"):t("Запись остановлена","Writing stopped"),"pf");
    modal.classList.add("upload-error");
    if(reason)node(p,"p",reason,"pf-alert");
    for(const [[id,value],j] of items.map((item,j)=>[item,j])){
      const status=j<i?t("записан","saved"):j===i&&unknown?t("неизвестно","unknown"):t("не тронут","unchanged");
      node(p,"p",id.slice(-1)+" · "+value+" — "+status);
    }
    button(node(p,"footer",""),t("Закрыть","Close"),close);
  }
  function fileMenu(p){
    const reason=!state.demo&&(!dp.can_apply||Object.keys(slots).length!==3)?fileError("permission"):"";
    button(p,fileLoad(),()=>pickFiles(false),"wide pf-load",reason);
    exportButton(p,replaced?null:active);
    button(p,loadSetLabel(),()=>pickFiles(true),"wide pf-set",reason||Object.values(slotState).includes("unknown")&&fileError("read")||"");
  }
  function menu() {
    const body=open(t("Пресеты","Presets"),"menu");
    const builtins=state.demo?factory():Object.fromEntries((dp.items||[]).filter(e=>!user(Object.keys(ids).find(k=>ids[k]===e.id))).map(e=>{
      const id=Object.keys(factoryIds).find(k=>factoryIds[k]===e.id)||e.id;
      ids[id]=e.id;return [id,factory()[id]||e.name];
    }));
    for(const [label,items] of [[t("Заводские","Factory"),builtins],[t("Мои","Mine"),slots]]) {
      node(body,"small",label);
      for(const [id,value] of Object.entries(items)) {
        const r=node(body,"div","","item");
        button(r,(active===id&&!replaced?"✓  ":"")+(value||vacant(id)),()=>choose(id),
          (active===id?"selected":"")+(damaged(id)?" damaged":""),value?"":damaged(id)?t("Пресет не читается. Сюда можно записать новый","Preset is unreadable. You can save a new one here"):
          slotState[id]==="unknown"?t("Модуль не сообщил, занято ли место","The device did not report whether this slot is in use"):t("Пустое место","Empty slot")).dataset.slot=id;
        if(value)r.firstChild.title=value;
        if(!state.demo&&!dp.can_apply){
          r.firstChild.disabled=true;
          r.firstChild.title=t("Нет права записи","No write permission");
        }
        if(!user(id))button(r,"•••",()=>{
          const p=open(value);
          exportButton(p,id);
        },"pf-more");
        if(user(id)&&value)button(r,"•••",()=>{
          const p=open(value);
          button(p,t("Переименовать","Rename"),()=>edit("rename",id),"wide",(scene==="old"||!state.demo&&(!cap(26)||!dp.can_apply))?unsupported():"");
          button(p,t("Удалить","Delete"),()=>edit("delete",id),"wide danger",!state.demo&&!dp.can_apply?fileError("permission"):"");
          exportButton(p,id);
        },"more");
      }
    }
    fileMenu(body);
    button(body,t("Вернуть как было","Revert changes"),()=>apply(active),"wide",dirty&&active&&!damaged(active)&&(state.demo||dp.can_apply)?"":t("Нет изменений","No changes"));
  }
  const unsupported=()=>t("Нет в этой прошивке","Unavailable in this firmware");
  const saveLabel=()=>t("Сохранить","Save");
  function edit(op,id,next) {
    const save=op==="save",del=op==="delete";
    const title=save?saveLabel():del?t("Удалить","Delete"):t("Переименовать","Rename");
    const body=open(title,"editor");
    if(save)id=user(active)?active:Object.keys(slots).find(k=>!slots[k]&&(!slotState[k]||slotState[k]==="empty"))||Object.keys(slots).find(k=>!slots[k]);
    const canNow=immediate()&&(!del||state.demo||cap(26));
    let input,valid=true,now=canNow&&(next||mode==="now")&&(next||scene!=="pause");
    if(save) {
      node(body,"small",t("Место в модуле","Device slot"));
      const group=node(body,"div","","choices");
      Object.entries(slots).forEach(([k,v],i)=>{
        button(group,(i+1)+" · "+(v||vacant(k)),e=>{
          id=k;group.querySelectorAll("button").forEach(b=>b.classList.toggle("selected",b===e.currentTarget));
          input.value=v;input.oninput();input.focus();
        },id===k?"selected":"").title=v||vacant(k);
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
    const a=button(group,t("Сразу","Now"),()=>setMode(true),"",canNow?"":unsupported());
    const b=button(group,t("В паузе","On pause"),()=>setMode(false),"",next&&immediate()?t("Смена пресета","Preset change"):"");
    const hint=node(body,"p","");
    function setMode(v,remember=true){
      now=!!v;
      if(remember){mode=now?"now":"pause";api().set_ui_settings({preset_write_mode:mode}).catch(()=>{})}
      a.classList.toggle("selected",now);b.classList.toggle("selected",!now);
      hint.textContent=now?t("Звук ненадолго выключится","Audio will briefly mute"):
        t("Музыка не прервётся. Запишется при остановке или Mute","Music continues. Writes on stop or Mute");
    }
    if(!canNow)node(group.parentNode,"small",t("Сразу — нет в этой прошивке","Now — unavailable in this firmware"));
    setMode(now,false);
    const ok=actions(body,title,()=>{
      const work={op,id,value:input?.value,next,now};
      if(save&&slots[id]){
        const confirm=open(t("Замена пресета","Overwrite preset"));
        node(confirm,"p",t("Заменить «","Replace “")+slots[id]+t("»?","”?"));
        actions(confirm,t("Заменить","Replace"),()=>start(work));
      }else start(work);
    });
    if(del)ok.classList.add("danger");
    if(input){input.oninput();input.focus()}
  }
  function busy(flags,phase){
    message(t("Запись пресета","Preset storage"),!(flags&1)?t("Модуль был занят. Повтори","Device was busy. Try again"):
      phase===2?t("Прежнее сохранение ждёт паузы. Останови музыку или включи Mute, оно запишется, затем повтори","Previous save is waiting for a pause. Stop playback or mute, then try again"):
      t("Предыдущая запись ещё выполняется","Previous write is still in progress"));
  }
  function start(work){
    if(!state.demo&&(job||dp.meta?.pending_flags&1)){awaiting="busy";readNeeded=true;close();return}
    if(job||scene.startsWith("busy"))return busy(scene==="busyDone"?0:1,job?.deferred||scene==="busyWait"?2:1);
    clearTimeout(timer);
    const token=crypto.randomUUID().replaceAll("-","");
    job={...work,accepted:false,waiting:false,token,started:performance.now(),deferred:!work.now};
    if(!state.demo){paint();return submit(job)}
    showAccepted(job,scene==="wait");
  }
  function showAccepted(work,waiting){
    work.waiting=waiting;
    const token=work.token;
    if(!work.now){
      close();note=work.next?t("Запишется в паузе, потом выбери пресет снова","Writes on pause. Select the preset again afterwards"):t("Ждёт паузы","Waiting for pause");
      const hadNext=!!work.next;job.next=null;paint();
      if(hadNext)message(t("Ждёт паузы","Waiting for pause"),note);
      return;
    }

    const title=waiting?t("ОЖИДАНИЕ ЗАПИСИ","WAITING TO WRITE"):
      work.op==="delete"?t("УДАЛЯЮ","DELETING"):work.op==="rename"?t("ПЕРЕИМЕНОВЫВАЮ","RENAMING"):t("СОХРАНЯЮ","SAVING");
    const body=open(title,"writing");
    node(body,"p",waiting?t("Звук ненадолго выключится","Audio will briefly mute"):
      scene==="muted"||state.volume_ui?.mute||state.volume?.mute||state.format?.rate_hz===0?t("Не отключай питание","Keep the power on"):
      t("Звук выключен на время записи","Audio is muted while writing"));
    node(body,"div","","pulse");
    if(!state.demo)return;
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
    if(!state.demo)readNeeded=true;
    if(result==="lost")return message(t("Связь потеряна","Connection lost"),t("Модуль сам вернёт звук","The device will restore audio automatically"));
    if(result==="timeout")return message(t("Нет подтверждения","No confirmation"),t("Результат неизвестен, проверь список","Result unknown. Check the list"));
    if(result==="FAILED")return message(t("Не сохранено","Not saved"),t("Прежний пресет цел","Previous preset is intact"),()=>start(w));
    if(w.op==="save"&&w.id===active)replaced="";
    if(!state.demo){
      readNeeded=true;
      if(w.now&&w.op==="save"&&(w.next||w.id!==active))apply(w.next||w.id,!w.next);
    }else{
    slots[w.id]=w.op==="delete"?"":w.value;
    if(w.op==="delete"&&active===w.id){active=null;dirty=false}
    if(w.now&&w.op==="save")apply(w.next||w.id,!w.next);
    }
    note=t("Сохранено","Saved");paint();
    clearTimeout(timer);timer=setTimeout(()=>{note="";paint()},2000);
  }
  function paint(){
    const reason=!state.connected?t("Нет связи","Disconnected"):(!supported()||!state.demo&&(!cap(24)||!dp.meta?.slots))?t("Модуль не умеет сохранять","Device cannot save"):
      state.link?.can_write===false||!state.demo&&!dp.can_apply?t("Нет права записи","No write permission"):"";
    const label=replaced?replaced+t(" · заменён"," · replaced"):name(active);key.classList.toggle("modified",dirty);
    key.classList.toggle("replaced",!!replaced);
    if(key.textContent!==label){
      key.textContent=label;
      if(replaced){
        key.replaceChildren();
        node(key,"b",replaced);
        node(key,"em",label.slice(replaced.length));
      }
    }
    key.title=label;key.disabled=!supported()||applying||fileBusy||!!job&&!job.deferred;
    row.querySelector(".pr-save").disabled=!!reason||applying||fileBusy||!!job&&!job.deferred;
    row.querySelector(".pr-save").title=reason||t("Выбери место и имя для сохранения текущих настроек на модуле.","Choose a slot and name to save the current settings on the device.");
    const status=row.querySelector("span");
    status.textContent=note.length>20?t("Ждёт паузы","Waiting for pause"):note;
    status.title=note;
    status.setAttribute("role","status");
    key.classList.toggle("noted",!!note);
    for(const b of row.querySelectorAll("[data-toggle]")){
      b.title=b.dataset.toggle==="out.loud_on"
        ? t("Тонкомпенсация поддерживает бас и верх при тихом прослушивании.","Loudness compensation restores bass and treble at low volume.")
        : t("Ночной режим делает тихие фрагменты слышнее при убавленной громкости.","Night mode lifts quiet passages at lower listening volumes.");
      const item=state.param_live?.by_id?.[b.dataset.toggle];
      b.disabled=!state.connected||state.link?.can_write===false||item?.value==null||item.pending!=null;
      b.classList.toggle("selected",!!item?.value);
    }
    if(!state.demo)return;
    $("#prScenario").disabled=!!job;
    $("#prPause").hidden=!job?.deferred;
  }
  function compact(st,en){
    for(const id of ["language","portSelect"]){
      const sel=$("#"+id);
      if(!sel)continue;
      if(!sel.parentNode.classList.contains("pr-select")){
        const wrap=document.createElement("span");
        wrap.className="pr-select "+id;
        sel.before(wrap);wrap.append(sel);
      }
      const opt=sel.selectedOptions[0]?.textContent||"";
      sel.title=opt;
      sel.parentNode.dataset.text=id==="language"?(en?"EN":"RU"):
        opt.match(/COM\d+/i)?.[0]||(en?"Auto":"Авто");
    }
    const model=$("#modelNote span")?.textContent||"";
    $("#studioAbout").title=en?"About":"О программе";
    const conn=$("#connStatus");
    conn.dataset.text=st.connected?(en?"Online":"Связь"):(en?"Offline":"Нет связи");
    conn.title=[$("#connLabel").textContent,st.firmware||st.model?.fw_version,model].filter(Boolean).join(" · ");
    const field=$("#aboutFirmware");
    if(field){
      if(!$("#prModel"))node(field.parentElement,"div","","").id="prModel";
      $("#prModel").textContent=model;
    }
  }
  function update(st){
    if(st.demo&&st.preset_simulator)st={...st,demo:false};
    compact(st,document.documentElement.lang.startsWith("en")||$("#language")?.value==="en");
    if(state&&!!state.demo!==!!st.demo){
      row?.replaceChildren();modal?.remove();$("#prTools")?.remove();
      scene=row=modal=active=job=null;slots={};slotState={};dp={};readNeeded=true;
    }
    if(!st.demo){
      scene="device";slots??={};
      editWatch(st);
      if(!st.connected&&state?.connected)disconnect();
    }
    state=st;
    const english=document.documentElement.lang.startsWith("en")||$("#language")?.value==="en";
    if(!row||english!==en&&!job&&!fileBusy){
      en=english;
      document.body.classList.add("preset-demo");
      if(!row){
        row=$(".pr-row");
        modal=node(document.body,"dialog","","pr");modal.oncancel=e=>{if(fileBusy||job&&!job.deferred)e.preventDefault()};
      }
      row.replaceChildren();
      key=button(row,"",menu,"pr-name");
      button(row,saveLabel(),()=>edit("save"),"pr-save");
      for(const [id,title] of [["out.loud_on","Loud"],["out.night_on",t("Ночь","Night")]]){
        const b=button(row,title,()=>window.pywebview.api.set_param(id,state.param_live.by_id[id].value?0:1));
        b.dataset.toggle=id;
      }
      node(row,"span","");
      if(!st.demo){paint();return}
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
  function settings(value){
    if(["now","pause"].includes(value?.preset_write_mode))mode=value.preset_write_mode;
  }
  return {update,receive,settings,finish:(token,result)=>{if(state?.demo)finish(token,result)},get request(){return job?.token}};
})();