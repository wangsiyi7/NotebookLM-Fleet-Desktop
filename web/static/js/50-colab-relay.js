/* ================= Standalone Google Colab Ultra Cloud Relay ================= */
function updateColabImportBadge(){
  const cntEl = $("#clBridgeImportCount");
  if(!cntEl) return;
  const cnt = STATE.colab.direction === "baidu_to_gdrive"
    ? STATE.bridge.selectedBaidu.size
    : STATE.bridge.selectedGdrive.size;
  cntEl.textContent = cnt;
}

async function loadColabModule(){
  try{
    const ov = await api("/api/colab/overview?live_check=true");
    STATE.colab.overview = ov;
    renderColabOverview(ov);
    await Promise.all([loadColabSourceBrowser(), loadColabJobs(true), loadColabRelayQueue()]);
  }catch(e){ toast("加载 Colab 独立模块失败: " + e.message, true); }
}

function renderColabOverview(ov){
  const bd = (ov && ov.baidu) || {};
  const gd = (ov && ov.gdrive) || {};
  const df = (ov && ov.defaults) || {};
  const st = (ov && ov.stats) || {};

  const bdPill = $("#clBaiduAuthPill");
  if(bdPill){
    bdPill.className = "pill " + (bd.authenticated ? "p-green" : "p-amber");
    bdPill.textContent = bd.authenticated ? (bd.has_stoken ? "已就绪 (含 STOKEN)" : "已连接") : "未登录";
  }
  if($("#clBaiduUserHint")){
    const uname = (bd.user_info && (bd.user_info.baidu_name || bd.user_info.netdisk_name)) || "百度 SVIP10";
    $("#clBaiduUserHint").textContent = bd.authenticated
      ? `账号: ${uname} (${bd.mode || "cookie"})${bd.warning ? " · " + bd.warning : ""} · 可直接复制给 Colab Secrets`
      : "尚未登录百度网盘：请先点击「粘贴新 Cookie」或在「网盘互通」扫码登录后再复制给 Colab";
  }
  if($("#clSecretConfigured")) $("#clSecretConfigured").checked = Boolean(df.secret_configured);

  const gdPill = $("#clDriveStatusPill");
  if(gdPill){
    gdPill.className = "pill " + (gd.mounted ? "p-green" : "p-amber");
    gdPill.textContent = gd.mounted ? "Google 云盘已挂载" : "本地目录兜底";
  }
  if($("#clDriveRelPath")) $("#clDriveRelPath").textContent = "Google Drive 路径: " + (gd.drive_relative_jobs_dir || "NLM_Hub/04_Colab_Jobs");
  if($("#clJobsDirPath")) $("#clJobsDirPath").textContent = gd.jobs_dir || "—";

  if($("#clStatTotalJobs")) $("#clStatTotalJobs").textContent = `${st.total_jobs || 0} / ${st.notebook_file_count || 0}`;
  if($("#clStatCompletedFiles")) $("#clStatCompletedFiles").textContent = st.total_completed_files || 0;
  if($("#clStatBytes")) $("#clStatBytes").textContent = fmtBytes(st.total_transferred_bytes || 0);

  if($("#clWorkers")) $("#clWorkers").value = df.workers || 4;
  if($("#clParallelRanges")) $("#clParallelRanges").value = df.parallel_ranges || 4;
  if($("#clDailyLimitGb")) $("#clDailyLimitGb").value = df.daily_limit_gb != null ? df.daily_limit_gb : 700;
  updateColabTargetLabel();
  updateColabImportBadge();
}

function updateColabTargetLabel(){
  const isB2G = STATE.colab.direction === "baidu_to_gdrive";
  const ov = STATE.colab.overview || {};
  const df = ov.defaults || {};
  if($("#btnClDirB2G")) $("#btnClDirB2G").classList.toggle("active", isB2G);
  if($("#btnClDirG2B")) $("#btnClDirG2B").classList.toggle("active", !isB2G);
  if($("#clGdriveRootSel")) $("#clGdriveRootSel").style.display = isB2G ? "none" : "inline-block";
  if($("#clTargetDirLabel")){
    $("#clTargetDirLabel").textContent = isB2G
      ? "Google 云盘接收子目录（写入 MyDrive 下，同步后可直接在 NotebookLM 载入）"
      : "百度网盘接收目录（将从 Google Drive 直传回百度网盘）";
  }
  const inp = $("#clTargetDir");
  if(inp){
    inp.placeholder = isB2G ? (df.default_gdrive_subdir || "百度网盘同步") : (df.default_baidu_dir || "/NotebookLM_同步");
    if(!inp.dataset.dirty){
      inp.value = isB2G ? (df.default_gdrive_subdir || "百度网盘同步") : (df.default_baidu_dir || "/NotebookLM_同步");
    }
  }
}

function setColabDirection(dir){
  if(STATE.colab.direction === dir) return;
  STATE.colab.direction = dir;
  STATE.colab.selected.clear();
  if($("#clTargetDir")) delete $("#clTargetDir").dataset.dirty;
  updateColabTargetLabel();
  renderColabSelectedChips();
  updateColabImportBadge();
  loadColabSourceBrowser();
}

