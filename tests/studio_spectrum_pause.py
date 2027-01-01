"""D-204: drive the real canvas with a controlled clock and source, without COM."""
from pathlib import Path
from playwright.sync_api import sync_playwright


def check(page, lang):
    page.set_content(f"""<html lang="{lang}"><body class="studio"><section>
        <div class="strip-h"></div><div class="eq-curve">
        <div class="eq-plot" style="width:640px;height:360px"></div>
        </div></section></body></html>""")
    page.add_script_tag(path=str(Path(__file__).resolve().parents[1]/"ui/spectrum.js"))
    page.evaluate("""() => {
        let time=0, draw, receive, rects=[];
        performance.now=()=>time;
        window.requestAnimationFrame=fn=>{draw=fn;return 1};
        const card=document.querySelector('section'), plot=card.querySelector('.eq-plot');
        const call=()=>new Promise(resolve=>{receive=resolve});
        const later=window.setTimeout;
        window.setTimeout=(fn,ms,...args)=>later(fn,ms===50?0:ms,...args);
        const link=link_status=>eqSpectrum(card,plot,{demo:false,spectrum_available:true,link_status},call);
        link('online');
        const ctx=plot.querySelector('canvas').getContext('2d');
        const fill=ctx.fillRect.bind(ctx);
        ctx.fillRect=(x,y,w,h)=>{rects.push(y);fill(x,y,w,h)};
        const note=()=>plot.querySelector('.spec-note').textContent;
        window.ready=()=>!!receive && ctx.canvas.height===360;
        window.sample=ms=>{
          time=ms;rects=[];draw(time);
          return [rects[0],rects[64],note()];
        };
        window.sound=async()=>{
          while(!receive) await new Promise(resolve=>later(resolve,5));
          receive(new Float32Array(64).fill(-6));receive=null;
          await Promise.resolve();return note();
        };
        window.disconnect=()=>{link('offline');return note()};
    }""")
    page.wait_for_function("ready()", polling=20)
    page.evaluate("sound()")
    sample=lambda ms: page.evaluate("sample", ms)
    for t in range(20, 201, 20):
        sample(t)
        page.evaluate("sound()")
    bar, peak, note=sample(350)
    assert not note and bar < 40
    for t in (450, 850, 1350):
        y, p, note=sample(t)
        assert not note
        # 360 px / 72 dB. Bars fall at 40 dB/s, peaks at 13 dB/s.
        assert abs(y-bar-(t-350)*.2)<=1, (t,y,bar)
        assert abs(p-peak-(t-350)*.065)<=1, (t,p,peak)
    assert not sample(2180)[2]
    missing="Нет данных" if lang=="ru" else "No data"
    y,p,note=sample(2200)
    assert note==missing and p<360 and y==360
    assert page.evaluate("sound()")==""
    assert sample(2300)[0]<40
    assert page.evaluate("disconnect()")==missing


if __name__=="__main__":
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel="msedge")
        for lang in ("ru","en"):
            check(browser.new_page(),lang)
            print(lang,"PASS")
        browser.close()
