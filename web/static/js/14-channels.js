/* Account actions use only this desktop instance. A read-only quota source is
   never an authorization source. No OAuth credentials are exposed to this UI. */
const FleetChannels = (() => {
  "use strict";
  const id = name => document.getElementById(name);
  const enabled = a => Boolean(a.enabled);
  const localCH1 = a => (a.oauth_status_live || a.official_oauth_status) === "ok";
  const localCH2 = a => a.nlm_auth_status === "ok";
  const methods = {ch1:"official_rest",ch2:"notebooklm_py"};
  const typed = mode => mode === "ch1" ? "CH1" : "CH2";
  const active = (a,mode) => enabled(a) && (mode === "ch1" ? localCH1(a) : localCH2(a));
  const table = new Map();
  const busy = new Map();
  const recordKey = (a,mode) => [mode,a.id,a.email.trim().toLowerCase()].join("|");
  let activeBatch = false, stopping = false, viewId = 0;
  function timeLabel() {
    return new Date().toLocaleTimeString("zh-CN",{hour12:false});
  }
  function message(text,failed=false) {
    const box=id("channelLog");
    if (!box) return;
    box.textContent=text;
    box.classList.toggle("is-error",failed);
    box.hidden=!text;
  }
  function shortReason(status, detail) {
    if (/invalid_grant|invalid_token|unauthenticated|invalid.credentials|登录过期|授权已过期/i.test(detail) || status === 401)
      return "授权已失效，请重新登录";
    if (/permission.denied|access_denied|forbidden/i.test(detail) || status===403)
      return "Google 拒绝访问，请核对账号与项目权限";
    if (status===429 || /rate.limit|resource.exhausted/i.test(detail)) return "服务繁忙，请稍后再试";
    if (/timeout|网络|证书|ssl|connect/i.test(detail)) return "连接超时或网络异常，请检查网络设置";
    return status ? "请求未完成（HTTP "+status+"）" : "本机服务不可达，请稍后重试";
  }
  async function request(path, query, expected, key) {
    const url = "/api/official/"+path+"?"+new URLSearchParams(query);
    let response;
    try {
      response = await fetch(url, {method:"GET",credentials:"omit",redirect:"error",cache:"no-store",
        signal:AbortSignal.timeout(180000)});
    } catch { throw Error("网络异常或请求超时，请稍后重试"); }
    const data=await response.json().catch(()=>({}));
    if (!response.ok) throw Error(shortReason(response.status,String(data.detail||"")));
    if (data.channel_used!==expected || !Array.isArray(data[key])) throw Error("服务返回的通道或数据不符合预期");
    return data[key];
  }
  function checkOne(account,mode) {
    if (!Object.hasOwn(methods,mode) || !active(account,mode)) return Promise.reject(Error("请先完成该账号的桌面授权"));
    const key = recordKey(account,mode);
    if (busy.has(key)) return busy.get(key);
    const run=request("notebooks",{account_id:String(account.id),channel:methods[mode]},methods[mode],"notebooks")
      .then(rows=>{
        table.set(key,{ok:true,count:rows.length,at:timeLabel()});
        return rows;
      }).catch(error=>{
        table.set(key,{ok:false,error:error.message,at:timeLabel()});
        throw error;
      }).finally(()=>{busy.delete(key);paint();});
    busy.set(key,run);
    paint();
    return run;
  }
  function badges(account,mode) {
    const has=active(account,mode);
    const key=recordKey(account,mode);
    const stored=has?table.get(key):null;
    const label=mode==="ch1"?"授权":"登录";
    const state=!enabled(account)?"已停用":busy.has(key)?"查看中…":!has?
      ((mode==="ch1"?account.oauth_status_live:account.nlm_auth_status)==="expired"?"已过期":"待"+label):
      stored ? (stored.ok?"读取成功":"需检查") : (mode==="ch1"?"已授权":"已登录");
    const web=typeof FleetWebUsage!=="undefined" && mode==="ch2"?FleetWebUsage.statusLine(account):"";
    const detail=stored?(stored.ok?stored.count+" 本 · "+stored.at:stored.error):web;
    const button=has?"查看笔记本":mode==="ch1"?"Google 授权":"D 盘登录";
    return `<span class="health ${has&&stored?.ok!==false?"ok":"warn"}">${state}</span>
      ${detail?`<small class="result-note">${esc(detail)}</small>`:""}
      ${enabled(account)?`<button class="link channel-open" data-account="${account.id}" data-channel="${mode}" ${busy.has(key)?"disabled":""}>${button}</button>`:""}`;
  }
  function level(account) {
    if (account.tier_verified_at || localCH2(account)) return tierPill(account.tier);
    if(typeof FleetWebUsage!=="undefined"&&FleetWebUsage.enabled())return '<span class="pill p-gray">待本机核验</span>';
    const quota=typeof FleetQuotaSource!=="undefined"?FleetQuotaSource.get(account):null;
    if (quota?.tier) return tierPill(quota.tier)+'<small class="result-note">原服务'+(quota.historical?"历史":"")+'</small>';
    return '<span class="pill p-gray">待核验</span>';
  }
  function paint() {
    const card=id("channelPanel");
    if (!card || !Array.isArray(STATE.accounts)) return;
    const rows=STATE.accounts.filter(enabled);
    for (const mode of Object.keys(methods)) {
      const n=rows.filter(a=>active(a,mode)).length;
      const verified=rows.filter(a=>active(a,mode)&&table.get(recordKey(a,mode))?.ok).length;
      const needs=rows.filter(a=>!active(a,mode) || table.get(recordKey(a,mode))?.error?.includes("失效"));
      id("stat-"+mode).textContent=`${n} / ${rows.length}`;
      id("meter-"+mode).textContent=mode==="ch1"?"已授权":"已登录";
      id("count-"+mode).textContent=verified?"本次读取成功 "+verified+" 个":"尚未运行列表测试";
      const start=id("start-"+mode);
      start.disabled=!needs.length || activeBatch;
      start.textContent=needs.length?(mode==="ch1"?"逐个授权":"逐个登录")+"（"+needs.length+"）":(mode==="ch1"?"已全部授权":"已全部登录");
    }
    id("checkChannels").disabled=activeBatch||!rows.some(a=>localCH1(a)||localCH2(a));
    id("stopChannels").hidden=!activeBatch;
    for (const row of document.querySelectorAll("#ledgerBody tr[data-acct]")) {
      const a=rows.find(x=>x.id===Number(row.dataset.acct));
      if(!a)continue;
      for (const mode of Object.keys(methods)) {
        const cell=row.querySelector('[data-cell="'+mode+'"]');
        if(!cell || cell.contains(document.activeElement))continue;
        const content=badges(a,mode);
        if(cell._last!==content){cell.innerHTML=content;cell._last=content;}
      }
      const cell=row.querySelector("[data-tier]");
      if(cell && cell._last!==level(a)){cell.innerHTML=level(a);cell._last=level(a);}
    }
  }
  async function checkAll() {
    if (activeBatch) return;
    const tasks=STATE.accounts.flatMap(a=>Object.keys(methods).filter(m=>active(a,m)).map(mode=>({a,mode})));
    if(!tasks.length){message("请先完成一个桌面账号的登录或授权。");return;}
    activeBatch=true;
    stopping=false;
    let done=0,ok=0,index=0;
    const progress=()=>message(`正在只读核验 ${done} / ${tasks.length}　·　成功 ${ok}　·　不创建笔记本或生成产物`);
    paint();progress();
    async function worker() {
      while(!stopping && index<tasks.length){
        const {a,mode}=tasks[index++];
        try{await checkOne(a,mode);ok++;}catch{/* Row shows the sanitized reason. */}
        done++;
        if(!stopping)progress();
      }
    }
    try{await Promise.all([worker(),worker()]);}
    finally{
      activeBatch=false;paint();
      message(`${stopping?"已停止后续检测":"只读检测完成"} · 成功 ${ok} / ${done} 个通道，未授权通道已跳过。${done>ok?"请查看对应行的错误说明。":""}`,done>ok);
    }
  }
  function launch(a,mode){
    if(!enabled(a))return;
    const action=mode==="ch1"?oauthOfficial:openCh2LoginModal;
    action(a.id);
  }
  function next(mode) {
    const a=[...STATE.accounts].filter(enabled).sort((x,y)=>(x.authuser_slot??99)-(y.authuser_slot??99))
      .find(item=>!active(item,mode)||table.get(recordKey(item,mode))?.error?.includes("失效"));
    if(a) launch(a,mode); else paint();
  }
  function openPanel(a,mode) {
    if (!active(a,mode)) {launch(a,mode);return;}
    const ticket=++viewId;
    showModal(`<section class="channel-browser" id="channelBrowser" data-ticket="${ticket}">
      <div class="block-head"><h2>${typed(mode)} · 笔记本</h2><button class="flat-icon" aria-label="关闭笔记本列表" onclick="closeModal()">×</button></div>
      <p class="hint">${esc(a.email)} · 桌面客户端 · 仅读取</p>
      <div class="ch-row"><input id="channelQuery" type="search" placeholder="按标题查找" aria-label="按标题查找笔记本" disabled>
        <button id="channelReload" class="btn sm">重新读取</button>
        <button id="channelRenew" class="btn sm">${mode==="ch1"?"重新授权":"重新登录"}</button></div>
      <p id="channelReport" role="status">正在读取云端列表…</p>
      <div id="channelResults"></div>
    </section>`,true);
    const panel=id("channelBrowser");
    const visible=()=>panel.isConnected&&ticket===viewId;
    const report=panel.querySelector("#channelReport");
    const results=panel.querySelector("#channelResults");
    const query=panel.querySelector("#channelQuery");
    panel.querySelector("#channelReload").onclick=()=>openPanel(a,mode);
    panel.querySelector("#channelRenew").onclick=()=>launch(a,mode);
    const load=async()=>{
      try{
        const list=await checkOne(a,mode);
        if(!visible())return;
        let offset=0, generation=0;
        query.disabled=false;
        function showList(){
          if(!visible())return;
          const seq=++generation;
          const filter=query.value.trim().toLowerCase();
          const filtered=list.filter(nb=>String(nb.title||nb.displayName||"").toLowerCase().includes(filter));
          report.textContent=`读取成功，共 ${list.length} 本${filter?"，匹配 "+filtered.length+" 本":""}。`;
          const slice=filtered.slice(offset,offset+20);
          results.innerHTML=slice.map((nb,i)=>`<article class="ch-book">
            <div><b>${esc(nb.title||nb.displayName||"未命名笔记本")}</b>
            <button data-open-book="${i}" class="btn sm">查看来源</button></div>
            <div class="ch-sources" hidden></div></article>`).join("")+
            (filtered.length>20?`<div class="ch-row"><button class="btn sm" data-page="-1" ${offset?"":"disabled"}>上一页</button>
              <span>第 ${Math.floor(offset/20)+1} / ${Math.ceil(filtered.length/20)} 页</span>
              <button class="btn sm" data-page="1" ${offset+20>=filtered.length?"disabled":""}>下一页</button></div>`:"");
          for(const btn of results.querySelectorAll("[data-page]")){
            btn.onclick=()=>{offset+=20*Number(btn.dataset.page);showList();results.scrollTop=0;};
          }
          for(const btn of results.querySelectorAll("[data-open-book]")){
            btn.onclick=async()=>{
              const out=btn.closest("article").querySelector(".ch-sources");
              if(!out.hidden){out.hidden=true;btn.textContent="查看来源";return;}
              const nb=slice[Number(btn.dataset.openBook)];
              const handle=nb.resource_name||nb.id||nb.name;
              if(!handle){out.textContent="此项未返回可查询的标识。";out.hidden=false;return;}
              btn.disabled=true;out.hidden=false;out.textContent="正在读取来源…";
              try{
                const sources=await request("sources",{account_id:a.id,channel:methods[mode],notebook_id:handle},methods[mode],"sources");
                if(!visible()||seq!==generation)return;
                out.innerHTML=`<strong>${sources.length} 项来源</strong>`+
                  sources.map(item=>`<p>${esc(item.title||item.displayName||item.name||item.id||"未命名来源")}</p>`).join("");
                btn.textContent="收起来源";
              }catch(e){out.textContent=e.message;btn.textContent="收起";}
              finally{btn.disabled=false;}
            };
          }
        }
        query.oninput=()=>{offset=0;showList();};showList();
      }catch(e){if(visible()){report.textContent=e.message;report.classList.add("is-error");}}
    };
    void load();
  }
  function bind() {
    if(!id("channelPanel"))return;
    id("checkChannels").onclick=checkAll;
    id("stopChannels").onclick=()=>{stopping=true;message("正在完成已发出的只读请求，后续账号不再发起。");};
    for(const mode of Object.keys(methods))id("start-"+mode).onclick=()=>next(mode);
    id("ledgerBody").addEventListener("click",e=>{
      const btn=e.target.closest("[data-account][data-channel]");
      if(!btn)return;
      const a=STATE.accounts.find(x=>x.id===Number(btn.dataset.account));
      if(a&&Object.hasOwn(methods,btn.dataset.channel))openPanel(a,btn.dataset.channel);
    });
  }
  return {badges,level,bind,paint,checkAll,openPanel,next,localCH1,localCH2};
})();