function switchColabGdriveRoot(){
  STATE.colab.gdriveRoot = ($("#clGdriveRootSel") && $("#clGdriveRootSel").value) || "drive_library";
  STATE.colab.gdriveSubpath = "";
  loadColabSourceBrowser();
}

function clNavRoot(){
  if(STATE.colab.direction === "baidu_to_gdrive") STATE.colab.baiduPath = "/";
  else STATE.colab.gdriveSubpath = "";
  loadColabSourceBrowser();
}

function clNavUp(){
  if(STATE.colab.direction === "baidu_to_gdrive"){
    const cur = STATE.colab.baiduPath || "/";
    if(cur === "/") return;
    const parts = cur.split("/").filter(Boolean);
    parts.pop();
    STATE.colab.baiduPath = "/" + parts.join("/");
  }else{
    if(!STATE.colab.gdriveSubpath) return;
    const parts = STATE.colab.gdriveSubpath.split(/[\\/]+/).filter(Boolean);
    parts.pop();
    STATE.colab.gdriveSubpath = parts.join("/");
  }
  loadColabSourceBrowser();
}

function clNavInto(target){
  if(STATE.colab.direction === "baidu_to_gdrive") STATE.colab.baiduPath = target;
  else STATE.colab.gdriveSubpath = target;
  loadColabSourceBrowser();
}

async function loadColabSourceBrowser(){
  const tb = $("#clSrcBody");
  if(!tb) return;
  if(STATE.colab.direction === "baidu_to_gdrive"){
    $("#clSrcPathLabel").textContent = STATE.colab.baiduPath || "/";
    const ov = STATE.colab.overview;
    if(ov && ov.baidu && !ov.baidu.authenticated){
      tb.innerHTML = '<tr><td colspan="3" class="empty">请先在「网盘互通」或上方导入百度网盘 Cookie 后浏览目录</td></tr>';
      return;
    }
    try{
      const r = await api(`/api/bridge/baidu/files?path=${encodeURIComponent(STATE.colab.baiduPath || "/")}`);
      STATE.colab.baiduItems = r.items || [];
      renderColabSourceItems();
    }catch(e){
      tb.innerHTML = `<tr><td colspan="3" class="empty">${esc(e.message)}</td></tr>`;
    }
  }else{
    try{
      const r = await api(`/api/bridge/gdrive/browse?root=${encodeURIComponent(STATE.colab.gdriveRoot)}&subpath=${encodeURIComponent(STATE.colab.gdriveSubpath)}`);
      STATE.colab.gdriveItems = r.entries || [];
      $("#clSrcPathLabel").textContent = (r.current_path || r.root || "/") + (r.exists ? "" : " (未挂载)");
      renderColabSourceItems();
    }catch(e){
      tb.innerHTML = `<tr><td colspan="3" class="empty">${esc(e.message)}</td></tr>`;
    }
  }
}

async function clSearchSource(){
  const kw = ($("#clSrcSearch") && $("#clSrcSearch").value || "").trim();
  if(!kw) return loadColabSourceBrowser();
  if(STATE.colab.direction !== "baidu_to_gdrive"){
    const filtered = (STATE.colab.gdriveItems || []).filter(it => (it.name || "").toLowerCase().includes(kw.toLowerCase()));
    renderColabSourceItems(filtered);
    return;
  }
  try{
    const r = await api(`/api/bridge/baidu/search?keyword=${encodeURIComponent(kw)}&dir_path=${encodeURIComponent(STATE.colab.baiduPath || "/")}`);
    STATE.colab.baiduItems = r.items || [];
    renderColabSourceItems();
    toast(`百度网盘搜到 ${STATE.colab.baiduItems.length} 项`);
  }catch(e){ toast(e.message, true); }
}

function toggleColabSel(path, checked){
  if(checked) STATE.colab.selected.add(path);
  else STATE.colab.selected.delete(path);
  renderColabSelectedChips();
}

function clearColabSelections(){
  STATE.colab.selected.clear();
  renderColabSelectedChips();
  renderColabSourceItems();
}

function importSelectionsFromBridge(){
  const srcSet = STATE.colab.direction === "baidu_to_gdrive" ? STATE.bridge.selectedBaidu : STATE.bridge.selectedGdrive;
  if(!srcSet.size) return toast("「网盘互通」当前方向暂未勾选任何项", true);
  let added = 0;
  for(const p of srcSet){
    if(!STATE.colab.selected.has(p)){
      STATE.colab.selected.add(p);
      added++;
    }
  }
  renderColabSelectedChips();
  renderColabSourceItems();
  toast(added ? `已导入 ${added} 项到 Colab 待迁移列表` : "所选项目均已在列表中");
}

