/* ================= Core Data Refresh ================= */
async function refreshAll(){
  try{
    const [dash, accts, topics, tasks, diag] = await Promise.all([
      api("/api/dashboard"),
      api("/api/accounts"),
      api("/api/topics"),
      api("/api/tasks?limit=120"),
      api("/api/system/diagnostics").catch(() => null)
    ]);
    STATE.dashboard = dash;
    STATE.accounts = accts.accounts || [];
    STATE.topics = topics.topics || [];
    STATE.tasks = (tasks.tasks || []).filter(t=>$("#taskStatusFilter").value==="all" || t.status===$("#taskStatusFilter").value);
    STATE.settings = dash.settings || {};
    STATE.diagnostics = diag;
    $("#connBadge").textContent = "本地服务已连接";
    $("#connBadge").className = "save ok";
    renderDashboard();
    if(typeof FleetQuotaSource!=="undefined")void FleetUI.refreshQuotaView();
    if ($("#panelLedger").classList.contains("show")) loadBrowserDiscovery();
    renderTopics();
    renderTasks();
    renderLedgerAndSettings();
    syncLabSelectors();
  }catch(e){
    $("#connBadge").textContent = "服务连接异常";
    $("#connBadge").className = "save warn";
    toast("刷新失败: " + e.message, true);
  }
}

function renderDashboard(){
  FleetUI.draw();
}

/* ================= Official API & MCP Lab ================= */
function syncLabSelectors(){
  const sel = $("#labAccountSelect");
  if(sel){
    const prev = sel.value;
    sel.innerHTML = STATE.accounts.map(a => `<option value="${a.id}">${esc(a.alias)} (${esc(a.email)})</option>`).join("");
    if(prev) sel.value = prev;
  }
  const pidInput = $("#labProjectId");
  if(pidInput && !pidInput.value && STATE.settings.official_api_project_id){
    pidInput.value = STATE.settings.official_api_project_id;
  }
  const nbSel = $("#nbAcctFilter");
  if(nbSel){
    const prevNb = nbSel.value;
    nbSel.innerHTML = ['<option value="">全部账号</option>'].concat(
      STATE.accounts.map(a => `<option value="${a.id}">${esc(a.alias)} (${esc(a.email)})</option>`)
    ).join("");
    if(prevNb) nbSel.value = prevNb;
  }
}

function renderOfficialToolsGrid(tools){
  $("#labOfficialToolsGrid").innerHTML = (tools || []).map(t => {
    const ann = t.annotations || {};
    const ro = ann.readOnlyHint ? '<span class="pill p-blue">只读</span>' : '<span class="pill p-amber">写入</span>';
    return `<div class="tool-card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
        <b class="mono">${esc(t.name)}</b>${ro}
      </div>
      <div class="sub" style="margin-top:4px">${esc(t.description)}</div>
      <details><summary>查看 JSON Input Schema</summary><pre class="code-pre">${esc(JSON.stringify(t.inputSchema, null, 2))}</pre></details>
    </div>`;
  }).join("");
}

async function loadOfficialStatus(){
  try{
    const st = await api("/api/official/status");
    STATE.officialStatus = st;
    const sp = $("#labSecretPill");
    const smeta = st.client_secret_meta || {};
    if(st.client_secret_present){
      sp.textContent = smeta.client_id_preview ? `client_secret.json: 已就绪 (${smeta.client_id_preview})` : "client_secret.json: 已就绪";
      sp.className = "pill p-green";
    }else{
      sp.textContent = "client_secret.json: 待填密钥";
      sp.className = "pill p-amber";
    }
    const defPid = st.project_id || st.default_project_id || "";
    if(defPid && !$("#labProjectId").value) $("#labProjectId").value = defPid;
    const cidEl = $("#labOauthClientId");
    if(cidEl && !cidEl.value){
      cidEl.value = st.default_client_id || smeta.client_id || "";
    }
    if(!STATE.officialTools.length && st.last_verified_mcp_probe && Array.isArray(st.last_verified_mcp_probe.tools) && st.last_verified_mcp_probe.tools.length){
      const snap = st.last_verified_mcp_probe;
      STATE.officialTools = snap.tools;
      $("#labProbeSummary").innerHTML = `<b>已加载上次在线探测验证快照</b> (<span class="mono">${esc(snap.captured_at || "")}</span> · 协议 <span class="mono">${esc(snap.protocol_version || "")}</span> · ${snap.tool_count || snap.tools.length} 个官方工具) — 点击上方按钮可重新在线探测`;
      renderOfficialToolsGrid(STATE.officialTools);
    }
    const lm = st.local_mcp || {};
    const lmb = $("#localMcpBadge");
    lmb.textContent = lm.registered ? "已注册到 Antigravity" : "未注册";
    lmb.className = "pill " + (lm.registered ? "p-green" : "p-amber");
    $("#localMcpPath").textContent = lm.config_path || "";
    $("#localMcpTools").innerHTML = (lm.tools || []).map(t => `<span class="chip mono">${esc(t)}</span>`).join("");
  }catch(e){ toast(e.message, true); }
}

