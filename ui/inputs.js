(() => {
  const badge = document.getElementById("fmtBadge");
  const box = document.createElement("dialog");
  box.id = "inputBox";
  box.setAttribute("aria-labelledby","inputTitle");
  document.body.append(box);
  let view, send, choice, last, waiting, error, online, ru;
  const t = (a,b) => ru ? a : b;
  const title = () => t("Входы","Inputs");
  const name = id => ["—",t("Радио","Radio"),t("АЦП","ADC"),"USB",t("Цифровой 2","Digital 2")][id]
    || view?.items?.find(i=>i.id===id)?.name || "#"+id;
  const reason = n => t(["","Недоступен на этой схеме","Не поддержан этой прошивкой","Вход не открылся","Нет данных","Такты заняты другим источником","Питание пропало при запуске","Ошибка записи во флеш","Запись о выборе повреждена","Радио недоступно. ЦАПу нужен SCK, а для радио он не назначен."],
    ["","Unavailable with this wiring","Not supported by this firmware","Input could not open","No data","Clock line driven by another source","Power lost during startup","Flash write failed","Invalid saved selection","Radio unavailable. The DAC requires SCK but no radio SCK is assigned."])[n] || "";
  const source = s => s.phase===4 ? t("Отключи питание и проверь подключение","Power off and check wiring") :
    reason(s.reason) || (s.phase===5 ? t("Нет входа","No input") :
    t(["Открывается…","Нет тактов","", "Неизвестный формат","АЦП не отвечает","Вход не открылся",reason(5)],
      ["Opening…","Waiting for clock","","Unknown format","ADC not responding","Input could not open",reason(5)])[s.source]) ||
    (!(s.flags&1) ? t("Звук заблокирован","Audio disabled") : "");
  const rate = s => s.rate ? (s.rate/1000).toLocaleString(ru?"ru":"en")+t(" кГц"," kHz") : "—";
  const busy = () => waiting || view?.pending || [1,2,3].includes(view?.state?.phase);
  const switching = () => t("Переключается…","Switching…");
  function add(parent,tag,text,cls=""){
    const e=document.createElement(tag);
    e.textContent=text;
    e.className=cls;
    parent.append(e);
    return e;
  }
  function draw(){
    const scroll=box.scrollTop, expanded=box.querySelector("details")?.open;
    const focus=document.activeElement?.dataset?.key;
    box.replaceChildren();
    const header=add(box,"header","");
    add(header,"strong",title()).id="inputTitle";
    const close=add(header,"button","×");
    close.title=t("Закрыть","Close");
    close.onclick=()=>box.close();
    const body=add(box,"section","");
    const s=view?.state, active=s?.active;
    const status=add(body,"div","","ip-status");
    status.setAttribute("role","status");
    if(busy()){
      add(status,"strong",switching()+" "+name(waiting?.from||active)+" → "+name(waiting?.to||s?.target||view.pending));
      add(body,"p",s?.phase===3?t("Возврат к прежнему входу…","Returning to previous input…"):
        t("Ждём подключения и подтверждения от модуля…","Waiting for the module to reconnect and confirm…"));
      return;
    }
    const fail=error || t(["","Ошибка команды","Модуль занят","Вход недоступен","Ошибка модуля","Нет подтверждения"],
      ["","Invalid command","Module busy","Unavailable","Module error","No confirmation"])[view?.error];
    if(fail) add(body,"p",fail,"ip-warn");
    if(!s || !online){
      add(status,"span",online?t("Читаю входы…","Reading inputs…"):t("Нет связи","Disconnected"));
      return;
    }
    const problem=source(s);
    add(status,"strong",(problem?"":"● ")+name(active),problem?"":"ip-on");
    add(status,"span",problem || rate(s)+" · "+s.bits+t(" бит"," bit"));
    if(s.failed) add(body,"p",name(s.failed)+" — "+reason(s.failure).replace(/\.$/,"")+". "+
      (active?t("Возврат на вход ","Returned to ")+name(active):""),"ip-warn");
    add(body,"h4",t("Выбери источник","Choose a source"));
    for(const row of view.items||[]){
      const current=row.id===active, selected=choice===row.id;
      const why=reason(row.id===3?2:row.why);
      const b=add(body,"button","","ip-row"+(selected?" ip-picked":""));
      b.dataset.key=row.id;
      b.disabled=!!why || !(row.flags&1) || ![0,5].includes(s.phase);
      b.setAttribute("aria-pressed",String(choice?selected:current));
      add(b,"strong",name(row.id));
      add(b,"span",why || (current?t("Активен","Active"):selected?t("Выбран","Selected"):
        row.flags&4?t("Такты от модуля","Module clock"):t("Внешние такты","External clock")),current?"ip-on":"");
      b.onclick=()=>{choice=current?0:row.id; draw();};
    }
    const board=view.board;
    if(board){
      const info=add(body,"details","");
      info.open=!!expanded;
      const scheme=id=>[null,t("Простая","Simple"),t("Универсальная","Universal")][id] || "#"+id;
      add(info,"summary",t("Схема платы","Board wiring")+" · "+scheme(board.scheme)+t(" · только чтение"," · read only"));
      if(board.requires_sck) add(info,"p",t("ЦАПу нужен SCK","DAC requires SCK"));
      if(board.held_gpio!=null && board.held_gpio!==255)
        add(info,"p",t("Внешние такты на GPIO","External clock on GPIO")+board.held_gpio,"ip-warn");
      if(s.sck!=null){
        const modes=t(["нет или не используется","от радио, идёт замер","от радио","радио не даёт SCK","от радио, не 256×Fs","от модуля"],
          ["off or unused","radio, measuring","radio","no SCK from radio","radio, not 256×Fs","module"]);
        add(info,"p","SCK · "+(modes[s.sck]||"—")+(s.sck_ratio?" · "+s.sck_ratio+"×Fs":""));
      }
      if(board.next!==board.scheme) add(info,"p",t("После включения: ","Next boot: ")+scheme(board.next));
      const grid=add(info,"div","","ip-pins");
      const pins="- Radio-BCLK Radio-LRCK Radio-DIN DAC-DOUT XSMT OUT-BCLK OUT-LRCK MCLK ADC-DIN MIC-DIN IN2-BCLK IN2-LRCK IN2-DIN SCK MOSI CS ENC-A ENC-B ENC-SW".split(" ");
      Object.assign(pins,{23:"TX",24:"RX",25:"LED"});
      for(const [fn,pin] of board.pins) add(grid,"span",(pins[fn]||"#"+fn)+" · GPIO"+pin);
    }
    if(choice) add(body,"p",t("Модуль перезапустится. Звук и связь ненадолго пропадут.",
      "The module will restart. Audio and connection will briefly drop."),"ip-warn");
    const foot=add(body,"footer","");
    add(foot,"button",choice?t("Отмена","Cancel"):t("Понятно","OK")).onclick=()=>box.close();
    if(choice) add(foot,"button",t("Переключить на ","Switch to ")+name(choice),"ip-go").onclick=async()=>{
      const job={from:active,to:choice,start:Date.now()};
      waiting=job;
      choice=0;
      error="";
      draw();
      let accepted=false;
      try { accepted=await send("select_input",job.to); } catch {}
      if(!accepted && waiting===job){
        waiting=null;
        error=t("Не удалось переключить вход","Cannot switch input");
        draw();
      }
    };
    box.scrollTop=scroll;
    if(focus) box.querySelector('[data-key="'+focus+'"]')?.focus({preventScroll:true});
  }
  function open(){
    choice=0;
    box.replaceChildren();
    draw();
    box.showModal();
    box.scrollTop=0;
  }
  window.inputPanel={update(st,call){
    send=call;
    ru=document.documentElement.lang==="ru";
    online=st.link_status==="online";
    view=st.inputs;
    const s=view?.state;
    if(waiting){
      if(!online || view?.pending || [1,2,3].includes(s?.phase)) waiting.started=true;
      if(view?.error || (online && s && !view.pending && [0,4,5].includes(s.phase) &&
          (waiting.started || s.active===waiting.to))) waiting=null;
      else if(Date.now()-waiting.start>15000){
        waiting=null;
        error=t("Нет подтверждения от модуля","No confirmation from module");
      }
    }
    if(!view && !waiting){
      error="";
      if(box.open) box.close();
      if(badge.onclick===open){
        badge.onclick=badge.onkeydown=null;
        for(const a of ["title","role","tabindex","aria-label"]) badge.removeAttribute(a);
      }
      return;
    }
    if(choice && (!online || s?.active===choice || busy())) choice=0;
    badge.onclick=open;
    badge.tabIndex=0;
    badge.setAttribute("role","button");
    badge.onkeydown=e=>{if(["Enter"," "].includes(e.key)){e.preventDefault();open();}};
    const label=busy()?switching():!online?t("Нет связи","Disconnected"):
      s?name(s.active)+" · "+(source(s)||rate(s)):title();
    badge.title=title()+" · "+label+(s?.bits?" · "+s.bits+t(" бит"," bit"):"");
    badge.setAttribute("aria-label",badge.title);
    badge.textContent=label+" ▾";
    const key=JSON.stringify([view,online,ru,!!waiting,error]);
    if(box.open && last!==key) draw();
    last=key;
  }};
})();
