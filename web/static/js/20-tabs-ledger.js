/* ================= Existing Tabs Rendering & Actions ================= */
function renderTopics(){
  const tb = $("#topicsBody");
  const selDrive = $("#driveTargetTopic");
  if(selDrive){
    const prev = selDrive.value;
    selDrive.innerHTML = STATE.topics.length
      ? STATE.topics.map(t => `<option value="${t.id}">导入目标主题: ${esc(t.name)}</option>`).join("")
      : '<option value="">请先在「主题与批量协作」新建一个主题</option>';
    if(prev) selDrive.value = prev;
  }
  const selBrTopic = $("#brAutoTopicSel");
  if(selBrTopic){
    const prevBr = selBrTopic.value;
    selBrTopic.innerHTML = ['<option value="">暂不自动导入（仅网盘同步）</option>'].concat(
      STATE.topics.map(t => `<option value="${t.id}">同步完成后自动导入主题: ${esc(t.name)}</option>`)
    ).join("");
    if(prevBr) selBrTopic.value = prevBr;
  }

  if(!STATE.topics.length){
    tb.innerHTML = '<tr><td colspan="7" class="empty">暂无学习主题 — 点击「＋ 新建学习主题」会自动在 Google Drive 创建对应目录</td></tr>';
    updateBatchBar();
    return;
  }
  tb.innerHTML = STATE.topics.map(t => {
    const chk = STATE.selectedTopics.has(t.id) ? "checked" : "";
    const sharedTxt = (t.shared_emails || []).length ? esc(t.shared_emails.join(", ")) : '<span class="hint">未共享</span>';
    const nbLinks = (t.notebooks || []).map(nb => `<a class="pill p-green" href="/notebooks/${nb.id}" style="text-decoration:none;margin-right:4px">📖 ${esc(nb.account_alias)}: ${nb.artifact_count || 0} Studio</a>`).join("");
    return `<tr>
      <td><input type="checkbox" ${chk} onchange="toggleTopic(${t.id}, this.checked)"></td>
      <td><b>${esc(t.name)}</b><div class="sub mono">${esc(t.drive_folder_path)}</div>${nbLinks ? `<div style="margin-top:4px">${nbLinks}</div>` : ""}</td>
      <td>${esc(t.master_alias || "自动")}</td>
      <td><span class="pill p-blue">${esc(t.coupling_mode)}</span></td>
      <td class="num">${t.source_count || 0} 源 / ${t.remote_artifact_count || t.artifact_count || 0} 产物</td>
      <td style="max-width:200px;word-break:break-all;font-size:12px">${sharedTxt}</td>
      <td class="ops">
        <button class="link" onclick="openIngestModal(${t.id})">导入链接/文本</button>
        <button class="link" onclick="shareTopicAll(${t.id})">跨号共享</button>
        <button class="link" onclick="openBatchModal(${t.id})">生成</button>
        <button class="link danger" onclick="deleteTopic(${t.id})">删除</button>
      </td>
    </tr>`;
  }).join("");
  updateBatchBar();
}

function toggleTopic(id, checked){ if(checked) STATE.selectedTopics.add(id); else STATE.selectedTopics.delete(id); updateBatchBar(); }
function toggleAllTopics(checked){ STATE.selectedTopics.clear(); if(checked) STATE.topics.forEach(t => STATE.selectedTopics.add(t.id)); renderTopics(); }
function clearTopicSelection(){ STATE.selectedTopics.clear(); $("#chkAllTopics").checked = false; renderTopics(); }
function updateBatchBar(){ const n = STATE.selectedTopics.size; $("#batchCountText").textContent = `已选择 ${n} 个主题`; $("#topicBatchBar").classList.toggle("show", n > 0); }