async function probeOfficialLive(){
  const btn = $("#btnProbeOfficial");
  btn.disabled = true; btn.textContent = "探测中…";
  try{
    const res = await api("/api/official/probe", {method:"POST"});
    const mcp = res.mcp || {};
    const rest = res.rest || {};
    const mp = $("#labMcpPill"), rp = $("#labRestPill");
    mp.textContent = mcp.reachable ? `Official MCP: HTTP ${mcp.status_code} (${mcp.latency_ms}ms · ${mcp.tool_count}工具)` : "Official MCP: 不可达";
    mp.className = "pill " + (mcp.reachable ? "p-green" : "p-red");
    rp.textContent = rest.reachable ? `Official REST: HTTP ${rest.status_code} (${rest.latency_ms}ms)` : "Official REST: 不可达";
    rp.className = "pill " + (rest.reachable ? "p-green" : "p-red");

    STATE.officialTools = mcp.tools || [];
    $("#labProbeSummary").innerHTML = mcp.reachable
      ? `<b>握手成功：</b> 协议版本 <span class="mono">${esc(mcp.protocol_version)}</span> · 服务端 <span class="mono">${esc(JSON.stringify(mcp.server_info))}</span> · 端点 <span class="mono">${esc(mcp.mcp_url)}</span>`
      : `<span style="color:var(--red)">探测失败: ${esc(mcp.error || rest.detail)}</span>`;

    renderOfficialToolsGrid(STATE.officialTools);
    if(mcp.reachable){
      toast(`探测完成：发现 ${STATE.officialTools.length} 个官方 MCP 工具`);
    }else{
      toast("官方 MCP 探测失败: " + (mcp.error || rest.detail || "连接超时"), true);
    }
  }catch(e){ toast("探测失败: " + e.message, true); }
  finally{ btn.disabled = false; btn.textContent = "🌐 探测官方 API & Remote MCP 连通性"; }
}

async function saveLabProjectId(){
  const pid = $("#labProjectId").value.trim();
  try{
    await api("/api/settings", {method:"PUT", body:JSON.stringify({updates:{official_api_project_id: pid, official_api_enabled: pid ? "true" : "false"}})});
    await refreshAll();
    toast("Project ID 已保存并开启官方通道路由");
  }catch(e){ toast(e.message, true); }
}
async function oauthSelectedLabAccount(){
  const id = Number($("#labAccountSelect").value);
  if(!id) return toast("请选择账号", true);
  await oauthOfficial(id);
}
async function uploadSecretFile(input){
  const f = input.files && input.files[0];
  if(!f) return;
  const fd = new FormData();
  fd.append("file", f);
  try{
    const r = await api("/api/official/upload-client-secret", {method:"POST", body:fd});
    if(r.project_id && !$("#labProjectId").value) $("#labProjectId").value = r.project_id;
    await Promise.all([loadOfficialStatus(), refreshAll()]);
    toast(`client_secret.json (${r.type}) 已保存: ${r.client_id_preview}`);
  }catch(e){ toast(e.message, true); }
}
async function saveSecretFields(){
  const secretEl = $("#labOauthClientSecret");
  const client_secret = (secretEl && secretEl.value || "").trim();
  const client_id = ($("#labOauthClientId") && $("#labOauthClientId").value || "").trim();
  const project_id = ($("#labProjectId") && $("#labProjectId").value || "").trim();
  if(!client_secret) return toast("请人工填入真实的 client_secret 密钥", true);
  try{
    const r = await api("/api/official/upload-client-secret", {
      method:"POST",
      body:JSON.stringify({client_secret, client_id, project_id})
    });
    if(secretEl) secretEl.value = "";
    if(r.project_id && !$("#labProjectId").value) $("#labProjectId").value = r.project_id;
    await Promise.all([loadOfficialStatus(), refreshAll()]);
    toast(`client_secret.json 已按当前项目配置保存: ${r.client_id_preview}`);
  }catch(e){ toast(e.message, true); }
}
async function uploadSecretText(){
  const content = $("#labSecretText").value.trim();
  if(!content) return toast("请粘贴 JSON 内容", true);
  try{
    const r = await api("/api/official/upload-client-secret", {method:"POST", body:JSON.stringify({content})});
    $("#labSecretText").value = "";
    if(r.project_id && !$("#labProjectId").value) $("#labProjectId").value = r.project_id;
    await Promise.all([loadOfficialStatus(), refreshAll()]);
    toast(`client_secret.json (${r.type}) 已校验并保存`);
  }catch(e){ toast(e.message, true); }
}

