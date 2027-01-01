"""Run with python tests/studio_stop.py. No transport, devices or audio."""
from pathlib import Path
from playwright.sync_api import sync_playwright

UI = Path(__file__).resolve().parents[1] / "ui"


def scenario(page, closing):
    page.goto("about:blank")
    page.set_content('<html lang="ru"><body><button id="calOpen"></button></body></html>')
    page.add_style_tag(path=str(UI/"calibration.css"))
    page.add_script_tag(path=str(UI/"calibration.js"))
    page.evaluate("""() => {
      const st={calibration:true,link_status:"online",bypass:{available:true,on:1}};
      window.trace=[];
      let mode=4, fail=true;
      const call=async (_,a,d)=>{
        trace.push(a);
        if(a===5) await new Promise(resolve=>window.releaseTune=resolve);
        if(a===6){
          mode=1;
          if(fail){fail=false;return {code:-1};}
        }
        if(a===2) mode=1;
        if(a===4){
          if(d.args.join()!=="3,3,0,-200,800") throw Error("unsafe start");
          mode=2;
        }
        if(a===9) mode=3;
        const values={
          1:{size:84,version:1,rate:48000,signals:7,low:-200,high:0,fmin:400,fmax:3000,
             cutmin:200,cutmax:3000,slope:24,count:5,boost:30,seconds:60},
          2:123,8:{mode,flags:3,active:0,reason:0,left:50},10:[{id:0}],
          11:{flags:0,id:0,rows:[],cut:0,slope:0}
        };
        return {code:0,value:values[a]};
      };
      window.bypass=v=>{st.bypass.on=v;calPanel.update(st,call);};
      bypass(1);
    }""")
    page.click("#calOpen")
    page.get_by_text("Начать калибровку",exact=True).click()
    page.get_by_text("Далее →",exact=True).click()
    page.fill("#calFrequency","80")
    page.press("#calFrequency","Tab")
    page.click("#calUseTone")
    page.click("#calStart")
    page.wait_for_selector("#calStart:disabled")
    page.evaluate("""() => {
        const f=document.querySelector('#calFrequency');
        f.value='90'; f.dispatchEvent(new Event('change'));
    }""")
    page.wait_for_function("()=>!!window.releaseTune")
    if closing:
        page.keyboard.press("Escape")
    else:
        page.click("#calBox .stop")
    assert page.evaluate("trace.at(-1)") == 5
    page.evaluate("releaseTune()")
    page.wait_for_function("()=>document.querySelector('#calStatus').textContent.includes('Повторяю')")
    page.wait_for_function("()=>trace.filter(a=>a===6).length===2")
    if closing:
        page.wait_for_selector("#calBox",state="hidden")
    else:
        page.wait_for_selector("#calStart:enabled")
        page.get_by_text("Далее →",exact=True).click()
        page.get_by_text("Пропустить",exact=True).click()
        page.wait_for_selector("#calBypass")
        page.evaluate("bypass(0)")
        assert page.is_hidden("#calBypass")
    assert page.evaluate("trace.slice(trace.indexOf(5),trace.indexOf(5)+4)") == [5,6,6,3 if closing else 8]


if __name__=="__main__":
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel="msedge")
        page=browser.new_page(viewport={"width":806,"height":493})
        page.set_default_timeout(5000)
        for closing in (False,True):
            scenario(page,closing)
        browser.close()
        print("TUNE / STOP / retry / close / bypass OK")