function renderTasks(){
  const tb = $("#tasksBody");
  const hasActive = (STATE.tasks || []).some(t => ["pending","waiting_quota","running","deferred_later"].includes(t.status));
  const liveHint = $("#taskQueueLiveHint");
  if(liveHint){
    liveHint.textContent = hasActive ? "存在未完成任务，每 5 秒刷新进度" : "本机按账号排队，已受理的任务在云端生成";
  }
  if(hasActive && !window._mainTaskPollTimer){
    window._mainTaskPollTimer = setInterval(() => {
      if($("#panelTasks") && $("#panelTasks").classList.contains("show")) loadTasks();
    }, 5000);
  }else if(!hasActive && window._mainTaskPollTimer){
    clearInterval(window._mainTaskPollTimer);
    window._mainTaskPollTimer = null;
  }

  if(!STATE.tasks.length){
    tb.innerHTML = '<tr><td colspan="8" class="empty">暂无匹配任务。可从笔记本或协作 Studio 提交任务。</td></tr>';
    return;
  }
  tb.innerHTML = STATE.tasks.map(t => {
    const costTxt = `${t.est_cost_pct != null ? Number(t.est_cost_pct).toFixed(2)+"%" : "—"} / ${t.actual_delta_5h_pct != null ? Number(t.actual_delta_5h_pct).toFixed(2)+"%" : "—"}`;
    const outTxt = t.error_msg
      ? `<span style="color:var(--red)">${esc(t.error_msg)}</span>`
      : esc(t.result_artifact_path || t.result_text || (t.remote_task_id ? `云端任务 ${t.remote_task_id}` : (t.scheduled_after ? "预计唤醒: " + fmtReset(t.scheduled_after) : "—")));
    const targetCell = t.topic_name
      ? `<b>${esc(t.topic_name)}</b>`
      : (t.notebook_id
          ? `<a class="link" href="/notebooks/${t.notebook_id}" onclick="event.preventDefault();openNotebookSubpage(${t.notebook_id},this.textContent)" style="padding:0;font-weight:600;text-decoration:none">${esc(t.notebook_title || ("笔记本 #" + t.notebook_id))}</a>`
          : '<b>未关联</b>');
    return `<tr>
      <td class="mono">#${t.id}</td>
      <td>${targetCell}<div class="sub mono">${esc(t.batch_id || "")}</div></td>
      <td>${esc(FleetUI.actionName(t.task_type))}</td>
      <td>${esc(t.assigned_alias || (t.preferred_alias ? "优先 "+t.preferred_alias : "自动调度"))}<div class="sub mono">${esc(({notebooklm_py:"NotebookLM",native_observation:"原生工作区",official_api:"官方 API"})[t.channel_used]||t.channel_used||"")}</div></td>
      <td class="num mono">${costTxt}</td>
      <td>${taskPill(t.status)}</td>
      <td style="max-width:280px;word-break:break-all;font-size:12px">${outTxt}</td>
      <td class="ops">
        ${!t.batch_id?.startsWith("ST-") && ["failed","canceled"].includes(t.status) ? `<button class="link" onclick="retryTask(${t.id})">重试</button>` : ""}
        ${["pending","waiting_quota"].includes(t.status) ? `<button class="link danger" onclick="cancelTask(${t.id})">取消</button>` : ""}
      </td>
    </tr>`;
  }).join("");
}

function setTaskQuickStatus(st){
  const sel = $("#taskStatusFilter");
  if(sel) sel.value = st;
  document.querySelectorAll("#taskQuickPills .fpill").forEach(b => b.classList.toggle("active", b.dataset.st === st));
  loadTasks();
}
function onTaskStatusSelectChange(){
  const st = $("#taskStatusFilter") ? $("#taskStatusFilter").value : "all";
  document.querySelectorAll("#taskQuickPills .fpill").forEach(b => b.classList.toggle("active", b.dataset.st === st));
  loadTasks();
}
async function loadTasks(){
  const st = $("#taskStatusFilter").value;
  const data = await api(`/api/tasks?status=${encodeURIComponent(st)}&limit=150`);
  STATE.tasks = data.tasks || [];
  renderTasks();
  await FleetUI.audit();
}