async function runFullOfficialVerify(createTest){
  const id = Number($("#labAccountSelect").value);
  const pid = $("#labProjectId").value.trim();
  if(!id) return toast("请选择账号", true);
  $("#labVerifyOutput").innerHTML = '<div class="hint" style="margin-top:8px">正在探测官方 Remote MCP、REST v1 及账号凭据状态…</div>';
  try{
    const r = await api("/api/official/rest/verify", {
      method:"POST",
      body:JSON.stringify({account_id: id, project_id: pid || null, create_test_notebook: createTest})
    });
    const rows = (r.steps || []).map(s => {
      const badge = s.status === "pass" ? '<span class="pill p-green">PASS</span>' : s.status === "warn" ? '<span class="pill p-amber">WARN</span>' : '<span class="pill p-red">FAIL</span>';
      return `<tr><td><b>${esc(s.step)}</b></td><td>${badge}</td><td class="num mono">${s.latency_ms != null ? s.latency_ms + "ms" : "—"}</td><td style="word-break:break-all">${esc(s.detail)}</td></tr>`;
    }).join("");
    $("#labVerifyOutput").innerHTML = `<div class="tablebox" style="margin-top:8px"><table style="min-width:520px"><thead><tr><th>检查项</th><th>结果</th><th class="num">耗时</th><th>详情</th></tr></thead><tbody>${rows}</tbody></table></div>`;
    toast(r.ready ? "官方 API + MCP 全部就绪！" : "已生成自检报告，请查看黄色/红色待配置项");
  }catch(e){ toast(e.message, true); }
}

async function fetchLabNotebooks(){
  const id = Number($("#labAccountSelect").value);
  const ch = $("#qaChannel").value;
  if(!id) return toast("请选择账号", true);
  try{
    const r = await api(`/api/official/notebooks?account_id=${id}&channel=${encodeURIComponent(ch)}`);
    const sel = $("#qaNotebookSelect");
    const opts = ['<option value="">-- 新建笔记本（使用下方名称）--</option>'].concat(
      (r.notebooks || []).map(nb => `<option value="${esc(nb.resource_name || nb.id)}">${esc(nb.title)} [${esc(nb.id)}]</option>`)
    );
    sel.innerHTML = opts.join("");
    toast(`已通过 ${r.channel_used} 拉取 ${(r.notebooks||[]).length} 个笔记本`);
  }catch(e){ toast(e.message, true); }
}