function renderColabSourceItems(overrideItems=null){
  const tb = $("#clSrcBody");
  if(!tb) return;
  if(STATE.colab.direction === "baidu_to_gdrive"){
    const items = overrideItems || STATE.colab.baiduItems || [];
    if(!items.length){
      tb.innerHTML = '<tr><td colspan="3" class="empty">当前目录为空</td></tr>';
      return;
    }
    tb.innerHTML = items.map(it => {
      const enc = encodeURIComponent(it.path);
      const chk = STATE.colab.selected.has(it.path) ? "checked" : "";
      return `<tr>
        <td><input type="checkbox" ${chk} onchange="toggleColabSel(decodeURIComponent('${enc}'), this.checked)"></td>
        <td style="word-break:break-all">${it.isdir ? `<button class="link" onclick="clNavInto(decodeURIComponent('${enc}'))">📁 ${esc(it.name)}</button>` : "📄 " + esc(it.name)}</td>
        <td class="num">${it.isdir ? '<span class="hint">文件夹</span>' : fmtBytes(it.size)}</td>
      </tr>`;
    }).join("");
  }else{
    const items = overrideItems || STATE.colab.gdriveItems || [];
    if(!items.length){
      tb.innerHTML = '<tr><td colspan="3" class="empty">当前目录为空或未挂载</td></tr>';
      return;
    }
    tb.innerHTML = items.map(it => {
      const encPath = encodeURIComponent(it.path);
      const encRel = encodeURIComponent(it.relative_path);
      const chk = STATE.colab.selected.has(it.path) ? "checked" : "";
      return `<tr>
        <td><input type="checkbox" ${chk} onchange="toggleColabSel(decodeURIComponent('${encPath}'), this.checked)"></td>
        <td style="word-break:break-all">${it.is_dir ? `<button class="link" onclick="clNavInto(decodeURIComponent('${encRel}'))">📁 ${esc(it.name)}</button>` : "📄 " + esc(it.name)}</td>
        <td class="num">${it.is_dir ? '<span class="hint">文件夹</span>' : fmtBytes(it.size_bytes)}</td>
      </tr>`;
    }).join("");
  }
}

function renderColabSelectedChips(){
  const items = Array.from(STATE.colab.selected);
  if($("#clSelCount")) $("#clSelCount").textContent = items.length;
  const wrap = $("#clSelChips");
  if(!wrap) return;
  if(!items.length){
    wrap.innerHTML = '<span class="hint">请在上方勾选要交给 Colab 云端直传的目录或文件</span>';
    return;
  }
  wrap.innerHTML = items.map(p => {
    const label = p.split(/[\\/]/).filter(Boolean).pop() || p;
    const enc = encodeURIComponent(p);
    return `<span class="b-chip" title="${esc(p)}"><span>${esc(label)}</span><button onclick="toggleColabSel(decodeURIComponent('${enc}'), false); renderColabSourceItems()">×</button></span>`;
  }).join("");
}

async function toggleColabSecretConfigured(flag){
  try{
    await api("/api/colab/defaults", {method:"PUT", body:JSON.stringify({secret_configured: Boolean(flag)})});
    toast(flag ? "已记录 BAIDU_COOKIE 就绪状态" : "已取消 BAIDU_COOKIE 就绪标记");
  }catch(e){ toast(e.message, true); }
}

async function saveColabDefaults(){
  const workers = Number(($("#clWorkers") && $("#clWorkers").value) || 4);
  const parallel_ranges = Number(($("#clParallelRanges") && $("#clParallelRanges").value) || 4);
  const daily_limit_gb = Number(($("#clDailyLimitGb") && $("#clDailyLimitGb").value) || 700);
  const tdir = ($("#clTargetDir") && $("#clTargetDir").value || "").trim();
  const payload = {workers, parallel_ranges, daily_limit_gb};
  if(tdir){
    if(STATE.colab.direction === "baidu_to_gdrive") payload.default_gdrive_subdir = tdir;
    else payload.default_baidu_dir = tdir;
  }
  try{
    const r = await api("/api/colab/defaults", {method:"PUT", body:JSON.stringify(payload)});
    if(STATE.colab.overview) STATE.colab.overview.defaults = r.defaults;
    toast("已保存 Colab Ultra 默认参数");
  }catch(e){ toast(e.message, true); }
}

function revealColabJobsDir(){
  const p = STATE.colab.overview && STATE.colab.overview.gdrive && STATE.colab.overview.gdrive.jobs_dir;
  if(p) revealPath(p);
  else toast("04_Colab_Jobs 路径尚未加载", true);
}

function revealLastColabFile(){
  if(STATE.colab.lastSavedPath) revealPath(STATE.colab.lastSavedPath);
  else toast("请先生成或选中一个脚本文件", true);
}

