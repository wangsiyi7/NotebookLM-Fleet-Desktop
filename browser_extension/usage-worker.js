/* Temporary tabs are owned by this worker. No account session leaves the browser. */
"use strict";
const FleetUsage = (() => {
  const PULSE="fleet_usage_request";
  const MAX_ATTEMPT=55000;
  const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  const reasons=new Set(["signed_out","identity_mismatch","wrong_page","unavailable","timeout","unsupported","ambiguous","browser_closed","scan_failed"]);
  let running=false;
  function failure(reason) { return {ok:false,reason:reasons.has(reason)?reason:"scan_failed"}; }
  function safeValue(result) {
    if (result?.ok !== true) return failure(result?.reason);
    const {five_used,weekly_used,five_reset="",weekly_reset=""}=result;
    if (![five_used,weekly_used].every(v=>Number.isFinite(v)&&v>=0&&v<=100))return failure("unsupported");
    if (![five_reset,weekly_reset].every(s=>typeof s==="string"&&s.length<=64&&!/[\r\n@<>]/.test(s)))return failure("unsupported");
    // Never forward arbitrary text from the page, even if it looks like a reset label.
    const safeReset=text=>!text||(/\d/.test(text)&&!/\d{5}/.test(text)&&
      /^(?:[0-9 :.,/\-\u00a0\u202f年月日号號時时点分秒周星期天一二三四五六上下午凌晨晚中将在於將于后重置刷新小鐘钟設间間：]|\b(?:resets?|refreshes|at|on|in|hours?|hrs?|minutes?|mins?|days?|am|pm|today|tomorrow|mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b)+$/i.test(text));
    if(!safeReset(five_reset)||!safeReset(weekly_reset))return failure("unsupported");
    return {ok:true,five_used,weekly_used,five_reset,weekly_reset};
  }
  function matchesHome(raw,slot) {
    try {
      if(!Number.isInteger(slot)||slot<0||slot>15)return false;
      const u=new URL(raw);
      if(u.searchParams.getAll("authuser").length>1)return false;
      if(u.protocol!=="https:"||u.port||u.username||u.password||
        !["notebook.google.com","notebooklm.google.com"].includes(u.hostname))return false;
      if(!/^\/(?:u\/\d+\/?)?$/.test(u.pathname))return false;
      const fromPath=u.pathname.match(/^\/u\/(\d+)/)?.[1];
      const fromQuery=u.searchParams.get("authuser");
      return [fromPath,fromQuery].every(v=>v==null||String(slot)===v);
    }catch{return false;}
  }
  async function checkPage(row) {
    let stage="";
    function step(tag) {
      if (stage===tag) return;
      stage=tag;
      if(typeof document!=="undefined"){
        const field=document.getElementById("usageStep");
        if(field)field.textContent="#"+row.authuser+"　"+tag;
      }
    }
    step("正在打开原生主页");
    const url=`https://notebook.google.com/?authuser=${row.authuser}&hl=en`;
    let tab=null, userTookOver=false;
    const onSelect=info=>{if(tab && info.tabId===tab.id)userTookOver=true;};
    chrome.tabs.onActivated.addListener(onSelect);
    try {
      tab=await chrome.tabs.create({url,active:false});
      const end=Date.now()+MAX_ATTEMPT;
      while(Date.now()<end) {
        const info=await chrome.tabs.get(tab.id);
        if(userTookOver||info.active){userTookOver=true;return failure("browser_closed");}
        if(info.url?.startsWith("https://accounts.google.com/"))return failure("signed_out");
        if(info.url && info.url!=="about:blank" && info.status==="complete" && !matchesHome(info.url,row.authuser))return failure("wrong_page");
        if(!info.url)step("等待可访问的首页");
        else if(info.status!=="complete")step("网页载入中");
        if(info.status==="complete" && matchesHome(info.url,row.authuser)){
          if(stage!=="内容脚本尚未就绪")step("已加载，等待用量面板");
          try {
            const message = {type:"fleet.usage.read",email:row.email,slot:row.authuser};
            let timer,result;
            try{
              result=await Promise.race([
                chrome.tabs.sendMessage(tab.id,message,{frameId:0}),
                new Promise(resolve=>{
                  timer=setTimeout(()=>resolve(failure("timeout")),Math.min(30000,Math.max(50,end-Date.now())));
                })
              ]);
            }finally{clearTimeout(timer);}
            const after=await chrome.tabs.get(tab.id);
            if(userTookOver||after.active){userTookOver=true;return failure("browser_closed");}
            if(!matchesHome(after.url,row.authuser)||after.pendingUrl&&!matchesHome(after.pendingUrl,row.authuser))
              return failure("wrong_page");
            const hints={identity:"未找到可核对的账号按钮",settings:"未找到设置按钮",menu:"未找到用量菜单",reading:"等待用量弹窗",numbers:"读数格式不明确"};
            if(result?.ok)step("已取得两项百分比");
            else if(result && Object.hasOwn(hints,result.phase))step(hints[result.phase]);
            else if(!result)step("内容脚本未响应");
            return safeValue(result);
          } catch { step("内容脚本尚未就绪"); }
        }
        await wait(750);
      }
      return failure("timeout");
    }catch{return failure("browser_closed");}
    finally{
      chrome.tabs.onActivated.removeListener(onSelect);
      if(tab && !userTookOver){
        try{
          const live=await chrome.tabs.get(tab.id);
          const staying=!live.pendingUrl||matchesHome(live.pendingUrl,row.authuser)||live.pendingUrl.startsWith("https://accounts.google.com/");
          if(!live.active && staying && (matchesHome(live.url,row.authuser)||live.url?.startsWith("https://accounts.google.com/")||
            !live.url||live.url==="about:blank")) await chrome.tabs.remove(tab.id);
        }catch{/* Closed externally. */}
      }
    }
  }
  async function send(config,state,row,result) {
    const fresh=await FleetDiscovery.candidateConfig(config.port);
    if(!fresh || !fresh.desktop_mode || !fresh.usage_enabled || fresh.base!==config.base ||
       fresh.token!==config.token)return false;
    const response=await fetch(config.base+"/api/accounts/browser-usage",{
      method:"POST", credentials:"omit",redirect:"error",cache:"no-store",
      headers:{"Content-Type":"application/json","X-Fleet-Heartbeat-Token":fresh.token},
      body:JSON.stringify({
        browser_kind:FleetDiscovery.identifyBrowser(),instance_id:state.instanceId,
        email:row.email,authuser:row.authuser,...safeValue(result)
      }),signal:AbortSignal.timeout(24000)
    });
    if(!response.ok) throw new Error("HTTP "+response.status);
    return true;
  }
  async function report(data) {
    await chrome.storage.session.set({usageProgress:{...data,ts:Date.now()}});
  }
  async function withLock(config,provided,manual=false) {
    if (!navigator.locks) return sample(config,provided,manual);
    return navigator.locks.request("fleet-usage-read",{ifAvailable:true},async lock=>{
      if(lock) return sample(config,provided,manual);
    });
  }
  async function sample(config,provided,manual=false) {
    if(running || (!config?.desktop_mode && !(manual && config.previewOnly)) || (!manual && !config.usage_enabled))return;
    running=true;
    const status={running:true,total:0,done:0,ok:0,sent:0,slots:[],preview:!config.usage_enabled};
    try{
      await chrome.storage.session.set({usageStop:false});
      await report(status);
      let result=provided;
      if (!result && !config.previewOnly) result=await FleetDiscovery.sync(manual?"manual":"usage");
      const state=await chrome.storage.local.get(["instanceId","enabled"]);
      if(!state.instanceId || !result?.base || result.base!==config.base || !Array.isArray(result?.results)){
        if(!manual){status.reason="pairing";return;}
        // Standalone, in-memory preview. No submission or browser login import.
        config={previewOnly:true,usage_enabled:false};
        status.preview=true;
        const scan=await FleetDiscovery.scan(16);
        result={results:scan.accounts.map(row=>({...row,ok:true}))};
      }
      const rows=result.results.filter(x=>x.ok && typeof x.email==="string"&&
        Number.isInteger(x.authuser)&&x.authuser>=0&&x.authuser<16);
      status.total=rows.length;
      if(!rows.length){status.reason="empty";return;}
      await report(status);
      for(const row of rows){
        if(!manual && (await chrome.storage.local.get("enabled")).enabled===false){status.reason="paused";break;}
        if((await chrome.storage.session.get("usageStop")).usageStop===true){status.reason="paused";break;}
        if(config.usage_enabled) {
          const live = await FleetDiscovery.candidateConfig(config.port);
          if(!live?.usage_enabled||!live.desktop_mode||live.token!==config.token){status.reason="disconnected";break;}
        }
        const values=await checkPage(row);
        if(typeof document!=="undefined"){
          const entry=document.getElementById("usageStep");
          if(entry){
            const history=document.getElementById("usageTrace");
            if(history){
              const label=document.createElement("div");
              label.textContent=entry.textContent;
              history.append(label);
            }
          }
        }
        status.done++;
        if(values.ok)status.ok++;
        if(config.usage_enabled){
          try{
            if(await send(config,state,row,values))status.sent++;
            else {status.reason="disconnected";break;}
          }catch(e){status.reason=/^HTTP \d{3}$/.test(e.message)?e.message:"send_failed";}
        }
        status.slots.push({slot:row.authuser,...values});
        await report(status);
      }
      if(status.done===status.total && status.sent===status.total && !status.reason)
        await chrome.storage.session.set({usageLastRun:Date.now(),usageHandled:config.usage_request||""});
    }catch{status.reason="unavailable";}
    finally{
      running=false;
      status.running=false;
      await report(status);
    }
  }
  async function maybe(result) {
    if(running||!result?.base||!result?.desktop_mode)return;
    const config=await FleetDiscovery.connect().catch(()=>null);
    if(!config?.usage_enabled||config.base!==result.base)return;
    const {usageLastRun=0,usageHandled=""}=await chrome.storage.session.get(["usageLastRun","usageHandled"]);
    const period=Math.max(5,config.interval_minutes||15)*60000;
    if(!config.usage_request||usageHandled===config.usage_request){
      if(Date.now()-usageLastRun<period-45000)return;
    }
    await withLock(config,result);
  }
  async function pulse(){
    if(running)return;
    const {port,enabled}=await chrome.storage.local.get(["port","enabled"]);
    if(enabled===false||!Number.isInteger(port)||port<8765||port>8775)return;
    const config=await FleetDiscovery.candidateConfig(port);
    if(!config?.desktop_mode||!config.usage_enabled||!config.usage_request)return;
    const seen=await chrome.storage.session.get("usageHandled");
    if(config.usage_request!==seen.usageHandled){
      await withLock(config,null);
    }
  }
  async function arm(){
    if(!await chrome.alarms.get(PULSE))await chrome.alarms.create(PULSE,{periodInMinutes:1});
  }
  async function manual(){
    if(running)return;
    await chrome.storage.session.set({usageStop:false});
    const config=await FleetDiscovery.connect().catch(()=>null);
    await withLock(config?.desktop_mode && config.usage_enabled ? config :
      {previewOnly:true,usage_enabled:false},null,true);
  }
  return {PULSE,arm,maybe,pulse,manual,checkPage,matchesHome,safeValue};
})();
