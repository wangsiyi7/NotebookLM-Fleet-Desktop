/* A website measurement is display-only. Never pass it to the scheduler. */
const FleetWebUsage=(()=>{
  "use strict";
  const id=name=>document.getElementById(name);
  const on=()=>STATE.settings?.browser_usage_enabled==="true";
  const period=()=>Math.max(5,Number(STATE.settings?.browser_sync_minutes)||15);
  const sourceName=kind=>kind==="edge"?"Edge":kind==="chrome"?"Chrome":"浏览器";
  const errors={
    signed_out:"网页已退出登录",identity_mismatch:"网页邮箱不符",wrong_page:"页面已跳转",
    unavailable:"未找到用量入口",timeout:"网页响应超时",unsupported:"未能读取用量",
    ambiguous:"用量信息不明确",browser_closed:"标签页已关闭或已切换",scan_failed:"扫描未完成"
  };
  let rows=new Map(),inFlight=null,detail="",revision=0;
  const stamp=(t,full=false)=>new Date(t).toLocaleString("zh-CN",{
    ...(full?{month:"2-digit",day:"2-digit"}:{}),hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false});
  const percentPair = row => [row.five_used,row.weekly_used].every(v=>Number.isFinite(v)&&v>=0&&v<=100);
  const validStamp = t => Number.isFinite(t)&&t<=Date.now()+60000;
  function bound(a) {
    const row=rows.get(a.id);
    return a.enabled&&row&&Number.isInteger(row.authuser)&&row.authuser===a.authuser_slot?row:null;
  }
  function readout(a) {
    if(!on()||!a?.enabled)return null;
    const row=bound(a);
    if(!row)return null;
    const measured=Date.parse(row.measured_at);
    const stale=!validStamp(measured)||Date.now()-measured>(2*period()+1)*60000;
    const valid=validStamp(measured)&&percentPair(row);
    const state=(!row.ok?errors[row.reason]||"上次采样失败":!valid?"数据无效":stale?"等候更新":"已测");
    const fresh=row.ok===true && valid && !stale;
    return {
      browser:sourceName(row.browser_kind),valid,active:fresh,reason:state,
      five_hour_remaining_pct:valid?100-row.five_used:null,
      weekly_remaining_pct:valid?100-row.weekly_used:null,
      captured:measured,historical:valid&&!fresh,
      fiveReset:row.five_reset||"",weekReset:row.weekly_reset||"",
      history:Array.isArray(row.history)?row.history.filter(x=>x&&validStamp(Date.parse(x.measured_at))&&percentPair(x)):[]
    };
  }
  function current(){
    return STATE.accounts.map(a=>({a,q:readout(a)})).filter(x=>x.q?.active);
  }
  function summary(){
    const selected=current();
    const mean=key=>selected.length?selected.reduce((sum,x)=>sum+x.q[key],0)/selected.length:null;
    return {count:selected.length,five:mean("five_hour_remaining_pct"),week:mean("weekly_remaining_pct")};
  }
  function timing(text){
    return String(text||"").replace(/^Resets?\s+(?:at\s+)?/i,"").replace(/\s+at\s+/i," ")
      .replace(/^tomorrow\b/i,"明天").replace(/^today\b/i,"今天");
  }
  function panel(){
    const updated=STATE.accounts.map(a=>({a,q:readout(a)})).filter(x=>x.q);
    const rowsHTML=updated.map(({a,q})=>`<div class="browser-reset"><b>${esc(a.alias)}</b>
      <span>${q.active?esc(timing(q.fiveReset)||"未提供"):esc(q.reason)}</span>
      <span>${q.active?esc(timing(q.weekReset)||"未提供"):"—"}</span></div>`).join("");
    return `<div class="fleet-block timeline">
      <div class="block-head"><h2>网页重置时间</h2><small>按原生页面显示</small></div>
      ${rowsHTML?`<div class="browser-reset head"><b>账号</b><span>5 小时</span><span>本周</span></div>
      <div class="usage-scroll">${rowsHTML}</div>`:'<div class="timeline-empty">等待首次网页用量。请保持配对的浏览器运行。</div>'}
    </div>`;
  }
  function statusLine(account){
    const q=readout(account);
    if(!q)return on()?"网页待检测":"";
    return q.browser+" · "+(q.active?"网页已测":q.reason);
  }
  function history(a){
    const q=readout(a);
    if(!q?.valid)return "";
    const rows=q.history.slice(-24).reverse().map(x=>`<tr>
      <td>${stamp(Date.parse(x.measured_at),true)}</td>
      <td>${(100-x.five_used).toFixed(1)}%</td><td>${(100-x.weekly_used).toFixed(1)}%</td></tr>`).join("");
    return `<div class="quota-source"><div><strong>${q.browser} · 原生用量 · ${q.historical?"历史":"已测"}</strong>
      <small>${stamp(q.captured,true)}　网页重置时间　${esc(timing(q.fiveReset)||"未提供")} / ${esc(timing(q.weekReset)||"未提供")}</small>
      <small>网页读数只用于监控，独立登录后才可在桌面执行 CH2 任务。</small></div></div>
      ${rows?`<details class="usage-history"><summary>查看近 ${Math.min(24,q.history.length)} 次用量</summary>
        <table><thead><tr><th>检测时间</th><th>5 小时剩余</th><th>周剩余</th></tr></thead><tbody>${rows}</tbody></table></details>`:""}`;
  }
  function paint(){
    const bar=id("usageMonitor");
    if(!bar)return;
    const enabled=on();
    if(!enabled){
      const total=STATE.accounts.filter(a=>a.enabled).length;
      const auth=STATE.accounts.filter(a=>a.enabled&&a.oauth_status_live==="ok").length;
      const browser=STATE.accounts.filter(a=>a.enabled&&Date.now()-Date.parse(a.last_discovered_at)<(2*period()+1)*60000);
      const recent=browser.length?Math.max(...browser.map(a=>Date.parse(a.last_discovered_at))):null;
      const local=STATE.accounts.filter(a=>a.enabled&&a.nlm_auth_status==="ok").length;
      id("usageTitle").textContent=`CH1 已授权 ${auth}/${total}　·　CH2 已登录 ${local}/${total}`;
      id("usageHint").textContent=`浏览器近期识别 ${browser.length} 个账号${recent?"，最近同步 "+stamp(recent,true):""}。桌面每 ${Number(STATE.settings?.poll_interval_min)||12} 分钟复测已登录账号的额度。`;
      id("requestBrowserUsage").textContent="管理与测试";
      id("requestBrowserUsage").disabled=false;
      id("stopBrowserUsage").hidden=true;
      return;
    }
    id("usageTitle").textContent="浏览器动态监控";
    const button=id("requestBrowserUsage");
    button.textContent=enabled?"立即采样":"开启并采样";
    id("stopBrowserUsage").hidden=!enabled;
    const reqAt=Number(STATE.settings?.browser_usage_request||0);
    const active=current();
    const all=STATE.accounts.map(bound).filter(r=>r&&validStamp(Date.parse(r.last_attempt_at)));
    const last=Math.max(0,...all.map(r=>Date.parse(r.last_attempt_at)||0));
    const completed=all.filter(r=>Date.parse(r.last_attempt_at)>=reqAt).length;
    const total=STATE.accounts.filter(a=>a.enabled).length;
    const wait=enabled&&reqAt>0&&completed<total && Date.now()-reqAt<Math.max(2,total)*60000;
    const hint=wait?`本轮已收到 ${completed}/${total} 个结果。扩展通常在一分钟内开始，按账号依次读取。`:
      active.length?`最近检测 ${stamp(last,true)} · 新鲜读数 ${active.length}/${total} · 过期和失败项不计入平均值。`:
      "暂无有效网页读数，请确认 Edge 或 Chrome 已登录，扩展版本为 2.1 或更高且未暂停。";
    id("usageHint").textContent=detail||(enabled?`每 ${period()} 分钟检测　${hint}`:"复用已登录的浏览器，只查看用量面板。检测时逐个打开临时后台标签，不传输登录凭证。");
    id("usageHint").classList.toggle("is-error",!!detail);
    if(id("quotaSourceBar") && enabled)id("quotaSourceBar").hidden=true;
    if(id("ledgerQuotaSource") && enabled){
      id("ledgerQuotaSource").hidden=false;
      id("ledgerQuotaSource").textContent=`网页用量已测 ${active.length} / ${total} 个账号。CH1 与 CH2 的桌面授权分别显示。`;
    }
    if(id("quotaSourceStatus") && enabled)id("quotaSourceStatus").textContent="正在显示浏览器用量。暂停监控后可查看本机历史来源。";
    if(id("usageSettingState"))id("usageSettingState").textContent=enabled?"当前监控由扩展 2.1 提供，用量数据保存在本机。":"已暂停。可以打开额度雷达重新启用。";
    if(id("radarFilter")){
      const opt=id("radarFilter").querySelector('[value="soon"]');
      if(opt)opt.textContent=enabled?"网页待更新":"即将刷新";
    }
  }
  function refresh(){
    if(!on()){revision++;inFlight=null;rows.clear();detail="";paint();return Promise.resolve();}
    if(inFlight)return inFlight;
    const seq=++revision;
    inFlight=api("/api/system/browser-usage",{cache:"no-store",signal:AbortSignal.timeout(24000)}).then(r=>{
      if(seq!==revision||!on())return;
      if(!Array.isArray(r.items))throw Error();
      rows=new Map(r.items.map(item=>[item.account_id,item]));
      detail="";
    }).catch(()=>{
      if(seq!==revision)return;
      rows=new Map();
      detail="无法读取本机监控记录，请检查桌面服务和版本。";
    }).finally(()=>{if(seq===revision){inFlight=null;paint();}});
    return inFlight;
  }
  async function request(enabled){
    const btn=id("requestBrowserUsage"),stop=id("stopBrowserUsage");
    btn.disabled=stop.disabled=true;
    try{
      await FleetSettings.persist({browser_usage_enabled:enabled,browser_usage_request:enabled?String(Date.now()):""});
      await FleetUI.refreshQuotaView();
    }catch(e){detail="保存监控设置失败，请重试。";paint();}
    finally{btn.disabled=stop.disabled=false;}
  }
  function bind(){
    id("requestBrowserUsage").onclick=()=>on()?request(true):switchTab("panelLedger");
    id("stopBrowserUsage").onclick=()=>request(false);
    const update=async()=>{
      if(document.hidden||!on()||!STATE.dashboard||inFlight)return;
      if(!["panelDash","panelLedger","panelSettings"].some(x=>id(x)?.classList.contains("show")))return;
      const prev=rows;
      await refresh();
      if(rows!==prev)FleetUI.showWebSamples();
    };
    setInterval(update,12000);
    document.addEventListener("visibilitychange",update);
  }
  return {enabled:on,bind,refresh,get:readout,summary,statusLine,history,panel,paint,printDate:stamp,
    get active(){return on();},get port(){return on()?"browser":"";}};
})();