async function fetchLabSources(){
  const id = Number($("#labAccountSelect").value);
  const nb = $("#qaNotebookSelect").value;
  const ch = $("#qaChannel").value;
  if(!id || !nb) return toast("请先选择账号并选中一个笔记本", true);
  try{
    const r = await api(`/api/official/sources?account_id=${id}&notebook_id=${encodeURIComponent(nb)}&channel=${encodeURIComponent(ch)}`);
    const rows = (r.sources || []).map(s => `<tr><td class="mono">${esc(s.displayName || s.title || s.name)}</td><td><span class="pill p-blue">${esc(s.state || s.status || "OK")}</span></td><td class="mono">${esc(s.name || s.id)}</td></tr>`).join("");
    $("#qaResultBox").innerHTML = `<div class="tablebox"><table style="min-width:460px"><thead><tr><th>来源名称</th><th>状态</th><th>资源标识</th></tr></thead><tbody>${rows || '<tr><td colspan="3" class="empty">该笔记本暂无来源</td></tr>'}</tbody></table></div>`;
  }catch(e){ toast(e.message, true); }
}

async function submitQuickAdd(){
  const id = Number($("#labAccountSelect").value);
  const ch = $("#qaChannel").value;
  const nbId = $("#qaNotebookSelect").value;
  const newTitle = $("#qaNewNbTitle").value.trim();
  const files = Array.from(STATE.stagedFiles.keys());
  const urls = $("#qaUrls").value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
  const inlineTitle = $("#qaInlineTitle").value.trim();
  const inlineText = $("#qaInlineText").value.trim();
  const mimeType = $("#qaMimeType").value;

  if(!id) return toast("请选择账号", true);
  if(!nbId && !newTitle) return toast("请选择现有笔记本，或填写新笔记本名称", true);
  if(!files.length && !urls.length && !inlineText) return toast("请先从左侧工作区勾选文件，或输入 URL / 文本", true);

  const btn = $("#btnQuickAdd");
  btn.disabled = true; btn.textContent = "正在写入笔记本…";
  try{
    const r = await api("/api/official/quick-add", {
      method:"POST",
      body:JSON.stringify({
        account_id: id,
        notebook_id: nbId || null,
        new_notebook_title: nbId ? null : newTitle,
        channel: ch,
        file_paths: files,
        urls: urls,
        inline_title: inlineTitle || null,
        inline_text: inlineText || null,
        mime_type: mimeType
      })
    });
    const rows = (r.results || []).map(x => `<tr>
      <td>${esc(x.item)}</td>
      <td class="mono">${esc(x.channel)}</td>
      <td>${x.ok ? `<span class="pill p-green">${esc(x.state || "OK")}</span>` : '<span class="pill p-red">失败</span>'}</td>
      <td class="mono" style="word-break:break-all">${esc(x.source_name || x.error || "")}</td>
    </tr>`).join("");
    $("#qaResultBox").innerHTML = `<div class="hint" style="margin-bottom:6px">目标笔记本: <b class="mono">${esc(r.notebook_id)}</b> · 通道: <b class="mono">${esc(r.channel_used)}</b> · 成功 ${r.success_count} / 失败 ${r.error_count}</div>
      <div class="tablebox"><table style="min-width:460px"><thead><tr><th>资料项</th><th>通道</th><th>状态</th><th>资源名 / 错误</th></tr></thead><tbody>${rows}</tbody></table></div>`;
    toast(`写入完成：成功 ${r.success_count} 项`);
  }catch(e){ toast(e.message, true); }
  finally{ btn.disabled = false; btn.textContent = "🚀 立即添加到笔记本"; }
}

function fillMcpToolTemplate(){
  const name = $("#mcpToolSelect").value;
  $("#mcpToolArgs").value = JSON.stringify(OFFICIAL_TOOL_TEMPLATES[name] || {}, null, 2);
}
async function runOfficialMcpToolCall(){
  const id = Number($("#labAccountSelect").value);
  const pid = $("#labProjectId").value.trim();
  const toolName = $("#mcpToolSelect").value;
  let args = {};
  try{ args = JSON.parse($("#mcpToolArgs").value || "{}"); }
  catch(e){ return toast("Arguments JSON 格式错误: " + e.message, true); }
  try{
    const res = await api("/api/official/mcp/call", {
      method:"POST",
      body:JSON.stringify({account_id:id, project_id:pid || null, tool_name:toolName, arguments:args})
    });
    const pre = $("#mcpCallResult");
    pre.style.display = "block";
    pre.textContent = JSON.stringify(res, null, 2);
    toast(res.ok ? `MCP ${toolName} 调用成功` : `MCP 调用返回错误`);
  }catch(e){ toast(e.message, true); }
}

