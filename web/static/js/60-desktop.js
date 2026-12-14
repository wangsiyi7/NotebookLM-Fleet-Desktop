/* NotebookLM Fleet 的主导航、命令面板、主题和额度视图。 */
const FleetUI = (() => {
  "use strict";
  const main=document.body.classList.contains("fleet-shell");
  const doc=document.documentElement;
  const icons={
    library:"M4 3h4v17H4zm6 0h4v17h-4zM16 5l3-1 3 15-3 1z",
    radar:"M12 2a10 10 0 1 0 10 10M12 6a6 6 0 1 0 6 6M12 12l8-8M11 12a1 1 0 1 0 2 0 1 1 0 1 0-2 0",
    users:"M15 21v-2a5 5 0 0 0-5-5H7a5 5 0 0 0-5 5v2M12.5 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0M16 3a4 4 0 0 1 0 8M18 14a5 5 0 0 1 4 5v2",
    book:"M6 3h12a2 2 0 0 1 2 2v16H6a3 3 0 0 1-3-3V6a3 3 0 0 1 3-3M3 18a3 3 0 0 1 3-3h14M8 3v12M12 7h4",
    queue:"M9 5h12M9 12h12M9 19h12M2 5l1.5 1.5L6 3.5M2 12l1.5 1.5 2.5-3M3 19h2",
    grid:"M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM17.5 14v7M14 17.5h7",
    folder:"M2 18V6a2 2 0 0 1 2-2h5l3 3h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2ZM2 10h20",
    settings:"M10 2h4l.6 2.6 2 .8L19 4l2.5 4.2-2 1.7v4.2l2 1.7L19 20l-2.4-1.4-2 .8L14 22h-4l-.6-2.6-2-.8L5 20l-2.5-4.2 2-1.7V9.9l-2-1.7L5 4l2.4 1.4 2-.8L10 2ZM15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0",
    spark:"M10 3c0 6-3 9-8 9 5 0 8 3 8 9 0-6 3-9 8-9-5 0-8-3-8-9ZM19 2v6M16 5h6M20 16v4M18 18h4",
    sidebar:"M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM9 3v18",
    search:"M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0ZM15 15l6 6",
    refresh:"M3 11A9 9 0 0 1 18 5l3 3M21 3v5h-5M21 13a9 9 0 0 1-15 6l-3-3M3 21v-5h5",
    moon:"M20.9 13.3A9 9 0 0 1 10.7 3.1 9 9 0 1 0 20.9 13.3Z",
    sun:"M17 12a5 5 0 1 0-10 0 5 5 0 1 0 10 0M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1 1M18 18l1 1M5 19l1-1M18 6l1-1",
    arrow:"M5 12h14M13 6l6 6-6 6", right:"m9 6 6 6-6 6",
    plus:"M12 4v16M4 12h16", clock:"M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 6v6l4 2",
    cloud:"M6 18a4.5 4.5 0 0 1-.5-9 7 7 0 0 1 13.4.5A4.4 4.4 0 0 1 18 18H6Z",
    flow:"M3 7h17M16 3l4 4-4 4M21 17H4M8 13l-4 4 4 4", code:"M7 6l-5 6 5 6M17 6l5 6-5 6M14 3l-4 18",
    graph:"M4 20V10M10 20V4M16 20v-8M22 20V8",
    download:"M12 3v12M7 10l5 5 5-5M3 16v4h18v-4", check:"M4 12l5 5L20 6",
    monitor:"M3 3h18v13H3zM8 21h8M12 16v5", shield:"M12 2l8 3v6q0 7-8 11-8-4-8-11V5zM8 12l3 3 5-6"
  };
  const svg=name=>`<svg aria-hidden="true" class="fleet-icon" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[name]||icons.grid}"/></svg>`;
  const byId=id=>document.getElementById(id);
  const h=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
  const tools={
    panelWorkspace:["选材篮","从工作区挑选资料，导入笔记本","folder"],
    panelDrive:["云盘中枢","浏览投递箱、资料库与已归档产物","cloud"],
    panelBridge:["网盘互通","在百度网盘与 Google 云盘之间传输文件","flow"],
    panelColab:["Colab 直传","生成云端传输作业并查看进度","queue"],
    panelLab:["API 与 MCP","检查官方连接并调用开发工具","code"],
    panelTopics:["主题批量","按学习主题管理导入与批量生成","book"]
  };
  const pages={
    panelDash:["额度雷达","查看在线账号剩余额度与刷新时间","radar"],
    panelLedger:["账号与同步","核对授权状态，连接 Edge 和 Chrome","users"],
    panelKnowledge:["知识工作台","选择多本资料，逐本核对原文和引用","library"],
    panelNotebooks:["笔记本与 Studio 工坊","浏览内容、共享笔记本与生成产物","book"],
    panelTasks:["调度队列与审计","跟踪本地任务、云端产物和额度差值","queue"],
    panelTools:["云盘与扩展工具","文件、云盘、开发工具与批量工作流","grid"],
    panelSettings:["系统设置","更改会保存到本机，立即应用","settings"],
    ...tools
  };
  const colorMode=matchMedia("(prefers-color-scheme: dark)");
  let preference="system",current="panelDash",lastUpdate=0;
  function applyAppearance(s,saveLocal=true){
    preference=s.theme_mode||"system";
    if(!main&&typeof updateGenerationSettings==="function")updateGenerationSettings(s);
    const t=preference==="system"?(colorMode.matches?"obsidian":"atelier"):preference;
    doc.dataset.theme=t;doc.style.setProperty("--font-scale",String(Number(s.font_scale||100)/100));
    if(byId("btnThemeToggle"))byId("btnThemeToggle").innerHTML=svg(t==="obsidian"?"sun":"moon");
    if(saveLocal)try{
      localStorage.setItem("fleet_theme",t);
      localStorage.setItem("fleet_appearance",JSON.stringify({theme_mode:preference,font_scale:s.font_scale,default_language:s.default_language,cinematic_chinese:s.cinematic_chinese}));
    }catch{}
  }
  window.addEventListener("storage",e=>{
    if(e.key==="fleet_appearance" && e.newValue)applyAppearance(JSON.parse(e.newValue),false);
  });
  colorMode.addEventListener("change",()=>{if(preference==="system")loadAppearance();});
  async function loadAppearance(){
    try{applyAppearance((await api("/api/settings")).settings);}catch(e){showMessage(e.message,true);}
  }
  function showMessage(text,bad=false){
    const msg=byId("fleetNotice");
    if(!msg){if(typeof toast==="function")toast(text,bad);return;}
    msg.hidden=!text;msg.textContent=text;msg.classList.toggle("is-error",bad);
  }
  const go=id=> main?switchTab(id):location.assign("/?tab="+id);
  function navigate(id){
    if(!Object.hasOwn(pages,id))return;
    if(current==="panelSettings"&&id!==current)FleetSettings.leaveVault();
    current=id;
    const [label,desc]=pages[id];
    doc.dataset.section=id;
    document.querySelectorAll(".panel").forEach(x=>x.classList.toggle("show",x.id===id));
    document.querySelectorAll(".tab[data-panel]").forEach(x=>{
      const active=x.dataset.panel===id || (x.closest(".fleet-rail") && x.dataset.panel==="panelTools" && Object.hasOwn(tools,id));
      x.classList.toggle("active",!!active);
      if(active)x.setAttribute("aria-current","page");else x.removeAttribute("aria-current");
    });
    byId("pageTitle").textContent=label;
    byId("pageHint").textContent=desc;
    byId("toolTabs").hidden=!Object.hasOwn(tools,id);
    const buttons={
      panelDash:`<button class="btn" onclick="openKeepaliveGuideModal()">${svg("flow")}连接浏览器</button><button class="btn" id="pollAllNow" onclick="FleetUI.poll(this)">${svg("refresh")}全部测额</button>`,
      panelLedger:`<button class="btn" onclick="FleetSettings.openVault()">${svg("shield")}迁移保险箱</button><button class="btn" onclick="FleetUI.poll(this)">${svg("refresh")}全部测额</button>`,
      panelTasks:`<button class="btn" onclick="FleetUI.saveAudit(this)">${svg("download")}导出审计</button>`,
      panelSettings:`<span id="preferenceState" aria-live="polite"></span>`,
      panelTools:`<a class="btn" href="/learn" target="_blank" rel="noopener">交互学习实验室 ${svg("arrow")}</a>`
    };
    byId("pageActions").innerHTML=buttons[id]||"";
    showMessage("");
    if(id==="panelDash")updatedAt();
    if(id==="panelTasks")drawQueue();
    if(id==="panelSettings")FleetSettings.open();
    if(id==="panelWorkspace"){byId("wsSidebar").classList.remove("collapsed");loadWorkspaceTree();}
    if(id==="panelTools"){
      byId("toolsCatalog").innerHTML=Object.entries(tools).map(([key,[t,desc,icon]])=>`<button onclick="switchTab('${key}')"><i>${svg(icon)}</i><strong>${t}</strong><small>${desc}</small><span>${svg("arrow")}</span></button>`).join("");
    }
    if(id==="panelLedger")loadBrowserDiscovery();
    if(id==="panelKnowledge"){
      const params=new URLSearchParams(location.search);
      const row=params.get("tab")==="panelKnowledge"?params.get("row"):null;
      byId("fleetResearch").activate(row);
    }
    if(id==="panelNotebooks")loadNotebooks();
    if(id==="panelBridge")loadBridge();
    if(id==="panelColab")loadColabModule();
    if(id==="panelDrive")loadDrive();
    if(id==="panelLab")loadOfficialStatus();
    const url=new URL(location.href);url.searchParams.set("tab",id);
    url.searchParams.delete("row");
    history.replaceState(null,"",url);
    window.scrollTo({top:0,behavior:"instant"});
    byId("mainPane").scrollTop=0;
    if(innerWidth<820){doc.classList.remove("rail-open");byId("toggleNav").setAttribute("aria-expanded","false");}
  }
  function updatedAt(){
    if(current==="panelDash" && lastUpdate){
      byId("pageHint").textContent=new Date().toLocaleDateString("zh-CN",{month:"long",day:"numeric",weekday:"long"})+"　·　台账更新于 "+new Date(lastUpdate).toLocaleTimeString("zh-CN",{hour12:false});
    }
  }
  async function poll(button){
    button.disabled=true;button.textContent="测额中…";
    try{
      const report=await api("/api/accounts/poll-all",{method:"POST"});
      await refreshAll();
      const ok=report.results.filter(a=>a.nlm_auth_status==="ok"&&a.status!=="error").length;
      showMessage(report.count?`已更新 ${ok} 个账号，${report.count-ok} 个尚未核实。`:"尚未登记账号，请先连接浏览器或导入本机授权配置。",ok!==report.count);
    }catch(e){showMessage(e.message,true);}
    finally{button.disabled=false;button.innerHTML=svg("refresh")+(source?.port?"桌面测额":"全部测额");}
  }
  const pct=(n,d=1)=>n==null?"—":Number(n).toFixed(d)+"%";
  const healthy=x=>x.enabled&&x.nlm_auth_status==="ok";
  const oldSource=main && typeof FleetQuotaSource!=="undefined" ? FleetQuotaSource : null;
  const webUsage=main && typeof FleetWebUsage!=="undefined" ? FleetWebUsage : null;
  let source=oldSource;
  const browserMode=()=>!!webUsage?.enabled();
  // Display projections only. The original account objects remain authoritative
  // for authorization, task submission, quota checks and collaboration.
  const reading=a=>source?.active?source.get(a):healthy(a)?a:null;
  function renderQuotaView(){
    if(!main||!STATE.dashboard?.kpis)return;
    byId("radarOverview").innerHTML=canvas(STATE.dashboard.kpis)+schedule();
    matrix();
    const poll=byId("pollAllNow");
    if(poll&&!poll.disabled)poll.innerHTML=svg("refresh")+(source?.port?"桌面测额":"全部测额");
  }
  function showWebSamples(){
    source=browserMode()?webUsage:oldSource;
    renderQuotaView();
    if(typeof FleetChannels!=="undefined")FleetChannels.paint();
    if(browserMode())webUsage.paint();
  }
  async function refreshQuotaView(){
    if(!oldSource)return;
    if(webUsage)await webUsage.refresh();
    if(!browserMode())await oldSource.refresh();
    showWebSamples();
  }
  function slots(a){
    const values=(a.actions||[]).map(x=>x.remaining_deferred_artifact_generations).filter(Number.isInteger);
    const free=values.length?Math.max(0,Math.min(6,...values)):null;
    return `<div class="slot-gauge" title="上游可用延后生成槽位"><div aria-hidden="true">${Array.from({length:6},(_,i)=>`<i class="${free!=null&&i<free?"free":""}"></i>`).join("")}</div><span>${free??"—"}/6</span></div>`;
  }
  function remaining(a){
    const seconds=(Date.parse(a.five_hour_resets_at)-Date.now())/1000;
    return Number.isFinite(seconds)&&seconds>0?seconds:null;
  }
  const near=a=>{
    const row=reading(a);
    return row && remaining(row)!=null && remaining(row)<3600 && row.five_hour_remaining_pct>0;
  };
  const time=t=>new Date(t).toLocaleTimeString("zh-CN",{hour:"2-digit",minute:"2-digit",hour12:false});
  function countdown(sec){
    if(sec==null)return "待测额";
    const mins=Math.floor(sec/60);
    if(mins===0)return "不足 1 分钟";
    return (mins>=60?Math.floor(mins/60)+" 小时 ":"")+mins%60+" 分钟";
  }
  function canvas(k){
    const shared=source?.summary();
    const five=shared ? shared.five : k.avg_five_hour_remaining_pct;
    const week=shared ? shared.week : k.avg_weekly_remaining_pct;
    const circle=(r,n,color)=>`<circle cx="100" cy="100" r="${r}" fill="none" stroke="var(--track)" stroke-width="12"/>
      <circle cx="100" cy="100" r="${r}" pathLength="100" fill="none" stroke="${color}" stroke-width="12" stroke-linecap="round" stroke-dasharray="${Math.max(0,Math.min(100,n||0))} 100" transform="rotate(-90 100 100)"/>`;
    const ticks=Array.from({length:60},(_,i)=>`<path transform="rotate(${i*6} 100 100)" stroke="currentColor" opacity="${i%5?".26":".65"}" d="M100 2v${i%5?3:5}"/>`).join("");
    return `<div class="fleet-block water">
      <div class="block-head"><h2>${browserMode()?"网页剩余额度":shared?(shared.desktop?"有效余量":"原服务额度"):"可用额度"}</h2><small>${browserMode()?"按网页已用量换算":shared?"仅有效读数均值":"已授权账号均值"}</small></div>
      <div class="water-inner"><div class="rings">
        <svg viewBox="0 0 200 200" role="img" aria-label="5 小时平均余量 ${pct(five)}，本周平均余量 ${pct(week)}">${ticks}${circle(84,five,"var(--accent)")}${circle(65,week,"var(--orchid)")}</svg>
        <div class="ring-middle"><strong>${shared?shared.count:k.accounts_healthy}<small> / ${k.accounts_total}</small></strong><span>${shared?"有效快照":"已授权"}</span></div>
      </div><div class="ring-legend">
        <div><span><i></i>5 小时余量</span><b>${pct(five)}</b></div>
        <div><span><i></i>本周余量</span><b>${pct(week)}</b></div>
      </div></div>
    </div>`;
  }
  function schedule(){
    if(browserMode())return webUsage.panel();
    const soon=STATE.accounts.filter(near).length;
    const events=STATE.accounts.filter(a=>reading(a)&&remaining(reading(a))!=null)
      .map(a=>({alias:a.alias,five_hour_resets_at:reading(a).five_hour_resets_at,soon:near(a)}))
      .sort((a,b)=>remaining(a)-remaining(b));
    const list=events.map((a,i)=>{
      const pos=Math.max(1,Math.min(99,remaining(a)/180));
      return `<div class="timeline-row ${a.soon?"soon":""}" title="${h(a.alias)} · ${countdown(remaining(a))}后刷新">
        <span>${h(a.alias)}</span><div class="time-line"><b style="left:${pos}%"></b></div>
        <time>${time(a.five_hour_resets_at)}</time></div>`;
    }).join("");
    return `<div class="fleet-block timeline"><div class="block-head"><h2>${source?.active?"额度刷新时间":"刷新时间表"}</h2><small class="${soon?"amber-info":""}">${soon?soon+" 个账号将在 1 小时内刷新":"未来 5 小时"}</small></div>
      ${list?`<div class="timeline-list">${list}</div><div class="time-scale"><span>现在</span><span>+1h</span><span>+2h</span><span>+3h</span><span>+4h</span><span>+5h</span></div>`:
        `<div class="timeline-empty">${svg("clock")}<span>暂无可确认的刷新时间</span><small>成功测额后，将按上游返回的时间排列。</small></div>`}
    </div>`;
  }
  function meter(v){
    return `<div class="quota-meter"><span class="${v!=null&&v<20?"low":""}">${pct(v)}</span>
      <div><i style="width:${Math.max(0,Math.min(100,v||0))}%"></i></div></div>`;
  }
  function matrix(){
    const mode=byId("radarFilter").value;
    const list=STATE.accounts.filter(a=>mode==="all"||(mode==="soon"?(browserMode()?!webUsage.get(a)?.active:near(a)):mode==="ok"?healthy(a):!healthy(a)));
    const total=STATE.accounts.length;
    const shared=source?.active;
    byId("onlineSummary").textContent=total?`共 ${total} 个账号 · 桌面 CH1 已授权 ${STATE.accounts.filter(x=>x.enabled && x.oauth_status_live==="ok").length} 个 · CH2 已登录 ${STATE.accounts.filter(healthy).length} 个${browserMode()?" · 网页用量只读":shared?" · 原服务额度只读":""}`:"";
    if(!total){
      byId("acctCards").innerHTML=`<div class="fleet-empty">${svg("users")}<h3>连接第一个账号</h3><p>导入本机已有的 NotebookLM 授权，或连接浏览器发现账号。</p>
        <div><button class="btn primary" onclick="importExistingProfiles(this)">导入本机授权配置</button><button class="btn" onclick="switchTab('panelLedger')">管理账号 ${svg("arrow")}</button></div></div>`;
      return;
    }
    const rows=list.map((a,i)=>{
      const live=healthy(a),q=reading(a);
      const tier=browserMode()?h(webUsage.statusLine(a)):shared?(q?.tier?(q.desktop?"桌面 · ":"原服务 · ")+h(q.tier.toUpperCase()):"未匹配额度"):
        a.tier_verified_at||live?h(a.tier?.toUpperCase()):"等级待核验";
      const msg=!a.enabled?"已停用":live?a.quota_status==="error"?"测额失败":"已授权":a.nlm_auth_status==="expired"?"授权过期":"待授权";
      return `<tr><td><div class="person"><i class="avatar tone${a.id%5}">${h(Array.from(a.alias||a.email||"·").slice(0,1).join("").toUpperCase())}</i><div>
        <button class="plain-link" onclick="FleetUI.account(${a.id})" title="${h(a.email)}">${h(a.alias)}</button>
        <small>${tier}${a.is_hub_master?" · 主盘":""}</small></div></div></td>
        <td><span class="health ${live&&a.quota_status!=="error"?"ok":"warn"}">${msg}</span></td>
        <td>${q?.historical?"<small>历史</small>":""}${meter(q?.five_hour_remaining_pct)}</td><td>${q?.historical?"<small>历史</small>":""}${meter(q?.weekly_remaining_pct)}</td>
        <td><span class="${near(a)?"amber-info":""}">${browserMode()?h(q?.active?q.fiveReset||"未提供":q?.reason||"等待采样"):q&&remaining(q)?countdown(remaining(q)):"—"}</span>${near(a)?"<small>即将刷新</small>":""}</td>
        <td>${shared?(Number.isFinite(q?.captured)?source.printDate(q.captured,q.historical):"—"):slots(live?a:{})}${q?.historical?`<small>${browserMode()?h(q.reason):q.desktop?"等候复测":q.expired?"原服务授权过期":"上次更新失败"}</small>`:""}</td>
        <td><button class="flat-icon" aria-label="管理 ${h(a.alias)}" title="查看用量与授权" onclick="FleetUI.account(${a.id})">${svg("right")}</button></td></tr>`;
    }).join("");
    byId("acctCards").innerHTML=rows?`<div class="matrix-scroll"><table class="matrix"><thead><tr><th>账号</th><th>${shared?"桌面 CH2":"状态"}</th><th>5 小时余量</th><th>周余量</th><th>${browserMode()?"网页重置":"距刷新"}</th><th>${browserMode()?"网页测量":shared?"测量时间":"可用槽位"}</th><th aria-label="查看账号"></th></tr></thead><tbody>${rows}</tbody></table></div>`:
      `<div class="fleet-empty compact">当前筛选条件下没有匹配的账号。<button class="btn sm" onclick="document.getElementById('radarFilter').value='all';FleetUI.matrix()">查看全部</button></div>`;
  }
  function account(id){
    const a=STATE.accounts.find(a=>a.id===id);if(!a)return;
    const snapshot=source?.get(a);
    const official=(a.oauth_status_live||a.official_oauth_status)==="ok";
    const ref=browserMode()?webUsage.history(a):snapshot?.desktop?`<div class="quota-source"><div><strong>D 盘独立会话 · ${snapshot.historical?"历史":"桌面实测"}</strong><small>测量时间　${source.printDate(snapshot.captured,true)}</small></div></div>`:snapshot ? `<div class="quota-source"><div><strong>原服务 127.0.0.1:${source.port} · 只读</strong>
      <small>${snapshot.historical?(snapshot.expired?"原服务授权过期，以下是历史额度。":"最近测额失败，以下是历史额度。"):""}测量时间　${source.printDate(snapshot.captured,true)}。以下额度来自原服务，当前桌面${healthy(a)?"已授权":"待授权"}。</small></div></div>` : "";
    const prices={1:"音频",2:"讲解视频",3:"电影级视频",5:"信息图",6:"幻灯片",7:"简报",9:"闪卡",10:"测验",11:"思维导图",27:"中篇漫画",28:"长篇漫画"};
    const costs=(a.actions||[]).filter(r=>prices[r.code]&&r.estimated_cost_percent!=null)
      .map(r=>`<div><span>${prices[r.code]}</span><b>${pct(r.estimated_cost_percent,2)}</b></div>`).join("");
    showModal(`<div class="account-inspect"><div class="block-head"><h2>${h(a.alias)}</h2>
        <button class="flat-icon" aria-label="关闭" onclick="closeModal()">×</button></div><p>${h(a.email)}　·　${h(a.tier_verified_at||healthy(a)?a.tier.toUpperCase():"等级待核验")}</p>
      ${ref}<div class="account-costs"><div><span>5 小时余量</span><b>${pct((snapshot||a).five_hour_remaining_pct,2)}</b></div><div><span>周余量</span><b>${pct((snapshot||a).weekly_remaining_pct,2)}</b></div></div>
      <h3>最新报价</h3><div class="account-costs">${costs||"<p>授权并测额后显示。</p>"}</div>
      <p class="hint">桌面测额时间　${h(a.quota_captured_at||"尚未测额")}<br>最近发现　${h(a.last_discovered_at||"无浏览器记录")}<br>最近会话同步　${h(a.last_cookie_sync_at||"无同步记录")}</p>
      <div class="modal-actions"><button class="btn" onclick="closeModal();filterNotebooksByAccount(${id})">查看笔记本</button>
      ${official?`<button class="btn primary" onclick="FleetChannels.openPanel(STATE.accounts.find(x=>x.id===${id}),'ch1')">CH1 查看笔记本</button>`:""}
      <button class="btn" onclick="oauthOfficial(${id})">${official?"重新授权 CH1":"官方 API 授权"}</button><button class="btn" onclick="openCh2LoginModal(${id})">CH2 独立登录</button>
      <button class="btn primary" onclick="closeModal();pollOne(${id})">桌面重新测额</button></div></div>`);
  }
  const actionNames={cinematic_video:"电影级视频",video:"视频",audio:"音频",slide_deck:"幻灯片",report:"报告",study_guide:"学习指南",flashcards:"闪卡",quiz:"测验",data_table:"数据表",mind_map:"思维导图",infographic:"信息图",comic:"漫画",site:"交互站",chat:"对话",browser_site:"交互站",ingest_text:"添加文本",ingest_url:"添加链接",ingest_file:"添加文件",ingest_drive:"导入云盘",share_notebook:"共享笔记本"};
  const actionName=kind=>Object.hasOwn(actionNames,kind)?actionNames[kind]:kind;
  let auditSequence=0;
  async function audit(){
    if(current!=="panelTasks")return;
    const seq=++auditSequence,slot=byId("auditRows");
    try{
      const {items}=await api("/api/studio-audit?limit=50");
      if(seq!==auditSequence)return;

      const names={pending:"待调度",running:"执行中",waiting_quota:"等待额度",deferred_later:"云端生成",done:"已完成",failed:"失败",canceled:"已取消"};
      slot.innerHTML=items.map(a=>{
        const observed=a.policy==="native_observation";
        const diff=a.actual_delta_5h_pct==null?"—":Number(a.actual_delta_5h_pct).toFixed(2)+" 个百分点";
        return `<tr><td><button class="plain-link" data-audit-notebook="${a.notebook_id}" title="${h(a.notebook_title)}">${h(a.notebook_title||"查看笔记本")}</button>
            <small>${h(a.created_at)}</small></td>
          <td>${h(actionName(a.task_type))}<small>${h(names[a.status]||a.status)}</small></td>
          <td>${h(a.owner_alias)} → ${h(a.executor_alias)}<small>${observed?"工作区观察，作者未确认":a.executor_id===a.owner_id?"持有人执行":"Editor 协作"}</small></td>
          <td>${pct(a.before_remaining_pct,2)} → ${pct(a.after_remaining_pct,2)}</td>
          <td>${observed?"—":diff}</td></tr>`;
      }).join("")||'<tr><td colspan="5" class="empty">协作任务和原生工作区确认的新产物将显示在这里。</td></tr>';
    }catch(e){slot.innerHTML=`<tr><td colspan="5">${h(e.message)}</td></tr>`;}
  }
  if(main){
    byId("auditRows").onclick=e=>{
      const b=e.target.closest("[data-audit-notebook]");
      if(b)openNotebookSubpage(+b.dataset.auditNotebook,b.textContent);
    };
    byId("checkAudit").onclick=async e=>{
      const button=e.currentTarget;
      button.disabled=true;
      try{
        const r=await api("/api/studio-audit/refresh",{method:"POST"});
        byId("auditResult").textContent=r.busy?"另一次核对正在进行。":`已更新 ${r.updated} 项，${r.errors} 个笔记本暂时无法访问。`;
        await Promise.all([loadTasks(),audit()]);
      }catch(err){byId("auditResult").textContent=err.message;}
      finally{button.disabled=false;}
    };
  }
  function drawQueue(){
    if(!byId("queueSlots"))return;
    audit();
    byId("queueSlots").innerHTML=STATE.accounts.filter(a=>a.enabled).map(a=>`<div><span>${h(a.alias)}</span>${slots(healthy(a)?a:{})}</div>`).join("")||
      "<small>登记并测额后显示各账号的空位。</small>";
    byId("queueControl").textContent="单号上限 "+(STATE.settings.max_studio_slots||6)+" 项";
  }
  function draw(){
    const k=STATE.dashboard?.kpis;
    if(!k)return;
    lastUpdate=Date.now();
    applyAppearance(STATE.settings);
    const counts={navAccts:k.accounts_total,tabNbCount:k.notebooks_count,navTasks:k.pending_tasks+k.running_tasks+k.deferred_tasks,
      tabBridgeCount:k.bridge_active_jobs,tabColabCount:k.colab_jobs_count};
    for(const [id,v] of Object.entries(counts))if(byId(id))byId(id).textContent=v||"";
    byId("radarOverview").innerHTML=canvas(k)+schedule();
    updatedAt();matrix();drawQueue();
    const alerts=STATE.diagnostics?.expiring_soon_accounts||[];
    const box=byId("dashKeepaliveBanner");
    box.hidden=!alerts.length;
    box.textContent=alerts.map(x=>x.alias+" 将于 "+x.expire_date+" 到期").join("　");
    if(current==="panelSettings")FleetSettings.sync();
    const locationURL=new URL(location.href);
    if(current==="panelLedger"&&locationURL.searchParams.has("account")){
      const requested=Number(locationURL.searchParams.get("account"));
      locationURL.searchParams.delete("account");history.replaceState(null,"",locationURL);
      if(STATE.accounts.some(row=>row.id===requested))account(requested);
    }
  }
  const dialog=document.createElement("dialog");
  dialog.className="fleet-dialog fleet-command";
  dialog.setAttribute("aria-label","搜索与快速操作");
  dialog.innerHTML=`<label>${svg("search")}<input id="fleetQuery" role="combobox" aria-expanded="true" aria-controls="fleetMatches" aria-autocomplete="list" autocomplete="off" placeholder="搜索笔记本、账号与操作" aria-label="搜索笔记本、账号与操作"><kbd>Esc</kbd></label>
     <div id="fleetMatches" role="listbox" aria-label="搜索结果"></div><footer><span>↑ ↓ 选择</span><span>Enter 打开</span></footer>`;
  document.body.append(dialog);
  let actions=[],active=0,serial=0,searchTimer,searching=false,openAfterSearch=false;
  function showRows(list){
    actions=list;active=0;
    byId("fleetMatches").innerHTML=list.map((x,i)=>`<button type="button" id="match-${i}" data-match="${i}" role="option" aria-selected="${i===0}">
      ${svg(x.icon)}<span>${h(x.name)}</span><small>${h(x.hint)}</small></button>`).join("")||"<p>没有匹配的内容。</p>";
    if(list.length)byId("fleetQuery").setAttribute("aria-activedescendant","match-0");
    else byId("fleetQuery").removeAttribute("aria-activedescendant");
  }
  function run(i){
    const a=actions[i];if(a){dialog.close();a.action();}
  }
  async function search(q){
    const id=++serial;
    q=q.trim().toLowerCase();
    const match=text=>text.toLowerCase().includes(q);
    const choices=Object.entries(pages).map(([k,[name,,icon]])=>({name,icon,hint:"前往",action:()=>go(k)}));
    choices.unshift({name:"借额度生成",icon:"spark",hint:"协作 Studio",action:()=>openCollaboration(main?null:NB_ID)});
    choices.push({name:"刷新当前页面",icon:"refresh",hint:"F5",action:partialRefresh});
    if(main){
      choices.push({name:"同步笔记本",icon:"flow",hint:"账号",action:syncAllNotebooks});
      choices.push({name:"连接浏览器",icon:"users",hint:"Edge / Chrome",action:openKeepaliveGuideModal});
    }
    const suggested=choices.filter(x=>match(x.name+" "+x.hint));
    if(!q){showRows(suggested);return;}
    searching=true;
    try{
      const [books,people]=await Promise.all([api("/api/notebooks?limit=10&q="+encodeURIComponent(q)),
        main?Promise.resolve(STATE.accounts):api("/api/accounts").then(x=>x.accounts)]);
      if(serial!==id || !dialog.open)return;
      const notebooks=books.notebooks.map(n=>({name:n.title,hint:n.account_alias+" · 笔记本",icon:"book",
        action:async()=>{if(main)await openNotebookSubpage(n.id,n.title);else location.assign("/notebooks/"+n.id);}}));
      const accts=people.filter(a=>match(a.alias+" "+a.email)).slice(0,8).map(a=>({
        name:a.alias,hint:"账号",icon:"users",action:()=>main?account(a.id):location.assign("/?tab=panelLedger&account="+a.id)
      }));
      showRows([...notebooks,...accts,...suggested]);
    }catch(e){if(id===serial)byId("fleetMatches").insertAdjacentHTML("beforeend",`<p>${h(e.message)}</p>`);}
    finally{
      if(id===serial){
        searching=false;
        if(openAfterSearch&&dialog.open&&actions.length)run(0);
        openAfterSearch=false;
      }
    }
  }
  function command(){
    if(dialog.open){dialog.close();return;}
    if(document.querySelector("dialog[open]"))return;
    byId("fleetQuery").value="";
    dialog.showModal();byId("fleetQuery").focus();search("");
  }
  byId("fleetQuery").addEventListener("input",e=>{
    clearTimeout(searchTimer);serial++;
    active=0;actions=[];openAfterSearch=false;searching=!!e.target.value.trim();
    byId("fleetQuery").removeAttribute("aria-activedescendant");
    if(!searching){search("");return;}
    byId("fleetMatches").innerHTML="<p>正在搜索…</p>";
    searchTimer=setTimeout(()=>search(e.target.value),140);
  });
  dialog.addEventListener("close",()=>{
    clearTimeout(searchTimer);serial++;searching=false;openAfterSearch=false;
  });
  dialog.addEventListener("keydown",e=>{
    if(e.isComposing)return;
    if(e.key==="Enter"&&searching){e.preventDefault();openAfterSearch=true;return;}
    if(!actions.length)return;
    if(e.key==="Enter"){e.preventDefault();return run(active);}
    if(["ArrowDown","ArrowUp"].includes(e.key)){
      e.preventDefault();
      active=(active+(e.key==="ArrowDown"?1:-1)+actions.length)%actions.length;
      dialog.querySelectorAll("[data-match]").forEach((b,i)=>b.setAttribute("aria-selected",i===active));
      byId("fleetQuery").setAttribute("aria-activedescendant","match-"+active);
      byId("match-"+active).scrollIntoView({block:"nearest"});
    }
  });
  dialog.addEventListener("click",e=>{const b=e.target.closest("[data-match]");if(b)run(+b.dataset.match);});
  async function partialRefresh(){
    if(!main){await loadDetail(false);return;}
    const button=byId("partialRefresh");if(button.disabled)return;
    button.disabled=true;
    try{
      if(current==="panelKnowledge"){await byId("fleetResearch").refresh();return;}
      await refreshAll();
      const fn={panelLedger:loadBrowserDiscovery,panelNotebooks:loadNotebooks,panelTasks:loadTasks,
        panelDrive:loadDrive,panelWorkspace:loadWorkspaceTree,panelBridge:loadBridge,panelColab:loadColabModule,
        panelLab:loadOfficialStatus,panelSettings:FleetSettings.open}[current];
      if(fn)await fn();
    }catch(e){showMessage(e.message,true);}
    finally{button.disabled=false;}
  }
  async function saveAudit(button){
    button.disabled=true;
    try{
      const data=await api("/api/studio-audit/export",{method:"POST"});
      if(!main){
        const slot=document.querySelector("#coStatus");
        if(slot)slot.textContent="已保存 "+data.path;
      }else showMessage("已导出 "+data.count+" 条协作记录至 "+data.path);
      return data;
    }catch(e){showMessage(e.message,true);throw e;}
    finally{button.disabled=false;}
  }
  document.addEventListener("fleet-navigate",e=>{
    if(main&&e.target===byId("fleetResearch")&&["panelTasks","panelLedger"].includes(e.detail?.tab))go(e.detail.tab);
  });
  document.addEventListener("keydown",e=>{
    if(e.isComposing||byId("fleetResearch")?.shadowRoot?.querySelector("dialog[open]"))return;
    if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="k"){e.preventDefault();command();return;}
    if(e.key==="F5"){e.preventDefault();if(!document.querySelector("dialog[open]"))partialRefresh();return;}
    if((e.ctrlKey||e.metaKey)&&e.key===","){
      e.preventDefault();
      if(dialog.open)dialog.close();
      if(!document.querySelector("dialog[open]"))go("panelSettings");
    }
  },true);
  document.querySelectorAll("[data-icon]").forEach(el=>el.innerHTML=svg(el.dataset.icon));
  if(byId("openCommand"))byId("openCommand").onclick=command;
  if(main){
    byId("btnThemeToggle").onclick=async()=>{
      const next=doc.dataset.theme==="obsidian"?"atelier":"obsidian";
      try{await FleetSettings.persist({theme_mode:next});}catch(e){showMessage(e.message,true);}
    };
    const nav=byId("toggleNav");
    function resizeNav(){
      nav.setAttribute("aria-expanded",String(innerWidth<820?doc.classList.contains("rail-open"):innerWidth<1160?doc.classList.contains("rail-wide"):!doc.classList.contains("rail-mini")));
    }
    function dismissNav(){
      if(doc.classList.contains("rail-open")){
        doc.classList.remove("rail-open");resizeNav();nav.focus();
      }
    }
    document.addEventListener("keydown",e=>{if(e.key==="Escape")dismissNav();});
    document.addEventListener("click",e=>{
      if(!e.target.closest(".fleet-rail,#toggleNav"))dismissNav();
    });
    nav.onclick=()=>{
      doc.classList.toggle(innerWidth<820?"rail-open":innerWidth<1160?"rail-wide":"rail-mini");
      resizeNav();
      if(innerWidth<820&&doc.classList.contains("rail-open"))document.querySelector(".fleet-rail button.active")?.focus();
    };
    addEventListener("resize",resizeNav);resizeNav();
    byId("partialRefresh").onclick=partialRefresh;
    byId("readQuotaSource").onclick=refreshQuotaView;
    webUsage?.bind();
    if(typeof FleetChannels!=="undefined")FleetChannels.bind();
    byId("radarFilter").onchange=matrix;
    setInterval(()=>{
      if(current==="panelDash"&&STATE.dashboard&&!document.hidden&&!document.querySelector("dialog[open]")){
        const block=byId("radarOverview").querySelector(".timeline");
        if(block && !block.matches(":hover"))block.outerHTML=schedule();
        if(!byId("acctCards").contains(document.activeElement))matrix();
      }
    },30000);
  }else{
    loadAppearance();
    document.addEventListener("visibilitychange",()=>{if(!document.hidden)loadAppearance();});
  }
  return {actionName,navigate,draw,drawQueue,refreshQuotaView,showWebSamples,account,matrix,poll,audit,saveAudit,partialRefresh,command,applyAppearance,showMessage,svg,h};
})();