async function loadDrive(){
  try{
    const [inbox, lib, topicsDrive] = await Promise.all([
      api("/api/drive/inbox"),
      api(`/api/drive/library?subpath=${encodeURIComponent(STATE.libSubpath)}`),
      api("/api/drive/topics")
    ]);
    $("#hubRootLabel").textContent = (inbox.hub_root || "") + "\\01_Inbox";
    const inboxEntries = inbox.entries || [];
    $("#inboxBody").innerHTML = inboxEntries.length ? inboxEntries.map(e => `<tr>
      <td>${e.is_dir ? "" : `<input type="checkbox" ${STATE.selectedDriveFiles.has(e.path) ? "checked" : ""} onchange="toggleDriveFile(decodeURIComponent('${encodeURIComponent(e.path).replaceAll("\u0027","%27")}'), this.checked)">`}</td>
      <td style="word-break:break-all">${e.is_dir ? "📁 " : "📄 "}${esc(e.name)}</td>
      <td class="num">${fmtBytes(e.size_bytes)}</td>
      <td class="mono">${esc(e.modified_at)}</td>
    </tr>`).join("") : '<tr><td colspan="4" class="empty">01_Inbox 暂无文件</td></tr>';

    $("#libSubpathLabel").textContent = "/" + (lib.subpath || "");
    const libEntries = lib.entries || [];
    $("#libraryBody").innerHTML = libEntries.length ? libEntries.map(e => `<tr>
      <td>${e.is_dir ? "" : `<input type="checkbox" ${STATE.selectedDriveFiles.has(e.path) ? "checked" : ""} onchange="toggleDriveFile(decodeURIComponent('${encodeURIComponent(e.path).replaceAll("\u0027","%27")}'), this.checked)">`}</td>
      <td style="word-break:break-all">${e.is_dir ? `<button class="link" onclick="navLibrary(decodeURIComponent('${encodeURIComponent(e.relative_path).replaceAll("\u0027","%27")}'))">📁 ${esc(e.name)}</button>` : "📄 " + esc(e.name)}</td>
      <td class="num">${fmtBytes(e.size_bytes)}</td>
    </tr>`).join("") : '<tr><td colspan="3" class="empty">目录为空或云盘未挂载</td></tr>';

    const arts = topicsDrive.recent_artifacts || [];
    $("#artifactsBody").innerHTML = arts.length ? arts.map(r => `<tr>
      <td><b>${esc(r.topic_name || "—")}</b></td>
      <td class="mono">${esc(r.kind)}</td>
      <td>${esc(r.title)}</td>
      <td>${esc(r.account_alias || "—")}</td>
      <td class="mono" style="max-width:300px;word-break:break-all">${esc(r.local_drive_path || "—")}</td>
      <td class="mono">${esc(r.created_at)}</td>
    </tr>`).join("") : '<tr><td colspan="6" class="empty">尚无产物归档记录</td></tr>';
  }catch(e){ toast("加载云盘失败: " + e.message, true); }
}
function toggleDriveFile(path, checked){ if(checked) STATE.selectedDriveFiles.add(path); else STATE.selectedDriveFiles.delete(path); }
function navLibrary(sub){ STATE.libSubpath = sub; loadDrive(); }
function navLibraryUp(){ if(!STATE.libSubpath) return; const parts = STATE.libSubpath.split(/[\\/]+/).filter(Boolean); parts.pop(); STATE.libSubpath = parts.join("/"); loadDrive(); }

function renderLedgerAndSettings(){
  const table=$("#ledgerBody");
  const expanded=new Set(Array.from(table.querySelectorAll("details[open]"),n=>n.closest("[data-acct]")?.dataset.acct));
  const html=STATE.accounts.map(a => `<tr data-acct="${a.id}">
    <td class="ledger-person"><strong>${esc(a.alias)}</strong> ${a.is_hub_master?'<span class="pill p-green">主盘</span>':""}
      <span>${esc(a.email)}</span><small>${esc(a.preferred_browser||a.source_browser)} ${a.authuser_slot==null?"":" · #"+a.authuser_slot}</small></td>
    <td data-tier>${FleetChannels.level(a)}</td>
    <td class="ch-cell" data-cell="ch1">${FleetChannels.badges(a,"ch1")}</td>
    <td class="ch-cell" data-cell="ch2">${FleetChannels.badges(a,"ch2")}</td>
    <td class="ch-meta"><details${expanded.has(String(a.id))?" open":""}><summary>账号详情</summary>
      <p>上限（本 / 源）　${a.tier_verified_at||a.nlm_auth_status==="ok"?[a.notebook_limit??"—",a.source_limit??"—"].join(" / "):"待本机核验"}</p>
      <p>到期提醒　${daysLeftBadge(a.expire_date)}</p>
      <p>CDP 端口　${a.cdp_port||"—"}</p><p>${esc(a.note||"无备注")}</p></details></td>
    <td class="ch-ops">
      <button class="link" onclick="FleetUI.account(${a.id})">用量与授权</button><br>
      <button class="link" onclick="openAccountModal(${a.id})">编辑</button>
      <button class="link danger" onclick="deleteAccount(${a.id})">删除</button>
    </td>
  </tr>`).join("") || '<tr><td colspan="6" class="empty">尚未登记账号。可连接浏览器，或导入本机授权配置。</td></tr>';
  if(table._accountsView!==html){table.innerHTML=html;table._accountsView=html;}
  FleetChannels.paint();
}

