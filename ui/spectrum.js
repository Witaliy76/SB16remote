// D-204. Only demo sessions use synthetic levels.
(() => {
  let current, save;
  function deviceSource(call) {
    return {
      subscribe(receive) {
        let stopped=false, id;
        async function poll(){
          if(stopped || document.hidden) return;
          const started=performance.now();
          try {
            const values=await call('spectrum_frame');
            if(!stopped && values) receive(values);
          } catch {
            // A dropped request ages out like a missing frame.
          } finally {
            if(!stopped) id=setTimeout(poll,Math.max(0,50-(performance.now()-started)));
          }
        }
        poll();
        return ()=>{stopped=true; clearTimeout(id)};
      }
    };
  }
  const demoSource = {
    subscribe(receive) {
      let count=0;
      function emit(){
        if (++count % 53 === 0) return;
        const values=new Float32Array(64);
        const t=performance.now()/1000;
        const kick=Math.exp(-9*(t%.49)), snare=Math.exp(-10*((t+.49)%.98));
        for(let i=0;i<64;i++){
          const x=i/64, bass=Math.exp(-90*(x-.16)**2);
          const j=i<21?i/4:i;
          const db=-37-19*x+9*Math.sin(j*1.7+t*4)+5*Math.sin(j*3.4-t*7)
            +bass*(14+20*kick)+snare*17*x+Math.random()*(i<21?2:10);
          values[i]=Math.round(Math.min(0,db)*2)/2;
        }
        receive(values);
      }
      emit();
      const id=setInterval(emit,50);
      return ()=>clearInterval(id);
    }
  };

  function pairDb(a,b) {
    return 10*Math.log10(10**(a/10)+10**(b/10));
  }

  const prefs = {on:true, peaks:true, mode:'64', scene:'music'};
  window.eqSpectrum = (section, plot, state, call) => {
    if (!section.closest('.studio')) return;
    if (current?.plot !== plot || !current?.bar.isConnected) {
      current?.destroy();
      current = mount(section,plot,call);
    }
    current.update(state);
  };

  window.eqSpectrum.settings=(stored,write)=>{
    save=write;
    if(stored) Object.assign(prefs,stored);
    current?.restore();
  };
  function mount(section,plot,call) {
    const hardware=deviceSource(call);
    const bar = document.createElement('div');
    bar.className = 'spectrum-tools';
    bar.innerHTML = '<button type="button"></button><select class="spec-mode"></select>'+
      '<label><input type="checkbox"><span></span></label><select class="spec-scene"></select>';
    bar.onclick = e => e.stopPropagation();
    const header = section.querySelector('.strip-h');
    header.insertBefore(bar,header.querySelector('.sg-open'));
    const [toggle,mode,label,scene] = bar.children;
    const peaks = label.firstChild;
    peaks.checked = prefs.peaks;
    // The local view options exist only in the open EQ editor.
    function syncOptions(){
      const editing=section.classList.contains('sg-editor');
      peaks.disabled=mode.disabled=scene.disabled=!editing;
    }
    syncOptions();
    const editorObserver=new MutationObserver(syncOptions);
    editorObserver.observe(section,{attributes:true,attributeFilter:['class']});
    const canvas = document.createElement('canvas');
    canvas.className = 'spec-layer';
    plot.prepend(canvas);
    const ctx = canvas.getContext('2d');
    const scale = document.createElement('div');
    scale.className = 'spec-scale';
    scale.innerHTML = '<span>0</span><span>−36</span><span>−72</span><span>dBFS</span>';
    const graph = plot.closest('.eq-curve');
    graph.append(scale);
    const note = document.createElement('span');
    note.className = 'spec-note';
    plot.append(note);
    const levels = new Float32Array(64), held = new Float32Array(64);
    let source, unsubscribe, last, due, received, demo, online, lang, visible=false, timer, start=0, end=1, key;
    const target=new Float32Array(64);
    const silence = document.getElementById('demoSilence');
    function update(st) {
      const language = document.documentElement.lang;
      const lo = st.eq_curve?.f_min_hz || 20, hi = st.eq_curve?.f_max_hz || 20000;
      start = Math.log(20/lo)/Math.log(hi/lo);
      end = Math.log(20000/lo)/Math.log(hi/lo);
      const adapter=st.demo?demoSource:(st.spectrum_available?hardware:null);
      bar.hidden=!adapter;
      const next = [language,st.demo,st.link_status,st.session_id,section.inert,silence?.checked].join();
      if (key===next && source===adapter) return;
      source=adapter;
      key=next;
      lang=language.startsWith('en');
      demo=!!st.demo;
      online=st.link_status==='online';
      toggle.textContent=lang?'Spectrum':'Спектр';
      const tip=(key,ru,en)=>window.languages?.t(key,lang?en:ru) || (lang?en:ru);
      toggle.title=tip('eq.spectrum','Спектр','Spectrum');
      label.lastChild.textContent=lang?'Peaks':'Пики';
      label.title=tip('eq.spectrumPeaks','Пики','Peaks');
      mode.title=tip('eq.spectrumMode','Вид спектра','Spectrum style');
      scene.title=tip('eq.scene','Демосигнал','Demo signal');
      mode.replaceChildren(new Option('64','64'),new Option('32','32'),new Option(lang?'Fill':'Заливка','fill'));
      scene.replaceChildren(...['music','quiet','none','old'].map((v,i)=>new Option(
        (lang?['Music','Silence','No data','Old firmware']:['Музыка','Тишина','Нет данных','Старая прошивка'])[i],v)));
      scene.value=prefs.scene;
      mode.value=prefs.mode;
      refresh();
    }
    function restore(){
      peaks.checked=prefs.peaks;
      mode.value=prefs.mode;
      refresh();
    }
    function persist(){
      const {on,mode,peaks}=prefs;
      save?.({on,mode,peaks});
      refresh();
    }
    toggle.onclick=()=>{prefs.on=!prefs.on; persist()};
    mode.onchange=()=>{prefs.mode=mode.value; persist()};
    scene.onchange=()=>{
      const previous=prefs.scene;
      prefs.scene=scene.value;
      // Dropping packets must preserve the running envelopes.
      if ([previous,prefs.scene].every(v=>v==='music' || v==='none')) return;
      refresh();
    };
    peaks.onchange=()=>{prefs.peaks=peaks.checked; persist()};
    let subscription=0;
    function refresh() {
      ++subscription;
      cancelAnimationFrame(timer);
      unsubscribe?.();
      unsubscribe=null;
      ctx.clearRect(0,0,canvas.width,canvas.height);
      const missing=!source || (demo && prefs.scene==='old');
      const on=prefs.on && !missing;
      toggle.disabled=missing;
      toggle.setAttribute('aria-pressed',String(on));
      bar.classList.toggle('hardware',!demo);
      const quiet=demo && (silence?.checked || prefs.scene==='quiet');
      note.textContent=!source?'':missing?(lang?'Not in this firmware':'Нет в этой прошивке'):
        !on?'':!online?(lang?'No data':'Нет данных'):
        quiet?(lang?'Silence':'Тишина'):'';
      graph.classList.toggle('with-spec',on);
      if (!on || note.textContent || !visible || document.hidden || section.inert) {
        levels.fill(0); held.fill(0);
        return;
      }
      levels.fill(0); held.fill(0); target.fill(0);
      due=last=received=performance.now();
      const generation=subscription;
      unsubscribe=source.subscribe(values=>{
        if(generation!==subscription) return;
        if(!online || (demo && prefs.scene==='none')) return;
        if(values?.length!==64 || !values.every(Number.isFinite)) return;
        received=performance.now();
        if(note.textContent) note.textContent='';
        const fold=prefs.mode==='32';
        for(let i=0;i<(fold?32:64);i++){
          const db=fold?pairDb(values[i*2],values[i*2+1]):values[i];
          target[i]=Math.max(0,Math.min(1,1+db/72));
        }
      });
      timer=requestAnimationFrame(frame);
    }
    function frame(now) {
      if (!plot.isConnected) return destroy();
      timer=requestAnimationFrame(frame);
      // Keep high-refresh displays from repainting this background at 120+ Hz.
      if(now+0.5<due) return;
      due=Math.max(due+1000/60,now);
      const dt=Math.max(0,now-last)/1000;
      last=now;
      const w=canvas.width,h=canvas.height;
      if (!w || !h) return;
      ctx.clearRect(0,0,w,h);
      const gap=now-received;
      if(gap>150) target.fill(0);
      if(gap>=2000 && !note.textContent) note.textContent=lang?'No data':'Нет данных';
      const attack=1-Math.exp(-dt/.022);
      for(let i=0;i<64;i++){
        levels[i]=Math.max(levels[i]-dt*40/72,levels[i]+(target[i]-levels[i])*attack);
        held[i]=Math.max(levels[i],held[i]-dt*13/72);
      }
      const gradient=ctx.createLinearGradient(0,h,0,0);
      ['#02865c','#28df72','#a9ee41','#ffda46','#ff5544'].forEach((c,i)=>
        gradient.addColorStop([0,.5,.75,.9,1][i],c));
      ctx.fillStyle=gradient;
      const fill=prefs.mode==='fill', n=prefs.mode==='32'?32:64;
      const dx=w*(end-start)/n, x0=w*start;
      ctx.globalAlpha=fill ? .38 : .6;
      if(fill){ctx.beginPath();ctx.moveTo(x0,h)}
      for(let i=0;i<n;i++){
        const v=levels[i];
        const x=x0+i*dx,y=h*(1-v);
        if(fill) ctx.lineTo(x+dx/2,y);
        else ctx.fillRect(Math.round(x),Math.round(y),Math.max(1,Math.round(dx*.78)),h);
      }
      if(fill){ctx.lineTo(w*end,h);ctx.fill()}
      else for(let y=h-4;y>0;y-=4) ctx.clearRect(0,y,w,1);
      ctx.globalAlpha=.88;
      if(prefs.peaks) for(let i=0;i<n;i++){
        const peak=held[i];
        ctx.fillRect(Math.round(x0+i*dx),Math.max(0,Math.round(h*(1-peak))-2),Math.max(1,Math.round(dx*.78)),2);
      }
    }
    const resize=new ResizeObserver(()=>{
      canvas.width=plot.clientWidth; canvas.height=plot.clientHeight;
      graph.classList.toggle('spec-small',canvas.width<400);
    });
    resize.observe(plot);
    const observer=new IntersectionObserver(([entry])=>{visible=entry.isIntersecting;refresh()});
    observer.observe(plot);
    const life=new MutationObserver(()=>{
      if (!plot.isConnected) destroy();
      else refresh();
    });
    life.observe(section,{attributes:true,attributeFilter:['inert']});
    life.observe(section.parentNode,{childList:true});
    document.addEventListener('visibilitychange',refresh);
    function destroy(){
      ++subscription;
      cancelAnimationFrame(timer);
      unsubscribe?.();
      unsubscribe=null;
      document.removeEventListener('visibilitychange',refresh);
      editorObserver.disconnect();
      life.disconnect(); observer.disconnect(); resize.disconnect();
      bar.remove(); scale.remove(); canvas.remove(); note.remove();
    }
    return {restore,update,plot,bar,destroy};
  }
})();