async function generateColabStandaloneJob(){
  const source_paths = Array.from(STATE.colab.selected);
  if(!source_paths.length) return toast("请先在左侧勾选至少 1 个待迁移目录或文件", true);
  const rawEx = ($("#clExcludePatterns") && $("#clExcludePatterns").value || "").trim();
  const exclude_patterns = rawEx ? rawEx.split(/[,，\n]+/).map(s => s.trim()).filter(Boolean) : [];
  try{
    const r = await api("/api/colab/jobs/generate", {
      method: "POST",
      body: JSON.stringify({
        direction: STATE.colab.direction,
        source_paths,
        target_dir: ($("#clTargetDir") && $("#clTargetDir").value || "").trim(),
        title: ($("#clJobTitle") && $("#clJobTitle").value || "").trim(),
        preserve_tree: Boolean($("#clPreserveTree") && $("#clPreserveTree").checked),
        skip_existing: Boolean($("#clSkipExisting") && $("#clSkipExisting").checked),
        workers: Number(($("#clWorkers") && $("#clWorkers").value) || 4),
        parallel_ranges: Number(($("#clParallelRanges") && $("#clParallelRanges").value) || 4),
        daily_limit_gb: Number(($("#clDailyLimitGb") && $("#clDailyLimitGb").value) || 700),
        exclude_patterns,
        save_to_gdrive: true,
        auto_disconnect: Boolean(!$("#clAutoDisconnect") || $("#clAutoDisconnect").checked)
      })
    });
    STATE.colab.lastSavedPath = r.saved_path || "";
    if($("#clGeneratedCard")) $("#clGeneratedCard").style.display = "block";
    if($("#clGenFileRelPath")) $("#clGenFileRelPath").textContent = (r.drive_relative_path ? `MyDrive/${r.drive_relative_path} · ` : "") + (r.saved_path || r.filename);
    const link = $("#clGenDownloadLink");
    if(link){
      link.removeAttribute("href");
      link.hidden = true;
      if(/^\/api\/colab\/files\/[^/?#\\]+\.ipynb\/download$/i.test(r.download_url || "")){
        link.href = r.download_url;
        link.hidden = false;
      }
    }
    if($("#clGenReveal")) $("#clGenReveal").hidden = !STATE.colab.lastSavedPath;
    if($("#clGenStatus")) $("#clGenStatus").textContent = STATE.colab.lastSavedPath
      ? "已保存到云盘中枢目录" : "任务已登记，尚未取得本地文件路径";
    if($("#clScriptPreview")) $("#clScriptPreview").textContent = r.script_preview || "";
    toast(`已登记 Colab 迁移任务 ${r.job_id}`);
    await Promise.all([loadColabJobs(false), refreshAll()]);
  }catch(e){ toast(e.message, true); }
}

function colabStatusPill(st){
  const map = {
    generated:["待在 Colab 运行","p-amber"],
    completed:["云端已完成","p-green"],
    paused_daily_limit:["达单日保护已暂停","p-blue"],
    partial_failed:["部分失败","p-amber"],
    failed:["失败","p-red"]
  };
  const [txt, cls] = map[st] || [st || "未知", "p-gray"];
  return `<span class="pill ${cls}">${esc(txt)}</span>`;
}

async function loadColabJobs(reconcile=true){
  try{
    const r = await api(`/api/colab/jobs?limit=40&reconcile=${reconcile ? "true" : "false"}`);
    STATE.colab.jobs = r.jobs || [];
    STATE.colab.hubFiles = r.hub_files || [];
    renderColabJobs();
    if(reconcile){
      const ov = await api("/api/colab/overview?live_check=false");
      STATE.colab.overview = ov;
      renderColabOverview(ov);
    }
  }catch(_){}
}

function renderColabJobs(){
  const tb = $("#clJobsBody");
  if(!tb) return;
  const jobs = STATE.colab.jobs || [];
  if(!jobs.length){
    tb.innerHTML = '<tr><td colspan="7" class="empty">暂无 Colab 云端迁移台账，请在上方勾选资料并生成第一个脚本</td></tr>';
    return;
  }
  tb.innerHTML = jobs.map(j => {
    const dirBadge = j.direction === "gdrive_to_baidu"
      ? '<span class="pill p-blue">Google ➔ 百度</span>'
      : '<span class="pill p-green">百度 ➔ Google</span>';
    const receiptTxt = j.status === "generated"
      ? '<span class="hint">待回执（跑完点「刷新回执」）</span>'
      : `<span class="mono">完 ${j.completed_files} / 跳 ${j.skipped_files} / 败 ${j.failed_files}</span><div class="sub mono">${fmtBytes(j.transferred_bytes || 0)} · ${Number(j.elapsed_sec || 0).toFixed(1)}s</div>`;
    const encId = encodeURIComponent(j.job_id || "");
    const encSaved = encodeURIComponent(j.saved_path || "");
    const ov = STATE.colab.overview || {};
    const libRoot = (ov.gdrive && ov.gdrive.drive_library_root) || "";
    const targetOpenPath = (j.direction === "baidu_to_gdrive" && libRoot && j.target_dir)
      ? libRoot.replace(/[\\/]+$/, "") + "\\" + String(j.target_dir).replace(/^[/\\]+/, "").replace(/\//g, "\\")
      : "";
    const encTgtPath = encodeURIComponent(targetOpenPath);
    return `<tr>
      <td><div class="mono">${esc(j.job_id)}</div><div class="sub">${esc(j.title || "未命名任务")}</div></td>
      <td>${dirBadge}<div class="sub mono">${esc(j.filename || "—")}</div></td>
      <td class="mono" style="max-width:210px;word-break:break-all">${esc(j.target_dir)}</td>
      <td class="num mono">${(j.source_paths || []).length} 项</td>
      <td>${colabStatusPill(j.status)}</td>
      <td>${receiptTxt}</td>
      <td class="ops">
        ${j.download_url ? `<a class="link" href="${esc(j.download_url)}" download>下载</a>` : ""}
        ${j.saved_path ? `<button class="link" onclick="revealPath(decodeURIComponent('${encSaved}'))">定位</button>` : ""}
        <button class="link" onclick="refreshColabJob(decodeURIComponent('${encId}'))">刷新回执</button>
        ${targetOpenPath ? `<button class="link" onclick="revealPath(decodeURIComponent('${encTgtPath}'))">打开目标</button>` : ""}
        <button class="link" onclick="openColabJobDetail(decodeURIComponent('${encId}'))">详情</button>
        <button class="link danger" onclick="deleteColabJob(decodeURIComponent('${encId}'))">删除</button>
      </td>
    </tr>`;
  }).join("");
}

async function refreshColabJob(jobId){
  try{
    const r = await api(`/api/colab/jobs/${encodeURIComponent(jobId)}/refresh`, {method:"POST"});
    toast(`任务 ${jobId} 状态: ${r.job && r.job.status}`);
    await loadColabJobs(false);
  }catch(e){ toast(e.message, true); }
}

async function openColabJobDetail(jobId){
  try{
    const j = await api(`/api/colab/jobs/${encodeURIComponent(jobId)}`);
    const srcs = (j.source_paths || []).map(p => `<li><code>${esc(p)}</code></li>`).join("");
    const errs = ((j.manifest && j.manifest.errors) || []).slice(0, 20).map(er => `<li style="color:var(--red)">${esc(er)}</li>`).join("");
    showModal(`<h3>📓 Colab 任务详情 · ${esc(j.job_id)}</h3>
      <div class="hint" style="margin-bottom:8px">
        名称: <b>${esc(j.title || "—")}</b> · 状态: ${colabStatusPill(j.status)} · 并发 ${j.workers}/${j.parallel_ranges} · 单日保护 ${j.daily_limit_gb} GB
      </div>
      <div class="card-box" style="background:#faf8f3;margin-bottom:10px">
        <div><b>待迁移清单 (${(j.source_paths || []).length})：</b></div>
        <ul class="guide-list" style="margin-top:4px;max-height:130px;overflow:auto">${srcs || "<li>无</li>"}</ul>
        ${errs ? `<div style="margin-top:8px"><b>云端错误日志：</b></div><ul class="guide-list" style="max-height:110px;overflow:auto">${errs}</ul>` : ""}
      </div>
      ${j.script_preview ? `<details><summary class="hint" style="cursor:pointer">查看关联脚本正文</summary><pre class="code-pre" style="max-height:240px">${esc(j.script_preview)}</pre></details>` : ""}
      <div class="modal-actions">
        ${j.download_url ? `<a class="btn primary sm" href="${esc(j.download_url)}" download style="text-decoration:none">⬇️ 下载 .ipynb</a>` : ""}
        <button class="btn" onclick="closeModal()">关闭</button>
      </div>`, true);
  }catch(e){ toast(e.message, true); }
}

async function deleteColabJob(jobId){
  const delFile = confirm(`确定移除 Colab 台账记录 ${jobId}？\n点击「确定」仅移除记录；若需连带删除 .ipynb 文件请在下一弹窗确认。`);
  if(!delFile) return;
  const alsoUnlink = confirm("是否同时删除 Google Drive 中枢 04_Colab_Jobs 对应的 .ipynb 文件？");
  try{
    await api(`/api/colab/jobs/${encodeURIComponent(jobId)}?delete_file=${alsoUnlink ? "true" : "false"}`, {method:"DELETE"});
    toast(`已删除 Colab 任务 ${jobId}`);
    await Promise.all([loadColabJobs(false), refreshAll()]);
  }catch(e){ toast(e.message, true); }
}

if($("#clTargetDir")){
  $("#clTargetDir").addEventListener("input", e => { e.target.dataset.dirty = "1"; });
}

async function loadColabRelayQueue(){
  try{
    const [st, jb] = await Promise.all([
      api("/api/colab-relay/status"),
      api("/api/colab-relay/jobs?limit=40")
    ]);
    STATE.colab.relayStatus = st;
    STATE.colab.relayJobs = jb.jobs || [];
    const hb = st.worker_heartbeat || {};
    const pill = $("#clPluginWorkerPill");
    if(pill){
      if(hb.online){
        pill.className = "pill p-green";
        pill.textContent = `🟢 云端节点在线 (${hb.status || "idle"})`;
      }else if(hb.status === "disconnected_after_verify"){
        pill.className = "pill p-green";
        pill.textContent = "✅ 上轮校验完已自动切断";
      }else{
        pill.className = "pill p-gray";
        pill.textContent = "⚪ 待在 Colab 启动";
      }
    }
    const modePill = $("#clPluginLinkModePill");
    if(modePill){
      modePill.style.display = "inline-block";
      if(st.colab_drive_url){
        modePill.className = "pill p-green";
        modePill.textContent = "自有云盘零警告链接";
      }else{
        modePill.className = "pill p-blue";
        modePill.textContent = "GitHub 仓库链接";
      }
    }
    if($("#clPluginHint")){
      if(hb.online){
        $("#clPluginHint").textContent = `Colab 机房心跳正常 · 云盘剩余 ${hb.drive_free_gb ?? "?"} GB · RAM ${hb.ram_gb ?? "?"} GB · 累计已处理 ${hb.processed_jobs || 0} 单`;
      }else if(hb.status === "disconnected_after_verify"){
        $("#clPluginHint").textContent = `最近一轮已校验落盘并自动释放算力（累计完成 ${hb.processed_jobs || 0} 单 · 云盘剩余 ${hb.drive_free_gb ?? "?"} GB · RAM ${hb.ram_gb ?? "?"} GB）`;
      }else{
        $("#clPluginHint").textContent = "选择左侧任意文件夹并点「一键派发所选文件夹并打开 Colab」，传完校验后会自动切断算力。";
      }
    }
    const tb = $("#clQueueBody");
    if(!tb) return;
    const rows = STATE.colab.relayJobs;
    if(!rows.length){
      tb.innerHTML = '<tr><td colspan="6" class="empty">暂无队列工单：在左侧勾选文件夹后点「一键派发所选文件夹并打开 Colab」即可开始</td></tr>';
      return;
    }
    const ov = STATE.colab.overview || {};
    const libRoot = (ov.gdrive && ov.gdrive.drive_library_root) || st.drive_root || "";
    tb.innerHTML = rows.map(j => {
      const encId = encodeURIComponent(j.job_id || "");
      const cls = j.status === "completed" ? "p-green" : (j.status === "failed" ? "p-red" : (j.status === "running" ? "p-blue" : "p-amber"));
      const targetOpenPath = (j.kind !== "gdrive_to_baidu" && libRoot && j.target_dir)
        ? libRoot.replace(/[\\/]+$/, "") + "\\" + String(j.target_dir).replace(/^[/\\]+/, "").replace(/\//g, "\\")
        : "";
      const encTgt = encodeURIComponent(targetOpenPath);
      const verBadge = j.verification_passed === true ? " · 校验通过" : (j.verification_passed === false ? " · 校验异常" : "");
      return `<tr>
        <td><div class="mono">${esc(j.job_id)}</div><div class="sub">${esc(j.title || "")}</div></td>
        <td class="mono">${esc(j.kind)}</td>
        <td class="mono" style="max-width:200px;word-break:break-all">${esc(j.target_dir)}</td>
        <td><span class="pill ${cls}">${esc(j.status)}</span></td>
        <td class="mono">完 ${j.completed || 0} / 跳 ${j.skipped || 0} / 败 ${j.failed || 0}${j.bytes ? " · " + fmtBytes(j.bytes) : ""}${esc(verBadge)}</td>
        <td class="ops">
          ${targetOpenPath ? `<button class="link" onclick="revealPath(decodeURIComponent('${encTgt}'))">打开目标</button>` : ""}
          <button class="link" onclick="openColabRelayTicketDetail(decodeURIComponent('${encId}'))">验证详情</button>
          <button class="link" onclick="retryColabRelayTicket(decodeURIComponent('${encId}'))">重试</button>
          <button class="link danger" onclick="deleteColabRelayTicket(decodeURIComponent('${encId}'))">删除</button>
        </td>
      </tr>`;
    }).join("");
  }catch(_){}
}

function selectCurrentColabFolder(){
  const p = STATE.colab.direction === "baidu_to_gdrive"
    ? (STATE.colab.baiduPath || "/")
    : (STATE.colab.gdriveSubpath || "");
  if(STATE.colab.direction === "baidu_to_gdrive" && (!p || p === "/")){
    return toast("请先进入具体的百度网盘子文件夹后再点「选定当前整个文件夹」（或勾选下方子目录）", true);
  }
  const targetVal = STATE.colab.direction === "baidu_to_gdrive"
    ? p
    : ((STATE.colab.overview && STATE.colab.overview.gdrive && STATE.colab.overview.gdrive.drive_library_root && p)
        ? STATE.colab.overview.gdrive.drive_library_root.replace(/[\\/]+$/, "") + "\\" + p.replace(/\//g, "\\")
        : p);
  if(!targetVal) return toast("请先进入具体的目标子文件夹", true);
  STATE.colab.selected.add(targetVal);
  renderColabSelectedChips();
  renderColabSourceItems();
  toast("已选定整个文件夹: " + targetVal);
}

function setColabTargetPreset(sub){
  const inp = $("#clTargetDir");
  if(!inp) return;
  inp.value = sub;
  inp.dataset.dirty = "1";
}

async function pickColabTargetFolder(){
  if(STATE.colab.direction === "gdrive_to_baidu"){
    setColabTargetPreset(STATE.colab.baiduPath || "/NotebookLM_同步");
    return toast("已选定当前百度网盘目录: " + (STATE.colab.baiduPath || "/NotebookLM_同步"));
  }
  const inp = $("#clTargetDir");
  const curVal = inp ? inp.value.trim() : "";
  const isAbsOrUnix = /^[a-zA-Z]:[\\/]|^\//.test(curVal);
  const initSub = isAbsOrUnix ? "" : curVal;
  await openWebFolderPickerModal({
    title: "选择 Google 云盘接收目标文件夹",
    mode: "drive_rel",
    rootKind: "drive_library",
    initialSubpath: initSub,
    onSelect: (rel) => {
      const cleanRel = String(rel || "").replace(/^[\\/]+|[\\/]+$/g, "").replace(/\\/g, "/");
      setColabTargetPreset(cleanRel || "百度网盘同步");
      toast("已设置目标子目录: " + (cleanRel || "百度网盘同步"));
    }
  });
}

async function promptBindColabDriveUrl(){
  const cur = (STATE.colab.relayStatus && STATE.colab.relayStatus.colab_drive_url) || "";
  const val = prompt("请输入你的 Google 云盘个人 Colab 笔记本链接（打开不会出现 GitHub 第三方警告弹窗，留空可恢复默认）:", cur);
  if(val === null) return;
  try{
    const r = await api("/api/colab-relay/config", {method:"PUT", body:JSON.stringify({colab_drive_url: val.trim()})});
    toast(r.config && r.config.colab_drive_url ? "已绑定自有云盘 Colab 链接（打开免警告弹窗）" : "已清除自定义链接，恢复使用 GitHub 仓库链接");
    await loadColabRelayQueue();
  }catch(e){ toast(e.message, true); }
}

async function runColabPluginAutoConfig(){
  try{
    const libRoot = (STATE.colab.overview && STATE.colab.overview.gdrive && STATE.colab.overview.gdrive.drive_library_root) || (STATE.settings && STATE.settings.drive_library_root) || "";
    const r = await api("/api/colab-relay/auto-configure", {method:"POST", body:JSON.stringify(libRoot ? {drive_root: libRoot} : {})});
    toast(`自动配置成功！已同步 Colab_Cloud_Relay.ipynb 到 ${r.relay_dir}`);
    await loadColabRelayQueue();
  }catch(e){ toast(e.message, true); }
}

async function openColabPluginExternal(){
  try{
    const r = await api("/api/colab-relay/open-colab", {method:"POST", body:JSON.stringify({copy_cookie_to_clipboard:true})});
    if(!r.browser_opened && r.url) window.open(r.url, "_blank", "noopener");
    toast(r.cookie_copied_to_clipboard
      ? "已在外部浏览器打开 Colab 主节点，且 BAIDU_COOKIE 已复制到剪贴板！"
      : "已在外部浏览器打开 Colab 主节点！");
    await loadColabRelayQueue();
  }catch(e){ toast(e.message, true); }
}

async function _enqueueCurrentColabTicket(){
  const source_paths = Array.from(STATE.colab.selected);
  if(!source_paths.length) throw new Error("请先在下方左侧勾选或「选定当前整个文件夹」");
  return await api("/api/colab-relay/jobs/enqueue", {
    method: "POST",
    body: JSON.stringify({
      kind: STATE.colab.direction,
      source_paths,
      target_dir: ($("#clTargetDir") && $("#clTargetDir").value || "").trim(),
      title: ($("#clJobTitle") && $("#clJobTitle").value || "").trim(),
      preserve_tree: Boolean($("#clPreserveTree") && $("#clPreserveTree").checked),
      skip_existing: Boolean($("#clSkipExisting") && $("#clSkipExisting").checked),
      workers: Number(($("#clWorkers") && $("#clWorkers").value) || 4),
      parallel_ranges: Number(($("#clParallelRanges") && $("#clParallelRanges").value) || 4),
      daily_limit_gb: Number(($("#clDailyLimitGb") && $("#clDailyLimitGb").value) || 700),
      auto_disconnect: Boolean(!$("#clAutoDisconnect") || $("#clAutoDisconnect").checked)
    })
  });
}

async function dispatchColabQueueTicket(){
  try{
    const r = await _enqueueCurrentColabTicket();
    toast(`已向云端永久队列派发工单 ${r.ticket && r.ticket.job_id}！Google Drive 会自动同步给 Colab 节点执行。`);
    await loadColabRelayQueue();
  }catch(e){ toast(e.message, true); }
}

async function dispatchAndOpenColab(){
  try{
    const r = await _enqueueCurrentColabTicket();
    const tid = r.ticket && r.ticket.job_id;
    const o = await api("/api/colab-relay/open-colab", {method:"POST", body:JSON.stringify({copy_cookie_to_clipboard:true})});
    if(!o.browser_opened && o.url) window.open(o.url, "_blank", "noopener");
    toast(`已派发工单 ${tid} 并打开 Colab（按 Ctrl+F9 全部运行，校验完成后会自动切断）！`);
    await loadColabRelayQueue();
  }catch(e){ toast(e.message, true); }
}

function openColabUrlDownloadModal(){
  showModal(`<h3>🌐 Colab 离线 URL 直存 Google Drive（0 本机流量）</h3>
    <div class="form-grid">
      <label class="full">HTTP / HTTPS 直链（每行一条）
        <textarea id="mClUrls" rows="4" class="mono" placeholder="https://arxiv.org/pdf/..."></textarea>
      </label>
      <label class="full">Google 云盘目标子目录
        <input id="mClUrlTarget" value="Colab离线下载">
      </label>
    </div>
    <div class="modal-actions">
      <button class="btn" onclick="closeModal()">取消</button>
      <button class="btn primary" onclick="submitColabUrlJob()">🚀 派发到云端队列</button>
    </div>`);
}

async function submitColabUrlJob(){
  const urls = ($("#mClUrls") && $("#mClUrls").value || "").split(/\r?\n/).map(s => s.trim()).filter(Boolean);
  if(!urls.length) return toast("请输入至少 1 条下载链接", true);
  try{
    const r = await api("/api/colab-relay/jobs/enqueue", {
      method:"POST",
      body:JSON.stringify({
        kind: "url_to_gdrive",
        urls,
        target_dir: ($("#mClUrlTarget") && $("#mClUrlTarget").value || "Colab离线下载").trim(),
        auto_disconnect: Boolean(!$("#clAutoDisconnect") || $("#clAutoDisconnect").checked)
      })
    });
    closeModal();
    toast(`已派发离线下载工单 ${r.ticket && r.ticket.job_id}`);
    await loadColabRelayQueue();
  }catch(e){ toast(e.message, true); }
}

async function openColabRelayTicketDetail(jobId){
  try{
    const j = await api(`/api/colab-relay/jobs/${encodeURIComponent(jobId)}`);
    const srcs = (j.source_paths || j.urls || []).map(p => `<li><code>${esc(p)}</code></li>`).join("");
    const verErrs = (j.verification_errors || []).map(er => `<li style="color:var(--red)">${esc(er)}</li>`).join("");
    const errs = (j.errors || []).slice(0, 20).map(er => `<li style="color:var(--red)">${esc(er)}</li>`).join("");
    showModal(`<h3>🔍 云端队列工单详情 · ${esc(j.job_id)}</h3>
      <div class="hint" style="margin-bottom:8px">
        名称: <b>${esc(j.title || "—")}</b> · 状态: <b>${esc(j.status)}</b> · 校验: <b>${j.verification_passed === true ? "通过" : (j.verification_passed === false ? "未通过" : "待运行")}</b> · 自动切断: <b>${j.auto_disconnected ? "已执行" : "否"}</b> · 耗时: ${Number(j.elapsed_sec || 0).toFixed(1)}s
      </div>
      <div class="card-box" style="background:#faf8f3">
        <div><b>目标目录：</b><code>${esc(j.target_dir)}</code></div>
        <div style="margin-top:6px"><b>已校验文件数：</b>${j.verified_count || 0} · <b>字节：</b>${fmtBytes(j.bytes || 0)}</div>
        <div style="margin-top:6px"><b>源路径/链接：</b></div>
        <ul class="guide-list" style="max-height:130px;overflow:auto">${srcs || "<li>无</li>"}</ul>
        ${verErrs ? `<div style="margin-top:6px"><b>校验错误：</b></div><ul class="guide-list">${verErrs}</ul>` : ""}
        ${errs ? `<div style="margin-top:6px"><b>运行错误：</b></div><ul class="guide-list">${errs}</ul>` : ""}
      </div>
      <div class="modal-actions"><button class="btn" onclick="closeModal()">关闭</button></div>`);
  }catch(e){ toast(e.message, true); }
}

async function retryColabRelayTicket(jobId){
  try{
    const r = await api(`/api/colab-relay/jobs/${encodeURIComponent(jobId)}/retry`, {method:"POST"});
    toast(`已重新入队: ${r.ticket && r.ticket.job_id}`);
    await loadColabRelayQueue();
  }catch(e){ toast(e.message, true); }
}

async function deleteColabRelayTicket(jobId){
  if(!confirm(`确定移除队列工单 ${jobId}？`)) return;
  try{
    await api(`/api/colab-relay/jobs/${encodeURIComponent(jobId)}`, {method:"DELETE"});
    toast(`已移除工单 ${jobId}`);
    await loadColabRelayQueue();
  }catch(e){ toast(e.message, true); }
}

document.querySelectorAll(".tab").forEach(btn => {
  btn.addEventListener("click", () => switchTab(btn.dataset.panel));
});

[
  ["#brBaiduSearch", () => searchBaiduFiles()],
  ["#clSrcSearch", () => clSearchSource()],
].forEach(([sel, fn]) => {
  const el = $(sel);
  if(el){
    el.addEventListener("keydown", e => {
      if(!e.isComposing && e.keyCode !== 229 && e.key === "Enter"){
        e.preventDefault();
        fn();
      }
    });
  }
});
fillMcpToolTemplate();
const initialPanel=new URLSearchParams(location.search).get("tab");
switchTab([...document.querySelectorAll(".tab[data-panel]")].some(b=>b.dataset.panel===initialPanel)?initialPanel:"panelDash");
loadSystemInfo();
refreshAll();
// 研究视图只刷新自己的目录，避免后台全量读取挤占问答与输入。
setInterval(()=>{if(!document.hidden&&document.documentElement.dataset.section!=="panelKnowledge")refreshAll();},25000);

// 从安装器或便携版引导入口进入。刷新后不重复弹出。
if(new URLSearchParams(location.search).get("connect")==="1"){
  const cleaned=new URL(location.href);
  cleaned.searchParams.delete("connect");
  history.replaceState(null,"",cleaned);
  openKeepaliveGuideModal().catch(error=>FleetUI.showMessage(error.message,true));
}