async function pollOne(id){
  toast("正在查询实时 5h 与周额度…");
  try{ const r = await api(`/api/accounts/${id}/poll-quota`, {method:"POST"}); toast(`${r.alias}: ${r.nlm_auth_status !== "ok" ? "授权待核验" : r.five_hour_remaining_pct == null ? "尚未取得 5 小时余量" : "5 小时剩余 " + Number(r.five_hour_remaining_pct).toFixed(1) + "%"}`); await refreshAll(); }
  catch(e){ toast(e.message, true); }
}
async function pollAll(){
  toast("正在轮询全部在线账号额度…");
  try{ await api("/api/accounts/poll-all", {method:"POST"}); await refreshAll(); toast("全池额度已刷新"); }
  catch(e){ toast(e.message, true); }
}
function openCh2LoginModal(id){
  const a=STATE.accounts.find(row=>row.id===id);
  if(!a?.enabled)return;
  showModal(`<div class="desktop-login">
    <h3>CH2 · 独立登录</h3>
    <p>请本人登录 <b class="mono">${esc(a.email)}</b>。每个账号使用单独的 D 盘配置。</p>
    <p class="hint">登录仅在 Google 浏览器窗口中完成。不会复制日常浏览器的会话，CH1 授权保持独立。</p>
    <div class="ch-row"><button id="loginEdgeNow" class="btn primary">使用 Edge 登录</button>
      <button id="loginChromeNow" class="btn">使用 Chrome 登录</button></div>
    <p class="pref-note" role="status" id="loginProgress">正在核对本机登录状态…</p>
    <div class="modal-actions">
      <button class="btn" id="finishLogin">关闭</button>
      <button class="btn" id="recheckCh2">复测桌面额度</button>
      <button class="btn primary" id="nextCh2" hidden>下一个账号</button>
    </div>
  </div>`);
  const box=$("#loginProgress"), buttons=[$("#loginEdgeNow"),$("#loginChromeNow")];
  const endpoint=`/api/accounts/${id}/desktop-login`;
  const setBusy=value=>{for(const button of buttons)button.disabled=value;};
  const announce=(text,bad=false)=>{box.textContent=text;box.classList.toggle("is-error",bad);};
  let current=0;
  async function update(method="GET",browser="edge"){
    if(!box.isConnected)return;
    const token=++current;
    clearTimeout(window._ch2PollTimer);
    setBusy(true);
    if(method==="POST")announce("正在打开 D 盘独立登录窗口…");
    try{
      const r=await api(endpoint,method==="POST"?{method,body:JSON.stringify({browser})}:{});
      if(!box.isConnected||token!==current)return;
      const pending=r.state==="waiting"||r.state==="checking";
      announce(r.message,r.state==="error");
      setBusy(pending);
      $("#recheckCh2").disabled=pending;
      if(pending){
        window._ch2PollTimer=setTimeout(()=>update(),3500);
      }else if(r.state==="ready"){
        await refreshAll();
        if(!box.isConnected)return;
        const next=STATE.accounts.some(b=>b.enabled&&b.id!==id&&b.nlm_auth_status!=="ok");
        $("#nextCh2").hidden=!next;
        $("#nextCh2").onclick=()=>{closeModal();FleetChannels.next("ch2");};
      }
    }catch(e){
      if(!box.isConnected||token!==current)return;
      setBusy(false);announce("登录检查失败，"+e.message,true);
    }
  }
  buttons[0].onclick=()=>update("POST","edge");
  buttons[1].onclick=()=>update("POST","chrome");
  $("#finishLogin").onclick=()=>closeModal();
  $("#recheckCh2").onclick=async()=>{
    const button=$("#recheckCh2");
    button.disabled=true;announce("正在复测本机账号…");
    try {
      const r=await api(`/api/accounts/${id}/poll-quota`,{method:"POST"});
      if(box.isConnected)announce(r.nlm_auth_status==="ok"?"本机账号与额度核验通过。":"请先在 D 盘独立窗口中登录此账号。",r.nlm_auth_status!=="ok");
      await refreshAll();
    }catch(e){if(box.isConnected)announce(e.message,true);}
    finally{button.disabled=false;}
  };
  void update();
}

