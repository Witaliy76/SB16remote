"""Exercise the hardware UI path with a scripted pywebview API, without a port."""
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

with sync_playwright() as pw:
    browser=pw.chromium.launch(channel="msedge")
    page=browser.new_page(viewport={"width":806,"height":493})
    page.set_default_timeout(3000)
    errors=[]
    page.on("pageerror",lambda e: errors.append(e))
    js=page.evaluate
    click=page.click
    page.goto((Path(__file__).resolve().parents[1]/"ui/index.html").as_uri())
    js("""()=>{
        window.calls=[];
        window.pywebview={api:{
          store_preset:async(...args)=>{calls.push(args);return {ok:true}},
          apply_device_preset:async id=>{calls.push(["apply",id]);return {ok:true}},
          refresh_device_presets:async()=>({ok:true})
        }};
        const pid='aa'.repeat(16);
        window.state={demo:false,connected:true,link:{can_write:true}};
        window.dp={available:true,can_apply:true,features:0xfffffff,status:'idle',read_at:1,
          meta:{active:pid,dirty:1,slots:[{id:pid,populated:true},{id:'bb'.repeat(16)},{id:'cc'.repeat(16)}]},
          items:[{id:pid,name:'Мой звук'},{id:'646665707265736574666c6174000000',name:'flat'}]};
        window.recv=async part=>presetDemo.receive(Object.assign(dp,part));
        presetDemo.update(state);
        return recv({});
    }""")
    click(".pr-name")
    click('[data-slot=flat]')
    click(".pr .primary")
    assert js("calls.length")==1
    assert not page.is_visible(".pr.writing")
    js("recv({store_ack:{request_id:calls[0][2],result:0}})")
    assert page.is_visible(".pr.writing")
    js("recv({storage:{request_id:'other',phase:3}})")
    page.wait_for_timeout(650)
    assert page.is_visible(".pr.writing") and js("calls.length")==1
    js("recv({storage:{request_id:calls[0][2],phase:4}})")
    assert page.is_visible(".pr.notice") and js("calls.length")==1
    click(".pr .primary")
    assert js("calls[0][2]!==calls[1][2]")
    js("recv({store_ack:{request_id:calls[1][2],result:0},storage:{request_id:calls[1][2],phase:2}})")
    assert "ОЖИДАНИЕ" in page.inner_text(".pr")
    js("recv({storage:{request_id:calls[1][2],phase:3}})")
    page.wait_for_timeout(750)
    assert js("calls.length===3&&calls[2][0]==='apply'")
    js("recv({apply_synced:true,read_at:2})")
    def write():
        click(".pr-save")
        click(".pr .primary")
        click(".pr .primary")
    for flag,phase,part in [(1,2,"ждёт паузы"),(1,1,"ещё выполняется"),(0,0,"был занят")]:
        write()
        n=js("calls.length")
        js("recv({store_ack:{request_id:calls.at(-1)[2],result:2}})")
        js(f"Object.assign(dp.meta,{{pending_flags:{flag},last:{{phase:{phase}}}}});recv({{read_at:dp.read_at+1}})")
        assert part in page.inner_text(".pr"),page.inner_text(".pr")
        assert js("calls.length")==n
        page.keyboard.press("Escape")
        js("dp.meta.pending_flags=0")
    write()
    n=js("calls.length")
    js("recv({store_ack:{request_id:calls.at(-1)[2],result:0}})")
    js("presetDemo.update({...state,connected:false})")
    assert "Связь потеряна" in page.inner_text(".pr")
    js("presetDemo.update(state);dp.meta.last={request_id:calls.at(-1)[2],phase:3};recv({read_at:20})")
    assert js("calls.length")==n and "Сохранено" in page.inner_text(".pr-row")
    assert not page.is_visible(".pr.notice"),"Connection lost stays open after the link is back"
    js("""()=>{dp.meta.active=null;dp.meta.dirty=0;dp.meta.last=null;
        dp.meta.slots[1].state="error";dp.meta.slots[2].state="empty";return recv({read_at:30})}""")
    page.keyboard.press("Escape")
    click(".pr-name")
    assert page.inner_text("[data-slot=user2]")=="Ошибка чтения"
    assert page.inner_text("[data-slot=user3]")=="Пусто"
    assert page.is_disabled("[data-slot=user2]") and page.is_disabled("[data-slot=user3]")
    assert page.locator(".item",has=page.locator("[data-slot=user2]")).locator(".more").count()==0
    if len(sys.argv)>1:page.screenshot(path=sys.argv[1])
    page.keyboard.press("Escape")
    click(".pr-save")
    assert "3 · Пусто" in page.inner_text(".pr .choices .selected")
    page.click(".pr .choices button:nth-child(2)")
    assert "2 · Ошибка чтения" in page.inner_text(".pr .choices .selected")
    page.fill(".pr input","Новый")
    n=js("calls.length")
    click(".pr .primary")
    assert js("calls.length")==n+1 and js("calls.at(-1)[0]")=="save" and js("calls.at(-1)[1]")=="bb"*16
    js("recv({store_ack:{request_id:calls.at(-1)[2],result:0}})")
    page.wait_for_timeout(700)
    js("recv({storage:{request_id:calls.at(-1)[2],phase:3}})")
    js("recv({apply_synced:true,status:'idle'})")
    # Exercise every route to a loud preset with no device or real dialogs.
    js("""async () => {
        window.calls=[];
        dp.meta.active='aa'.repeat(16);
        dp.meta.dirty=1;
        dp.meta.slots[1]={id:'bb'.repeat(16),populated:true,state:'ok'};
        dp.items.push({id:'bb'.repeat(16),name:'  DRUNKEN SCREAM '});
        await recv({read_at:40,status:'idle',apply_synced:false,storage:null,store_ack:null});
    }""")
    click(".pr-name")
    click("[data-slot=user2]")
    click(".pr footer button:nth-child(2)")
    assert page.is_visible(".pf-alert") and not js("calls.length")
    page.keyboard.press("Escape")
    click(".pr-name")
    click("[data-slot=user2]")
    click(".pr .primary")
    assert js("calls.at(-1)[0]")== "save"
    js("recv({store_ack:{request_id:calls.at(-1)[2],result:0}})")
    page.wait_for_timeout(700)
    js("recv({storage:{request_id:calls.at(-1)[2],phase:3}})")
    assert page.is_visible(".pf-alert") and js("calls.length")==1
    page.keyboard.press("Escape")
    js("dp.meta.active='bb'.repeat(16); recv({read_at:41})")
    click(".pr-name")
    click(".pr section > .wide:last-child")
    assert page.is_visible(".pf-alert") and js("calls.length")==1
    page.keyboard.press("Escape")
    js("dp.meta.dirty=0;recv({read_at:42})")
    click(".pr-name")
    click("[data-slot=user2]")
    assert page.is_visible(".pf-alert")
    click(".pf .primary")
    assert js("calls.at(-1)[0]")=="apply"
    js("dp.meta.active='aa'.repeat(16);recv({apply_synced:true,read_at:43})")
    click(".pr-save")
    click(".pr .choices button:nth-child(2)")
    click(".pr .primary")
    click(".pr .primary")
    js("recv({store_ack:{request_id:calls.at(-1)[2],result:0}})")
    page.wait_for_timeout(700)
    js("recv({storage:{request_id:calls.at(-1)[2],phase:3}})")
    assert not page.is_visible(".pf-alert") and js("calls.at(-1)[0]")=="apply"
    print("PASS loud preset warnings and already playing exception")
    assert not errors,errors
    print("PASS ordered save/apply, retry, WAIT_SAFE, BUSY x3, recovery, damaged slot")
    browser.close()
