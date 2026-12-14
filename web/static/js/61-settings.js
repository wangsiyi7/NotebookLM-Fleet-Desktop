/* 系统设置。保存按输入顺序发出，失败时回到服务器已确认的值。 */
const FleetSettings=(()=>{
  "use strict";
  const id=k=>document.getElementById(k);
  const {h,svg}=FleetUI;
  const pane=k=>document.querySelector('[data-pane="'+k+'"]');
  const field=k=>document.querySelector('[data-setting="'+k+'"]');
  const post=(path,body={},method="POST")=>api("/api/system/"+path,{method,body:JSON.stringify(body)});
  const read=path=>api("/api/system/"+path);
  let proxyDraft=false,focusVault=false,section="basic", preview="", logsPaused=false, sequence=Promise.resolve(),saving=0;
  const folders=[
    ["workspace_root","工作区根目录","stWorkspaceRoot"],
    ["drive_library_root","Google 云盘资料库","stLibraryRoot"],
    ["drive_hub_root","Google Drive Hub","stHubRoot"]
  ];
  id("prefFolders").innerHTML=folders.map(([key,name,dom])=>`<div class="pref-field">
    <label for="${dom}">${name}</label><div class="pref-line"><input id="${dom}" type="text" spellcheck="false" data-setting="${key}">
    <button class="btn" onclick="pickSettingFolder('${dom}','选择${name}')">选择</button>
    <button class="btn" data-reveal="${key}">打开</button></div></div>`).join("");
  function note(text,bad=false,slot="preferenceNotice"){
    const box=id(slot);box.hidden=!text;box.textContent=text;
    box.classList.toggle("is-error",bad);
  }
  function fileNotice(data,msg,slot){
    note(msg+"　"+data.path,false,slot);
    const btn=document.createElement("button");
    btn.type="button";btn.className="btn sm";btn.textContent="在资源管理器中显示";
    btn.onclick=()=>revealPath(data.path);id(slot).append(" ",btn);
  }
  function sync(force=false){
    const s=STATE.settings;
    if(!s.theme_mode || saving && !force)return;
    for(const box of document.querySelectorAll("#prefPanels [data-setting]")){
      if((!force && document.activeElement===box) || (proxyDraft && box.dataset.setting==="network_mode"))continue;
      const value=s[box.dataset.setting];
      if(box.type==="checkbox")box.checked=value==="true";
      else box.value=value??"";
    }
    id("scaleText").textContent=s.font_scale+"%";
    if(!proxyDraft&&(force||document.activeElement!==id("proxyValue"))){
      id("proxyValue").value=s.network_proxy_url||"";
      id("manualProxy").hidden=s.network_mode!=="manual";
    }
  }
  async function persist(updates){
    saving++;
    if(id("preferenceState"))id("preferenceState").textContent="正在保存…";
    const next=sequence.then(()=>api("/api/settings",{method:"PUT",body:JSON.stringify({updates})}));
    sequence=next.catch(()=>{});
    try{
      const r=await next;
      if("network_mode" in updates)proxyDraft=false;
      STATE.settings=r.settings;
      FleetUI.applyAppearance(STATE.settings);
      if(id("preferenceState"))id("preferenceState").textContent="✓ 已保存";
      note("");
      if(folders.some(([key])=>key in updates) && document.querySelector("#panelWorkspace.show"))loadWorkspaceTree();
      if("quota_reference_port" in updates || "browser_usage_enabled" in updates)await FleetUI.refreshQuotaView();
      if(Object.keys(updates).some(k=>k.startsWith("browser_")))discover().catch(e=>note(e.message,true));
    }catch(e){
      note(e.message,true);
      if(id("preferenceState"))id("preferenceState").textContent="保存失败";
      throw e;
    }finally{
      saving--;
      if(!saving)sync(true);
    }
  }
  function act(selector,fn,slot="preferenceNotice"){
    const node=typeof selector==="string"?document.querySelector(selector):selector;
    node.addEventListener("click",async()=>{
      node.disabled=true;
      try{await fn(node);}
      catch(e){note(e.message,true,slot);}
      finally{node.disabled=false;}
    });
  }
  let startupBusy=false;
  async function startup(){
    if(startupBusy)return;
    startupBusy=true;
    id("desktopAutostart").disabled=true;
    id("startupReport").textContent="正在读取 Windows 计划任务…";
    try{
      const current=await read("autostart");
      id("desktopAutostart").checked=!!current.enabled;
      id("desktopAutostart").disabled=!current.available;
      id("startupReport").textContent=current.note||"当前 Windows 用户 · 独立桌面任务";
    }catch(e){id("startupReport").textContent=e.message;}
    finally{
      startupBusy=false;
      id("refreshStartup").hidden=!id("desktopAutostart").disabled;
    }
  }
  act("#refreshStartup",startup);
  id("desktopAutostart").onchange=async e=>{
    const node=e.target;
    node.disabled=true;
    try{
      const r=await post("autostart",{enabled:node.checked});
      node.checked=!!r.enabled;
      id("startupReport").textContent=r.enabled?"已确认登录自启":"已确认关闭自启";
      node.disabled=false;
    }catch(err){note(err.message,true);await startup();}
  };
  id("prefPanels").addEventListener("change",async e=>{
    const box=e.target,key=box.dataset.setting;
    if(!key)return;
    if(!box.checkValidity() || box.type==="number" && box.value===""){
      note("请填写允许范围内的数值。",true);box.reportValidity();sync(true);return;
    }
    if(key==="network_mode" && box.value==="manual"){
      proxyDraft=true;
      id("manualProxy").hidden=false;id("proxyValue").focus();
      note("填写地址后点击“应用代理”。保存前仍使用上次的代理模式。");return;
    }
    const changes={[key]:box.type==="checkbox"?String(box.checked):box.value.trim()};
    if(key==="quota_reference_port"){
      changes.quota_reference_history="";
      changes.quota_reference_account_ids=box.value ? STATE.accounts.filter(a=>a.enabled).map(a=>a.id).join(",") : "";
    }
    if(key==="task_delay_min_sec" || key==="task_delay_max_sec"){
      changes.task_delay_min_sec=field("task_delay_min_sec").value;
      changes.task_delay_max_sec=field("task_delay_max_sec").value;
    }
    try{await persist(changes);}
    catch{sync(true);}
  });
  field("font_scale").oninput=e=>{id("scaleText").textContent=e.target.value+"%";};
  id("proxyValue").oninput=()=>{proxyDraft=true;};
  act("#discardProxy",async()=>{
    proxyDraft=false;sync(true);note("");
  });
  act("#applyProxy",async()=>{
    await persist({network_mode:"manual",network_proxy_url:id("proxyValue").value.trim()});
  });
  act("#checkEdge",async()=>{
    id("checkEdgeStatus").textContent="正在打开独立检查窗口…";
    try{
      const state=await post("webview-test");
      id("checkEdgeStatus").textContent=state.ready?"已启动 WebView2，请在检查窗口查看访问结果。":"正在等待浏览器启动。";
    }catch(error){
      id("checkEdgeStatus").textContent=error.message;
    }
  });
  act("#checkNetwork",async button=>{
    if(!id("manualProxy").hidden){
      await persist({network_mode:"manual",network_proxy_url:id("proxyValue").value.trim()});
    }
    await testFleetNetwork(button,"prefsReport");
  });
  let browserRequest=null;
  async function discover(){
    if (browserRequest) return browserRequest;
    browserRequest=read("browser-discovery").then(data=>{
      const anyConnected=data.browsers.some(b=>b.connected);
      const guide=id("prefSyncGuide");
      if(guide)guide.textContent=browserSyncGuide(data);
      const stamp=id("prefSyncChecked");
      if(stamp)stamp.textContent="状态更新于 "+new Date().toLocaleTimeString("zh-CN",{hour12:false});
      const cards=data.browsers.map(b=>{
        const last=browserSyncTime(b.last_seen);
        const badge=b.connected?"ok":b.last_seen||!anyConnected?"warn":"";
        return `<article data-browser-kind="${h(b.browser_kind)}">
          <div class="block-head"><strong>${b.browser_kind==="edge"?"Microsoft Edge":"Google Chrome"}</strong><span class="health ${badge}">${browserSyncStatus(b,anyConnected)}</span></div>
          <p>${b.profiles.length} 个浏览器配置 · ${b.connected_profiles} 个连接 · ${b.detected_count} 个账号槽位</p>
          <p class="hint">${last?"最近同步　"+h(last):"尚未收到此浏览器的同步结果"}</p>
          <details><summary>查看配置与安装路径</summary><p class="hint mono">${h(b.executable||"未检测到程序")}</p>
          ${b.profiles.map(p=>`<p class="hint">${h(p.name)} · ${h(p.directory)}　${h(p.email||"")}</p>`).join("")||"<p>未读取到可用配置</p>"}</details>
        </article>`;
      }).join("");
      refreshBrowserCards(id("prefBrowsers"),cards);
      STATE.discovery=data;
      return data;
    }).finally(()=>{browserRequest=null;});
    return browserRequest;
  }
  act("#prefExtension",async()=>{const data=await discover();await revealPath(data.extension_dir);});
  act('[data-pref-action="discover"]',async()=>{await Promise.all([discover(),refreshAll()]);});
  function checkBrowserPane(){
    if(document.hidden || section!=="browser" || !id("panelSettings").classList.contains("show"))return;
    discover().catch(e=>{
      const stamp=id("prefSyncChecked");
      if(stamp)stamp.textContent="状态更新失败，"+e.message;
    });
  }
  setInterval(checkBrowserPane,10000);
  window.addEventListener("focus",checkBrowserPane);
  document.addEventListener("visibilitychange",checkBrowserPane);
  for(let p=8765;p<=8775;p++){
    if(FleetQuotaSource.validPort(p))id("quotaReferencePort").add(new Option("127.0.0.1:"+p,String(p)));
  }
  const password=()=>{
    const p=id("vaultPassword").value;
    if(p.length<10||p.length>256)throw Error("请使用 10 至 256 位的迁移口令。");
    return p;
  };
  function invalidate(){preview="";id("vaultCommit").hidden=true;}
  id("vaultPassword").oninput=invalidate;
  act("#vaultExport",async()=>{
    invalidate();
    const r=await post("vault/export",{passphrase:password()});
    id("vaultPassword").value="";
    fileNotice(r,`已导出 ${r.accounts} 个账号和 ${r.notebooks} 条笔记本记录。`,"vaultReport");
  },"vaultReport");
  id("chooseVault").onclick=()=>id("vaultFile").click();
  id("vaultFile").onchange=e=>{
    invalidate();note("",false,"vaultReport");
    id("fileChosen").textContent=e.target.files[0]?.name||"";
    id("vaultPreview").hidden=!e.target.files[0];
  };
  async function sendVault(apply){
    const file=id("vaultFile").files[0];
    if(!file || file.size>16*1024*1024)throw Error("请选择不超过 16 MiB 的迁移包。");
    const form=new FormData();
    form.set("file",file);form.set("passphrase",password());
    if(apply){
      if(!preview)throw Error("请重新预览");
      form.set("preview_id",preview);
      form.set("apply_prefs",String(id("applyPrefs").checked));
    }
    const r=await api("/api/system/vault/import",{method:"POST",body:form});
    if(apply && r.applied){
      invalidate();
      id("vaultPassword").value="";id("vaultFile").value="";id("fileChosen").textContent="";
      id("vaultPreview").hidden=true;
      note(`已合并 ${r.new_accounts.length} 个账号、${r.new_notebooks} 条清单和 ${r.preferences_applied} 项偏好。新增账号请在账号页授权。`,false,"vaultReport");
      await refreshAll();return;
    }
    preview=r.preview_id;
    const prefs=Object.entries(r.preference_diff);
    note(`新增 ${r.new_accounts.length} 个账号、${r.new_notebooks} 条笔记本记录。保留已有 ${r.matched_accounts} 个账号和 ${r.matched_notebooks} 条清单。`,false,"vaultReport");
    const rows=r.new_accounts.map(h).concat(prefs.map(([k,v])=>h(k)+"　"+h(v.old)+" → "+h(v.new)));
    if(rows.length)id("vaultReport").insertAdjacentHTML("beforeend",`<div class="pref-diff">${rows.map(x=>"<div>"+x+"</div>").join("")}</div>`);
    id("vaultCommit").hidden=false;id("applyPrefs").checked=false;
    id("applyPrefs").disabled=!prefs.length;
  }
  act("#vaultPreview",async()=>{invalidate();await sendVault(false);},"vaultReport");
  act("#mergeVault",()=>sendVault(true),"vaultReport");
  for(const b of document.querySelectorAll("[data-reveal]")){
    act(b,async()=>{const path=STATE.settings[b.dataset.reveal];if(!path)throw Error("请先设置目录");await revealPath(path);});
  }
  const tables={accounts:"账号",quota_snapshots:"额度快照",topics:"主题",notebooks:"笔记本",tasks:"任务",artifacts:"产物",
      app_settings:"系统配置",cloud_bridge_jobs:"传输作业",cloud_bridge_items:"传输条目",colab_jobs:"Colab 作业",studio_batches:"协作批次",browser_bridges:"浏览器连接"};
  async function storage(){
    const r=await read("storage");
    const ok=r.quick_check&&r.foreign_keys_ok;
    id("storageHealth").innerHTML=`<div class="pref-stats"><b class="health ${ok?"ok":"warn"}">${ok?"完整性与外键检查通过":"请核对数据库"}</b>
      <span>数据库 ${fmtBytes(r.bytes)}</span><span>WAL ${fmtBytes(r.wal_bytes)}</span></div>
      <p class="hint mono">${h(r.database)}</p>${r.restore_message?"<p>"+h(r.restore_message)+"</p>":""}
      <details><summary>${Object.keys(r.tables).length} 张表的记录数</summary><div class="row-counts">${Object.entries(r.tables).map(([k,n])=>`<div><span>${h(tables[k]||k)}</span><b>${n}</b></div>`).join("")}</div></details>`;
    const select=id("backupChoice");
    select.innerHTML=r.backups.map(b=>`<option value="${h(b.name)}">${h(b.created_at.replace("T"," "))} · ${fmtBytes(b.bytes)}</option>`).join("")||'<option>暂无本机备份</option>';
    select.disabled=!r.backups.length||r.pending_restore;
    id("previewRestore").disabled=select.disabled;
    id("restoreDiff").hidden=true;
    id("cancelRestore").hidden=!r.pending_restore;
  }
  act('[data-pref-action="storage"]',storage);
  act("#backupDb",async()=>{
    const r=await post("backup");
    await storage();
    fileNotice(r,"备份已校验，大小 "+fmtBytes(r.bytes),"storageResult");
  },"storageResult");
  act("#exportDiagnostics",async()=>{
    const r=await post("diagnostics/export");
    fileNotice(r,"已打包去敏日志与数据库摘要。","storageResult");
  },"storageResult");
  id("backupChoice").onchange=()=>{id("restoreDiff").hidden=true;};
  act("#previewRestore",async()=>{
    const name=id("backupChoice").value;
    const r=await post("restore",{name});
    const d=id("restoreDiff");
    d.hidden=false;
    d.innerHTML=`<p>备份中有 ${r.counts.accounts} 个账号、${r.counts.notebooks} 条笔记本记录和 ${r.counts.tasks} 条任务。下次启动时将切换到独立副本。原库保留，未完成的派发不会重放。</p>
      <button class="btn" id="commitRestore">确认下次启动切换至副本</button>`;
    act("#commitRestore",async()=>{
      await post("restore",{name,checksum:r.sha256});await storage();
      note("已安排恢复，可在退出前撤销。下次启动生效。",false,"storageResult");
    },"storageResult");
  },"storageResult");
  act("#cancelRestore",async()=>{await post("restore",{},"DELETE");await storage();note("已撤销恢复。",false,"storageResult");},"storageResult");
  async function logs(){
    if(logsPaused||section!=="storage"||!document.querySelector("#panelSettings.show"))return;
    const r=await read("logs");
    const box=id("liveLog");
    if(logsPaused)return;
    const old=box.scrollTop;
    box.innerHTML=r.events.slice(0,65).map(e=>`<div><time>${h(e.time.slice(11))}</time> <span>${h(e.operation)}</span><b>${e.status} · ${e.ms} ms</b></div>`).join("")||"开启工作区后显示操作记录。";
    box.scrollTop=old;
  }
  id("pauseLogs").onclick=()=>{
    logsPaused=!logsPaused;id("pauseLogs").textContent=logsPaused?"继续更新":"暂停更新";
    if(!logsPaused)logs().catch(e=>note(e.message,true));
  };
  setInterval(()=>{if(!document.hidden)logs().catch(e=>note(e.message,true));},5500);
  function leaveVault(){
    focusVault=false;invalidate();
    id("vaultPassword").value="";id("vaultFile").value="";id("fileChosen").textContent="";
    id("vaultPreview").hidden=true;id("applyPrefs").checked=false;
    note("",false,"vaultReport");
  }
  async function select(group){
    if(group!=="browser")leaveVault();
    section=group;
    note("");
    document.querySelectorAll("[data-pane]").forEach(p=>p.hidden=p.dataset.pane!==group);
    document.querySelectorAll("[data-pref]").forEach(button=>{
      button.classList.toggle("active",button.dataset.pref===group);
      button.setAttribute("aria-pressed",String(button.dataset.pref===group));
    });
    if(group==="basic")await startup();
    if(group==="browser"){
      if(focusVault){
        focusVault=false;
        id("vaultBox").scrollIntoView({block:"center"});id("vaultPassword").focus();
      }
      await discover();
    }
    if(group==="storage")await Promise.all([storage(),logs()]);
  }
  for(const b of document.querySelectorAll("[data-pref]"))act(b,()=>select(b.dataset.pref));
  async function open(){
    try{
      const r=await api("/api/settings");
      STATE.settings=r.settings;
      sync();
      await select(section);
    }catch(e){note(e.message,true);}
  }
  function openVault(){
    section="browser";focusVault=true;
    switchTab("panelSettings");
  }
  return {open,sync,persist,openVault,leaveVault};
})();