function _renderCh2FallbackBox(r, label){
  const box = $("#ch2ManualCmdBox");
  if(!box) return;
  box.style.display = "block";
  const dlUrl = r.script_download_url || `/api/accounts/${r.id || 1}/login-script.cmd`;
  box.innerHTML = `<div class="hint" style="margin-bottom:6px;color:var(--ink)">
      <b>请在您的 Windows 桌面执行以下任一步骤（窗口将真正在桌面弹出）：</b>
    </div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:6px">
      <a class="btn primary sm" href="${esc(dlUrl)}" download style="text-decoration:none">📥 下载 login_${esc(r.alias || "account")}.cmd 并双击运行</a>
      <span class="hint">或在 Win+R / CMD 中粘贴下方命令：</span>
    </div>
    <div style="display:flex;gap:6px;align-items:center">
      <input type="text" class="mono" readonly value="${esc(r.manual_cmd || "")}" style="flex:1;padding:5px 8px;border:1px solid var(--line);border-radius:6px;background:#fff;font-size:11.5px" onclick="this.select()">
      <button class="btn sm" type="button" onclick="copyTextValue(decodeURIComponent('${encodeURIComponent(r.manual_cmd || "").replaceAll("\u0027","%27")}'))">📋 复制命令</button>
    </div>`;
}
async function copyTextValue(txt){
  try{
    await navigator.clipboard.writeText(txt);
    toast("已复制到剪贴板，可直接粘贴到 Windows CMD 运行");
  }catch(_){ toast("请手动全选文本框内容复制", true); }
}
function _startCh2CdpPoller(id, usedLabel){
  if(window._ch2PollTimer){ clearInterval(window._ch2PollTimer); window._ch2PollTimer = null; }
  const st = $("#ch2LoginStatus");
  let busy = false;
  window._ch2PollTimer = setInterval(async () => {
    if(busy) return;
    busy = true;
    try{
      const res = await api(`/api/accounts/${id}/capture-cdp?silent=true`, {method: "POST"});
      if(res.ok){
        clearInterval(window._ch2PollTimer);
        window._ch2PollTimer = null;
        await refreshAll();
        const q = res.quota || {};
        closeModal();
        toast(`🎉 ${usedLabel} 同步成功！5h剩余 ${q.five_hour_remaining_pct != null ? Number(q.five_hour_remaining_pct).toFixed(1) + "%" : "OK"}`);
      }else if(res.waiting === false){
        clearInterval(window._ch2PollTimer);
        window._ch2PollTimer = null;
        const errTxt = (res.quota && res.quota.error_msg) || res.detail || "捕获到会话但测额失败，请确认登录的是对应邮箱账号";
        if(st){ st.style.color = "var(--red)"; st.textContent = "❌ " + errTxt; }
        toast(errTxt, true);
      }
    }catch(_){
      // Waiting for browser / CMD script to come online on CDP port.
    }finally{
      busy = false;
    }
  }, 2500);
}
async function launchCh2Browser(id, browser="chrome"){
  if(window._ch2PollTimer){ clearInterval(window._ch2PollTimer); window._ch2PollTimer = null; }
  const acct = STATE.accounts.find(x => x.id === id) || { email: "", cdp_port: 9222 };
  const label = browser === "edge" ? "Edge" : "Chrome";
  const st = $("#ch2LoginStatus");
  if(st){ st.style.color = "var(--accent)"; st.textContent = `⏳ 正在检测桌面环境并启动专属 ${label} (:${acct.cdp_port || 9222})…`; }
  try{
    const r = await api(`/api/accounts/${id}/open-browser`, {
      method: "POST",
      body: JSON.stringify({url: "https://notebook.google.com/", browser})
    });
    const usedLabel = r.browser === "edge" ? "Edge" : "Chrome";
    if(r.desktop_isolated && !r.already_running){
      _renderCh2FallbackBox(r, usedLabel);
      if(st){ st.style.color = "var(--amber)"; st.textContent = "⚠️ " + (r.message || "当前为隔离桌面环境，请下载并双击 CMD 脚本在真实桌面打开登录窗口；本页正在后台自动等待同步…"); }
      toast("隔离桌面下请点击「下载 CMD 脚本」双击运行", true);
      _startCh2CdpPoller(id, usedLabel);
      return;
    }
    if(!r.cdp_ready){
      _renderCh2FallbackBox(r, usedLabel);
      if(st){ st.style.color = "var(--amber)"; st.textContent = "⚠️ " + (r.message || `未检测到 CDP 端口 :${r.cdp_port}，建议改用「下载 CMD 脚本」直接启动`); }
      toast("未检测到调试端口响应，请查看弹窗内的 CMD fallback 方案", true);
      _startCh2CdpPoller(id, usedLabel);
      return;
    }
    if(st){
      st.style.color = "var(--accent)";
      st.textContent = `⏳ 已弹出 ${usedLabel} 登录窗口 (:${r.cdp_port}) 并跳转到 Google 登录页，请登录 ${acct.email || "目标账号"} 进入主页；每 2.5 秒自动检测同步…`;
    }
    toast(`已打开专属 ${usedLabel} 窗口，登录后将自动同步持久 Cookie`);
    _startCh2CdpPoller(id, usedLabel);
  }catch(e){
    if(st){ st.style.color = "var(--red)"; st.textContent = "❌ " + e.message; }
    toast(e.message, true);
  }
}
async function launchCh2CmdLogin(id, browser="chrome"){
  if(!$("#ch2LoginStatus")) openCh2LoginModal(id);
  const st = $("#ch2LoginStatus");
  if(st){ st.style.color = "var(--accent)"; st.textContent = "⏳ 正在准备 CMD 交互式登录终端…"; }
  try{
    const r = await api(`/api/accounts/${id}/launch-cmd-login`, {
      method: "POST",
      body: JSON.stringify({url: "https://notebook.google.com/", browser})
    });
    const usedLabel = r.browser === "edge" ? "Edge" : "Chrome";
    _renderCh2FallbackBox(r, usedLabel);
    if(r.launched){
      if(st){ st.style.color = "var(--accent)"; st.textContent = "✅ 已打开桌面 CMD 登录终端！在弹出浏览器完成 Google 登录后，回 CMD 按任意键或等待本页自动完成同步。"; }
      toast("已启动 CMD 登录终端");
    }else{
      if(st){ st.style.color = "var(--amber)"; st.textContent = "⚠️ " + (r.message || "隔离桌面下请点击上方按钮下载 .cmd 文件并双击运行；本页会自动监听同步结果。"); }
      toast("请点击弹窗内「下载 .cmd 并双击运行」", true);
    }
    _startCh2CdpPoller(id, usedLabel);
  }catch(e){
    if(st){ st.style.color = "var(--red)"; st.textContent = "❌ " + e.message; }
    toast(e.message, true);
  }
}
async function refreshSession(id, btn=null){
  const prevText = btn ? btn.textContent : "";
  if(btn){ btn.disabled = true; btn.textContent = "续期中…"; }
  try{
    const r = await api(`/api/accounts/${id}/refresh-session`, {method: "POST"});
    if(r.ok){
      await refreshAll();
      toast(`♻️ 无感续期成功 (${r.source || "profile"})，会话状态保持活跃`);
    }else{
      toast(r.detail || "未能无感续期，请点击「一键登录会话」重新登录一次", true);
    }
  }catch(e){ toast(e.message, true); }
  finally{
    if(btn){ btn.disabled = false; btn.textContent = prevText; }
  }
}
async function captureCdpSession(id){
  const st = $("#ch2LoginStatus");
  const btn = $("#btnCaptureCdp");
  if(btn){ btn.disabled = true; btn.textContent = "同步并测额中…"; }
  if(st){ st.style.color = "var(--muted)"; st.textContent = "⏳ 正在从专属 Chrome 读取认证 Cookie 并实时测算 5h/周额度…"; }
  try{
    const r = await api(`/api/accounts/${id}/capture-cdp`, {method:"POST"});
    await refreshAll();
    if(r.ok){
      const q = r.quota || {};
      closeModal();
      toast(`🎉 Ch2 会话同步成功！5h剩余 ${q.five_hour_remaining_pct != null ? Number(q.five_hour_remaining_pct).toFixed(1) + "%" : "OK"}`);
    }else{
      const errTxt = (r.quota && r.quota.error_msg) || "Cookie 已写入但测额返回未认证，请确认浏览器已进入 NotebookLM 笔记本主页";
      if(st){ st.style.color = "var(--red)"; st.textContent = "❌ " + errTxt; }
      toast(errTxt, true);
    }
  }catch(e){
    if(st){ st.style.color = "var(--red)"; st.textContent = "❌ " + e.message; }
    toast(e.message, true);
  }finally{
    if(btn){ btn.disabled = false; btn.textContent = "⚡ ② 我已进入主页，一键同步会话并测额"; }
  }
}
async function submitRawCookies(id){
  const rawInput = ($("#ch2RawCookieInput") && $("#ch2RawCookieInput").value || "").trim();
  if(!rawInput) return toast("请先粘贴 Copy as cURL 或 Cookie 字符串", true);
  const st = $("#ch2LoginStatus");
  const btn = $("#btnImportRawCookie");
  if(btn){ btn.disabled = true; btn.textContent = "解析验证中…"; }
  if(st){ st.style.color = "var(--muted)"; st.textContent = "⏳ 正在解析 Cookie、写入隔离档案并实时测额…"; }
  try{
    const r = await api(`/api/accounts/${id}/import-cookies-raw`, {method:"POST", body:JSON.stringify({raw_input: rawInput})});
    await refreshAll();
    if(r.ok){
      const q = r.quota || {};
      closeModal();
      toast(`🎉 Cookie 导入成功！5h剩余 ${q.five_hour_remaining_pct != null ? Number(q.five_hour_remaining_pct).toFixed(1) + "%" : "OK"}`);
    }else{
      const errTxt = (r.quota && r.quota.error_msg) || "Cookie 已写入但测额未通过，请重新刷新 notebook.google.com 后复制第一条请求 cURL";
      if(st){ st.style.color = "var(--red)"; st.textContent = "❌ " + errTxt; }
      toast(errTxt, true);
    }
  }catch(e){
    if(st){ st.style.color = "var(--red)"; st.textContent = "❌ " + e.message; }
    toast(e.message, true);
  }finally{
    if(btn){ btn.disabled = false; btn.textContent = "⚡ 解析导入并立即测额"; }
  }
}
async function loginNlm(id){
  try{ const r = await api(`/api/accounts/${id}/login`, {method:"POST"}); toast(r.message || "已弹出登录窗口"); }
  catch(e){ toast(e.message, true); }
}
async function importChromeCookies(id){
  toast("正在同步专属 Chrome / 本机 Cookie 并测额…");
  try{
    const r = await api(`/api/accounts/${id}/import-browser-cookies`, {method:"POST"});
    await refreshAll();
    if(r.ok){
      const q = r.quota || {};
      const fRem = q.five_hour_remaining_pct != null ? ` · 5h剩余 ${Number(q.five_hour_remaining_pct).toFixed(1)}%` : "";
      const wRem = q.weekly_remaining_pct != null ? ` · 周剩余 ${Number(q.weekly_remaining_pct).toFixed(1)}%` : "";
      toast(`🎉 Cookie 同步成功${fRem}${wRem}`);
    }else{
      toast(r.detail || "提取失败，请改用「一键登录会话」", true);
      if(r.source !== "cdp") openCh2LoginModal(id);
    }
  }catch(e){ toast(e.message, true); }
}
function oauthOfficial(id){
  const acct = STATE.accounts.find(a => a.id === id) || { id, alias: "账号#" + id, email: "" };
  const redirectUrl = `/api/accounts/${id}/oauth-redirect?t=${Date.now()}`;
  const permUrl = `${window.location.origin}/api/accounts/${id}/oauth-redirect`;
  window._lastOauthUrl = permUrl;

  // Synchronously open inside user click event so Chrome never blocks the popup.
  let win = null;
  try{ win = window.open(redirectUrl, "_blank", "noopener"); }catch(_){}

  showModal(`<h3>🔑 官方 Gemini Notebook API OAuth 授权 · ${esc(acct.alias)}</h3>
    <div class="hint" style="margin-bottom:8px">
      ${win ? "已在浏览器新标签页打开 Google 授权页，" : "浏览器未直接打开新标签页，请点击下方按钮打开：" }
      请使用账号 <b class="mono">${esc(acct.email || "")}</b> 完成同意流程。每次打开链接会创建一个新的本机回调，30 分钟内有效。Google 测试应用的 Notebook 授权可能需要在 7 天后重新确认。
    </div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin:10px 0">
      <a class="btn primary" href="${esc(redirectUrl)}" target="_blank" rel="noopener">🔗 ${win ? "重新打开" : "打开"} Google 授权页</a>
      <button class="btn" onclick="copyOauthLink()">📋 复制本机授权入口</button>
    </div>
    <div class="hint mono" id="oauthWaitMsg" style="margin-top:8px">⏳ 正在等待浏览器完成 Google 授权回调（每 2 秒自动检测）…</div>
    <div class="modal-actions">
      <button class="btn" onclick="closeModal()">关闭</button>
    </div>`);

  if(window._oauthPollTimer) clearInterval(window._oauthPollTimer);
  window._oauthPollTimer = setInterval(async () => {
    try{
      const st = await api("/api/official/status");
      const hit = (st.accounts || []).find(a => a.id === id);
      if(hit && hit.official_oauth_status === "ok"){
        clearInterval(window._oauthPollTimer);
        window._oauthPollTimer = null;
        closeModal();
        await Promise.all([refreshAll(), loadOfficialStatus()]);
        toast("🎉 官方 API OAuth 授权成功！");
      }else if(hit && hit.oauth_last_error){
        const msgEl = $("#oauthWaitMsg");
        if(msgEl){
          msgEl.style.color = "var(--red)";
          msgEl.textContent = "❌ 授权错误: " + hit.oauth_last_error;
        }
      }
    }catch(_){}
  }, 2000);
}
async function copyOauthLink(){
  if(!window._lastOauthUrl) return;
  try{
    await navigator.clipboard.writeText(window._lastOauthUrl);
    toast("已复制本机授权入口，请在同一台电脑上打开");
  }catch(e){ toast("复制失败，请直接点击绿色授权按钮", true); }
}
async function openChrome(id){
  try{
    const r = await api(`/api/accounts/${id}/open-browser`, {method:"POST", body:JSON.stringify({url:"https://notebook.google.com/", browser:"auto"})});
    const label = r.browser === "edge" ? "Edge" : "Chrome";
    if((r.desktop_isolated && !r.already_running) || !r.cdp_ready){
      openCh2LoginModal(id);
      _renderCh2FallbackBox(r, label);
      const st = $("#ch2LoginStatus");
      if(st){ st.style.color = "var(--amber)"; st.textContent = "⚠️ " + (r.message || "未能在桌面弹出浏览器，请直接下载并运行 CMD 脚本"); }
      toast("请使用弹窗内的「下载 CMD 脚本」完成登录", true);
      return;
    }
    const msg = r.already_running
      ? `已为专属 ${label} (CDP :${r.cdp_port}) 打开新窗口，请在对应浏览器登录 NotebookLM 后点击同步`
      : `已在桌面启动专属纯净 ${label} (CDP :${r.cdp_port})，请在弹出窗口登录 NotebookLM 后点击同步`;
    const st = $("#ch2LoginStatus");
    if(st){ st.style.color = "var(--accent)"; st.textContent = "✅ " + msg; }
    toast(msg);
  }catch(e){ toast(e.message, true); }
}
