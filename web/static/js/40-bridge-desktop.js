/* ================= Windows Desktop Helpers & Bidirectional Cloud Bridge ================= */
async function loadSystemInfo(){
  try{
    const info = await api("/api/system/info");
    STATE.sys = info;
    $("#checkEdgeRow").hidden=!info.desktop_mode;
    const badge = $("#sysModeBadge");
    if(badge){
      badge.style.display = "inline-block";
      badge.textContent = info.desktop_mode
        ? `Windows 桌面版 v${esc(info.app_version || "待确认")}`
        : `${esc(info.arch || "x64")} Web v${esc(info.app_version || "待确认")}`;
    }
    const revBtn = $("#btnRevealDataDir");
    if(revBtn && info.os === "win32"){
      revBtn.style.display = "inline-block";
    }
  }catch(_){}
}

async function revealPath(path){
  try{
    await api("/api/system/reveal-path", {method:"POST", body:JSON.stringify({path})});
  }catch(e){ toast(e.message, true); }
}

function revealDataDir(){
  if(STATE.sys && STATE.sys.data_dir) revealPath(STATE.sys.data_dir);
}

function revealGdriveRoot(){
  const p = ($("#stLibraryRoot") && $("#stLibraryRoot").value.trim()) || STATE.settings.drive_library_root || "";
  if(p) revealPath(p);
  else toast("请先配置或探测 Google 云盘路径", true);
}

async function pickSettingFolder(inputId, title){
  const el = document.getElementById(inputId);
  const initDir = el ? el.value.trim() : "";
  const openFallback = () => openWebFolderPickerModal({
    title: title || "选择目录",
    mode: "abs_path",
    rootKind: inputId === "stHubRoot" ? "drive_hub" : "drive_library",
    showMounts: true,
    initialAbsPath: initDir,
    onSelect: (pickedPath) => {
      if(pickedPath && el){
        el.value = pickedPath;
        el.dispatchEvent(new Event("change",{bubbles:true}));
        toast("已选择目录: " + pickedPath);
      }
    }
  });
  try{
    const r = await api("/api/system/pick-folder", {method:"POST", body:JSON.stringify({initial_dir:initDir || null, title})});
    if(r.fallback_web_picker || r.desktop_isolated){
      await openFallback();
      return;
    }
    if(!r.canceled && r.path && el){
      el.value = r.path;
      el.dispatchEvent(new Event("change",{bubbles:true}));
      toast("已选择目录: " + r.path);
    }
  }catch(e){
    await openFallback();
  }
}

async function autoDetectGDrive(apply=true){
  try{
    const r = await api("/api/system/auto-detect-gdrive", {method:"POST", body:JSON.stringify({apply})});
    if(!r.detected){
      toast("未检测到本机 Google Drive 挂载盘符（可点击「选择目标文件夹」手动指定）", true);
      return;
    }
    const labels = (r.mounts || []).map(m => m.label + " -> " + m.path).join("；");
    if(r.applied){
      await Promise.all([refreshAll(), loadWorkspaceTree()]);
      if($("#panelBridge") && $("#panelBridge").classList.contains("show")) loadBridge();
      toast("已自动绑定 Google 云盘: " + labels);
    }else{
      toast("探测到 Google 云盘: " + labels);
    }
  }catch(e){ toast(e.message, true); }
}

async function openNotebookSubpage(id, title="笔记本详情"){
  if(STATE.sys && STATE.sys.desktop_mode){
    try{
      const r = await api("/api/system/open-window", {
        method:"POST",
        body:JSON.stringify({path:`/notebooks/${id}`, title: title, width:1280, height:840})
      });
      if(r.opened_native) return false;
    }catch(_){}
  }
  window.location.href = `/notebooks/${id}`;
  return false;
}

async function loadBridge(){
  try{
    const st = await api("/api/bridge/status?live_check=true");
    STATE.bridge.status = st;
    renderBridgeStatus(st);
    const jobs = [
      st.baidu && st.baidu.authenticated ? loadBaiduFiles() : Promise.resolve(renderBaiduNotLoggedIn()),
      loadGdriveBridge(),
      loadBridgeJobs()
    ];
    if(st.openlist && st.openlist.configured) jobs.push(loadOpenlistStatus());
    await Promise.all(jobs);
  }catch(e){ toast("加载网盘互通面板失败: " + e.message, true); }
}

function renderBridgeStatus(st){
  const bd = (st && st.baidu) || {};
  const gd = (st && st.gdrive) || {};
  const ol = (st && st.openlist) || {};
  const bdPill = $("#brBaiduAuthPill");
  if(bdPill){
    bdPill.className = "pill " + (bd.authenticated ? "p-green" : "p-amber");
    bdPill.textContent = bd.authenticated ? "已连接" : "未登录";
  }
  const dp = bd.connectivity || null;
  const dpPill = $("#brDataPlanePill");
  const banner = $("#brDataPlaneBanner");
  if(dpPill){
    if(!dp){
      dpPill.className = "pill p-gray"; dpPill.textContent = "数据面未测";
    }else if(dp.data_plane_ok){
      dpPill.className = "pill p-green"; dpPill.textContent = "数据面直连正常";
    }else{
      dpPill.className = "pill p-red"; dpPill.textContent = dp.fake_ip_detected ? "TUN拦截 d.pcs" : "数据面异常";
    }
  }
  if(banner){
    if(dp && !dp.data_plane_ok){
      banner.style.display = "block";
      banner.style.borderColor = "#e5bfa5";
      banner.style.background = "#fdf4ec";
      banner.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap">
        <div style="flex:1;min-width:260px">
          <div style="font-weight:700;color:var(--red);margin-bottom:4px">⚠️ 本机百度数据面 (<code>d.pcs.baidu.com</code>) TLS 握手被阻断${dp.fake_ip_detected ? "（检测到 TUN Fake-IP: " + esc(dp.data_plane_ip) + "）" : ""}</div>
          <div class="hint" style="color:#6d3325">${esc(dp.hint || dp.data_plane_error)}</div>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <button class="btn sm" onclick="copyBaiduDirectRules()">📋 复制代理直连规则</button>
          <button class="btn primary sm" onclick="openColabBridgeModal('baidu_to_gdrive')">📓 改用 Colab Ultra 云端迁移</button>
        </div>
      </div>`;
    }else{
      banner.style.display = "none";
    }
  }
  if($("#brDirectConnect")) $("#brDirectConnect").checked = bd.direct_connect !== false;

  const bdTxt = $("#brBaiduQuotaText");
  if(bdTxt){
    if(bd.authenticated){
      const uname = (bd.user_info && (bd.user_info.baidu_name || bd.user_info.netdisk_name)) || "百度网盘账号";
      const q = bd.quota;
      const qText = q ? ` · 已用 ${q.used_gb} GB / ${q.total_gb} GB (${q.used_percent}%) · 剩余 ${q.free_gb} GB` : "";
      const warn = bd.warning ? ` · 提示: ${bd.warning}` : "";
      bdTxt.textContent = `${uname} (${bd.mode || "cookie"})${qText}${warn}`;
    }else{
      bdTxt.textContent = "尚未登录百度网盘：推荐点击「Chrome / Edge 扫码登录」，或在弹出窗进入 pan.baidu.com 后点「同步浏览器登录态」";
    }
  }
  const gdPill = $("#brGdriveStatusPill");
  const mounts = gd.mounts || [];
  if(gdPill){
    gdPill.className = "pill " + (mounts.length ? "p-green" : "p-amber");
    gdPill.textContent = mounts.length ? `已探测 ${mounts.length} 个云盘` : "本地目录兜底";
  }
  if($("#brGdriveRootPath")) $("#brGdriveRootPath").textContent = gd.drive_library_root || "未配置";
  if($("#brGdriveMountHint")){
    $("#brGdriveMountHint").textContent = mounts.length
      ? `本机挂载盘符: ${mounts.map(m => m.path).join(" | ")}`
      : "未检测到 Google Drive 桌面版盘符，当前指向本地目录（仍可正常暂存/互传）";
  }
  if($("#brTargetGdriveSubdir") && !$("#brTargetGdriveSubdir").value){
    $("#brTargetGdriveSubdir").value = gd.default_gdrive_subdir || "百度网盘同步";
  }
  if($("#brTargetBaiduDir") && !$("#brTargetBaiduDir").value){
    $("#brTargetBaiduDir").value = gd.default_upload_dir || "/NotebookLM_同步";
  }
  if($("#olBaseUrl") && !$("#olBaseUrl").value && ol.base_url) $("#olBaseUrl").value = ol.base_url;
  if($("#olBaiduMount") && !$("#olBaiduMount").value) $("#olBaiduMount").value = ol.baidu_mount || "/baidu";
  if($("#olGdriveMount") && !$("#olGdriveMount").value) $("#olGdriveMount").value = ol.gdrive_mount || "/gdrive";
  const olPill = $("#brOpenlistStatusPill");
  if(olPill && !ol.configured){
    olPill.className = "pill p-gray"; olPill.textContent = "未配置";
  }
}

function renderBaiduNotLoggedIn(){
  STATE.bridge.baiduItems = [];
  $("#brBaiduPathLabel").textContent = "/";
  $("#brBaiduBody").innerHTML = '<tr><td colspan="3" class="empty">请先在上方登录百度网盘后浏览云端文件</td></tr>';
}

function _showBaiduCmdFallbackModal(r, label){
  const dlUrl = r.script_download_url || `/api/bridge/auth/login-script.cmd?browser=${encodeURIComponent(r.browser || "chrome")}`;
  showModal(`<h3>☁️ 百度网盘桌面扫码登录 (${esc(label)})</h3>
    <div class="hint" style="margin-bottom:10px;color:var(--amber)">
      ⚠️ ${esc(r.message || "当前服务处于隔离桌面，直接拉起的浏览器无法在您的桌面显示。")}
    </div>
    <div class="card-box" style="margin-bottom:10px;background:#faf8f3">
      <div style="font-weight:700;margin-bottom:6px">一步解决：在您的真实桌面打开独立 ${esc(label)} 扫码</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px">
        <a class="btn primary" href="${esc(dlUrl)}" download style="text-decoration:none">📥 下载 login_baidupan.cmd 并双击运行</a>
        <button class="btn" onclick="syncBaiduCdp().then(()=>closeModal()).catch(()=>{})">⚡ 我已扫码登录，立即同步</button>
      </div>
      <div class="hint" style="margin-bottom:4px">或在 Windows CMD 中复制执行：</div>
      <div style="display:flex;gap:6px;align-items:center">
        <input type="text" class="mono" readonly value="${esc(r.manual_cmd || "")}" style="flex:1;padding:5px 8px;border:1px solid var(--line);border-radius:6px;background:#fff;font-size:11.5px" onclick="this.select()">
        <button class="btn sm" type="button" onclick="copyTextValue(decodeURIComponent('${encodeURIComponent(r.manual_cmd || "").replaceAll("\u0027","%27")}'))">📋 复制命令</button>
      </div>
    </div>
    <div class="modal-actions"><button class="btn" onclick="closeModal()">关闭</button></div>`);
}
async function openBaiduBrowserLogin(browser="chrome"){
  try{
    const r = await api("/api/bridge/auth/open-browser", {method:"POST", body:JSON.stringify({browser})});
    const label = r.browser === "edge" ? "Edge" : "Chrome";
    if((r.desktop_isolated && !r.already_running) || !r.cdp_ready){
      _showBaiduCmdFallbackModal(r, label);
      return;
    }
    toast(`已打开专属 ${label} (:${r.cdp_port})，请在窗口扫码或登录 pan.baidu.com，完成后点击「同步浏览器登录态」`);
  }catch(e){ toast(e.message, true); }
}
async function launchBaiduCmdLogin(browser="chrome"){
  try{
    const r = await api("/api/bridge/auth/launch-cmd-login", {method:"POST", body:JSON.stringify({browser})});
    const label = r.browser === "edge" ? "Edge" : "Chrome";
    if(r.launched){
      toast(`已打开桌面 CMD + ${label} 登录终端，扫码后按 CMD 提示同步即可`);
    }else{
      _showBaiduCmdFallbackModal(r, label);
    }
  }catch(e){ toast(e.message, true); }
}

async function syncBaiduCdp(){
  toast("正在从专属浏览器同步百度网盘会话…");
  try{
    await api("/api/bridge/auth/sync-cdp", {method:"POST"});
    toast("百度网盘登录态同步成功");
    await loadBridge();
  }catch(e){ toast(e.message, true); }
}

function openBaiduCookieModal(){
  showModal(`<h3>📋 导入百度网盘 Cookie / cURL</h3>
    <div class="hint" style="margin-bottom:8px">
      在日常浏览器打开 <span class="mono">https://pan.baidu.com/disk/main</span> → 按 <b class="mono">F12</b> → Network → 右键任意 pan.baidu.com 请求选 <b>Copy as cURL (bash)</b> 粘贴下方，或直接粘贴含 <b class="mono">BDUSS=</b> 的 Cookie 字符串：
    </div>
    <div class="form-grid">
      <label class="full">cURL / Cookie 字符串
        <textarea id="mBaiduCookie" rows="4" class="mono" placeholder="BDUSS=...; STOKEN=... 或完整 curl 命令"></textarea>
      </label>
      <label class="full">可选：单独补充 STOKEN（写入/目录操作需要）
        <input id="mBaiduStoken" class="mono" placeholder="如 cURL 中已包含 STOKEN 可留空">
      </label>
    </div>
    <div class="modal-actions">
      <button class="btn" onclick="closeModal()">取消</button>
      <button class="btn primary" onclick="submitBaiduCookie()">⚡ 解析导入并校验</button>
    </div>`);
}

async function submitBaiduCookie(){
  const raw_input = ($("#mBaiduCookie") && $("#mBaiduCookie").value || "").trim();
  const stoken = ($("#mBaiduStoken") && $("#mBaiduStoken").value || "").trim();
  if(!raw_input) return toast("请输入 cURL 或 Cookie 字符串", true);
  try{
    await api("/api/bridge/auth/cookie", {method:"POST", body:JSON.stringify({raw_input, stoken})});
    closeModal();
    toast("百度网盘凭据导入并验证成功");
    await loadBridge();
  }catch(e){ toast(e.message, true); }
}

async function logoutBaidu(){
  if(!confirm("确定清空本地保存的百度网盘会话凭据吗？")) return;
  try{
    await api("/api/bridge/auth/logout", {method:"POST"});
    STATE.bridge.selectedBaidu.clear();
    updateBridgeSelCounts();
    await loadBridge();
    toast("已退出百度网盘登录");
  }catch(e){ toast(e.message, true); }
}

async function pickBridgeGdriveFolder(){
  const initDir = STATE.settings.drive_library_root || "";
  const applyPickedRoot = async (pickedPath) => {
    if(!pickedPath) return;
    await api("/api/settings", {method:"PUT", body:JSON.stringify({updates:{drive_library_root: pickedPath}})});
    await Promise.all([refreshAll(), loadWorkspaceTree(), loadBridge()]);
    toast("已将 Google 云盘目录切换为: " + pickedPath);
  };
  const openFallback = () => openWebFolderPickerModal({
    title: "选择 Google 云盘根目录",
    mode: "abs_path",
    rootKind: "drive_library",
    showMounts: true,
    initialAbsPath: initDir,
    onSelect: applyPickedRoot,
  });
  try{
    const r = await api("/api/system/pick-folder", {method:"POST", body:JSON.stringify({initial_dir:initDir || null, title:"选择 Google 云盘根目录"})});
    if(r.fallback_web_picker || r.desktop_isolated){
      await openFallback();
      return;
    }
    if(r.canceled || !r.path) return;
    await applyPickedRoot(r.path);
  }catch(e){
    await openFallback();
  }
}

function updateBridgeSelCounts(){
  if($("#brBaiduSelCount")) $("#brBaiduSelCount").textContent = STATE.bridge.selectedBaidu.size;
  if($("#brGdriveSelCount")) $("#brGdriveSelCount").textContent = STATE.bridge.selectedGdrive.size;
  updateColabImportBadge();
}

function clearBridgeSelections(){
  STATE.bridge.selectedBaidu.clear();
  STATE.bridge.selectedGdrive.clear();
  updateBridgeSelCounts();
  renderBaiduItems();
  renderGdriveItems();
}

async function loadBaiduFiles(path=null){
  if(path !== null) STATE.bridge.baiduPath = path;
  $("#brBaiduPathLabel").textContent = STATE.bridge.baiduPath || "/";
  try{
    const r = await api(`/api/bridge/baidu/files?path=${encodeURIComponent(STATE.bridge.baiduPath || "/")}`);
    STATE.bridge.baiduItems = r.items || [];
    renderBaiduItems();
  }catch(e){
    $("#brBaiduBody").innerHTML = `<tr><td colspan="3" class="empty">${esc(e.message)}</td></tr>`;
  }
}

async function searchBaiduFiles(){
  const kw = ($("#brBaiduSearch") && $("#brBaiduSearch").value || "").trim();
  if(!kw) return loadBaiduFiles();
  try{
    const r = await api(`/api/bridge/baidu/search?keyword=${encodeURIComponent(kw)}&dir_path=${encodeURIComponent(STATE.bridge.baiduPath || "/")}`);
    STATE.bridge.baiduItems = r.items || [];
    renderBaiduItems();
    toast(`百度网盘搜到 ${STATE.bridge.baiduItems.length} 项`);
  }catch(e){ toast(e.message, true); }
}

function navBaidu(p){ loadBaiduFiles(p); }
function navBaiduUp(){
  const cur = STATE.bridge.baiduPath || "/";
  if(cur === "/") return;
  const parts = cur.split("/").filter(Boolean);
  parts.pop();
  loadBaiduFiles("/" + parts.join("/"));
}

async function mkdirBaidu(){
  const name = prompt("在当前百度网盘目录下新建文件夹名称:", "");
  if(!name || !name.trim()) return;
  const cur = (STATE.bridge.baiduPath || "/").replace(/\/+$/, "");
  const full = (cur ? cur : "") + "/" + name.trim().replace(/[\\/]+/g, "_");
  try{
    await api("/api/bridge/baidu/mkdir", {method:"POST", body:JSON.stringify({path:full})});
    toast("已创建百度网盘目录: " + full);
    await loadBaiduFiles();
  }catch(e){ toast(e.message, true); }
}

function toggleBaiduSel(path, checked){
  if(checked) STATE.bridge.selectedBaidu.add(path);
  else STATE.bridge.selectedBaidu.delete(path);
  updateBridgeSelCounts();
}

function renderBaiduItems(){
  const items = STATE.bridge.baiduItems || [];
  const tb = $("#brBaiduBody");
  if(!tb) return;
  if(!items.length){
    tb.innerHTML = '<tr><td colspan="3" class="empty">当前目录为空</td></tr>';
    return;
  }
  tb.innerHTML = items.map(it => {
    const enc = encodeURIComponent(it.path);
    const chk = STATE.bridge.selectedBaidu.has(it.path) ? "checked" : "";
    return `<tr>
      <td><input type="checkbox" ${chk} onchange="toggleBaiduSel(decodeURIComponent('${enc}'), this.checked)"></td>
      <td style="word-break:break-all">${it.isdir ? `<button class="link" onclick="navBaidu(decodeURIComponent('${enc}'))">📁 ${esc(it.name)}</button>` : "📄 " + esc(it.name)}</td>
      <td class="num">${it.isdir ? '<span class="hint">文件夹</span>' : fmtBytes(it.size)}</td>
    </tr>`;
  }).join("");
}

function switchGdriveRoot(){
  STATE.bridge.gdriveRoot = ($("#brGdriveRootSel") && $("#brGdriveRootSel").value) || "drive_library";
  STATE.bridge.gdriveSubpath = "";
  loadGdriveBridge();
}
function navGdrive(sub){ STATE.bridge.gdriveSubpath = sub; loadGdriveBridge(); }
function navGdriveUp(){
  if(!STATE.bridge.gdriveSubpath) return;
  const parts = STATE.bridge.gdriveSubpath.split(/[\\/]+/).filter(Boolean);
  parts.pop();
  STATE.bridge.gdriveSubpath = parts.join("/");
  loadGdriveBridge();
}
function toggleGdriveSel(path, checked){
  if(checked) STATE.bridge.selectedGdrive.add(path);
  else STATE.bridge.selectedGdrive.delete(path);
  updateBridgeSelCounts();
}

async function loadGdriveBridge(){
  try{
    const r = await api(`/api/bridge/gdrive/browse?root=${encodeURIComponent(STATE.bridge.gdriveRoot)}&subpath=${encodeURIComponent(STATE.bridge.gdriveSubpath)}`);
    STATE.bridge.gdriveItems = r.entries || [];
    $("#brGdrivePathLabel").textContent = (r.current_path || r.root || "/") + (r.exists ? "" : " (未挂载或不存在)");
    renderGdriveItems();
  }catch(e){
    $("#brGdriveBody").innerHTML = `<tr><td colspan="3" class="empty">${esc(e.message)}</td></tr>`;
  }
}

function renderGdriveItems(){
  const items = STATE.bridge.gdriveItems || [];
  const tb = $("#brGdriveBody");
  if(!tb) return;
  if(!items.length){
    tb.innerHTML = '<tr><td colspan="3" class="empty">目录为空或尚未挂载</td></tr>';
    return;
  }
  tb.innerHTML = items.map(it => {
    const encPath = encodeURIComponent(it.path);
    const encRel = encodeURIComponent(it.relative_path);
    const chk = STATE.bridge.selectedGdrive.has(it.path) ? "checked" : "";
    return `<tr>
      <td><input type="checkbox" ${chk} onchange="toggleGdriveSel(decodeURIComponent('${encPath}'), this.checked)"></td>
      <td style="word-break:break-all">${it.is_dir ? `<button class="link" onclick="navGdrive(decodeURIComponent('${encRel}'))">📁 ${esc(it.name)}</button>` : "📄 " + esc(it.name)}</td>
      <td class="num">${it.is_dir ? '<span class="hint">文件夹</span>' : fmtBytes(it.size_bytes)}</td>
    </tr>`;
  }).join("");
}

async function startBaiduToGDrive(){
  const source_paths = Array.from(STATE.bridge.selectedBaidu);
  if(!source_paths.length) return toast("请先在左侧百度网盘勾选至少 1 个文件或文件夹", true);
  const delAfter = Boolean($("#brDeleteAfter") && $("#brDeleteAfter").checked);
  if(delAfter && !confirm("⚠️ 您勾选了「迁移后删百度源文件」！确认同步完成后永久删除这 " + source_paths.length + " 项百度原文件吗？")) return;
  const gdrive_subdir = ($("#brTargetGdriveSubdir") && $("#brTargetGdriveSubdir").value || "").trim();
  const autoTopicRaw = $("#brAutoTopicSel") ? $("#brAutoTopicSel").value : "";
  try{
    const r = await api("/api/bridge/jobs/baidu-to-gdrive", {
      method:"POST",
      body:JSON.stringify({
        source_paths,
        gdrive_subdir,
        preserve_tree: Boolean($("#brPreserveTree") && $("#brPreserveTree").checked),
        skip_existing: Boolean($("#brSkipExisting") && $("#brSkipExisting").checked),
        delete_after_sync: delAfter,
        auto_ingest_topic_id: autoTopicRaw ? Number(autoTopicRaw) : null
      })
    });
    toast(`已启动迁移任务 ${r.job_id}（百度 ➔ Google）`);
    STATE.bridge.selectedBaidu.clear();
    updateBridgeSelCounts();
    renderBaiduItems();
    await loadBridgeJobs();
  }catch(e){ toast(e.message, true); }
}

async function copyBaiduDirectRules(){
  const dp = STATE.bridge.status && STATE.bridge.status.baidu && STATE.bridge.status.baidu.connectivity;
  const rules = (dp && dp.direct_rules && dp.direct_rules.length)
    ? dp.direct_rules
    : ["DOMAIN-SUFFIX,baidupcs.com,DIRECT","DOMAIN-SUFFIX,pcs.baidu.com,DIRECT","DOMAIN-SUFFIX,pan.baidu.com,DIRECT","DOMAIN-SUFFIX,baidu.com,DIRECT"];
  await copyTextValue(rules.map(r => "- " + r).join("\n"));
  toast("已复制 Clash/Mihomo 百度直连分流规则");
}

async function toggleBaiduDirectConnect(enabled){
  try{
    const r = await api("/api/bridge/settings/direct-connect", {method:"POST", body:JSON.stringify({direct_connect: Boolean(enabled)})});
    if(STATE.bridge.status && STATE.bridge.status.baidu){
      STATE.bridge.status.baidu.direct_connect = r.direct_connect;
      STATE.bridge.status.baidu.connectivity = r.connectivity;
      renderBridgeStatus(STATE.bridge.status);
    }
    toast(r.direct_connect ? "已启用本机百度直连模式" : "已切换为跟随系统代理");
  }catch(e){ toast(e.message, true); }
}

async function openColabBridgeModal(direction="baidu_to_gdrive"){
  const source_paths = direction === "baidu_to_gdrive"
    ? Array.from(STATE.bridge.selectedBaidu)
    : Array.from(STATE.bridge.selectedGdrive);
  if(!source_paths.length){
    return toast(direction === "baidu_to_gdrive" ? "请先在左侧百度网盘勾选至少 1 个文件或目录" : "请先在右侧 Google 云盘勾选至少 1 个文件或目录", true);
  }
  const target_dir = direction === "baidu_to_gdrive"
    ? (($("#brTargetGdriveSubdir") && $("#brTargetGdriveSubdir").value) || "百度网盘同步").trim()
    : (($("#brTargetBaiduDir") && $("#brTargetBaiduDir").value) || "/NotebookLM_同步").trim();
  try{
    const r = await api("/api/bridge/colab/generate", {
      method: "POST",
      body: JSON.stringify({
        direction,
        source_paths,
        target_dir,
        preserve_tree: Boolean($("#brPreserveTree") && $("#brPreserveTree").checked),
        skip_existing: Boolean($("#brSkipExisting") && $("#brSkipExisting").checked),
        workers: 4,
        parallel_ranges: 4,
        save_to_gdrive: true
      })
    });
    const encSaved = encodeURIComponent(r.saved_path || "");
    showModal(`<h3>📓 Google Colab Ultra 零流量云端迁移脚本（${direction === "baidu_to_gdrive" ? "百度 SVIP10 ➔ Google 云盘" : "Google 云盘 ➔ 百度"}）</h3>
      <div class="hint" style="margin-bottom:8px">
        已生成 <code>.ipynb</code>（共 ${r.cell_count} 个单元）。${r.saved_path ? "已保存到云盘中枢目录。" : "尚未取得本地文件路径。"}
      </div>
      <div class="card-box" style="background:#faf8f3;margin-bottom:10px">
        <div class="mono" style="word-break:break-all;font-size:12px;margin-bottom:8px">${esc(r.saved_path || r.filename)}</div>
        <div style="display:flex;gap:7px;flex-wrap:wrap">
          ${/^\/api\/bridge\/colab\/download\/[^/?#\\]+\.ipynb$/i.test(r.download_url || "")
            ? `<a class="btn primary sm" href="${esc(r.download_url)}" download style="text-decoration:none">⬇️ 下载 .ipynb</a>` : ""}
          ${r.saved_path ? `<button class="btn sm" onclick="revealPath(decodeURIComponent('${encSaved}'))">📁 资源管理器定位</button>` : ""}
          <button class="btn sm" onclick="copyColabBaiduCookie()">🔑 复制百度 Cookie (存为 BAIDU_COOKIE)</button>
          <a class="btn sm" href="https://colab.research.google.com/" target="_blank" rel="noopener" style="text-decoration:none">↗ 打开 Google Colab</a>
        </div>
      </div>
      <ol class="guide-list" style="margin-bottom:10px">
        <li>打开上方的 <b>Google Colab</b>（Ultra 用户拥有 1000 积分），从 <b>Google 云盘 / 上传 .ipynb</b> 打开刚才生成的笔记本（位于 <code>NLM_Hub/04_Colab_Jobs/</code>）；</li>
        <li>点击上方的 <b>🔑 复制百度 Cookie</b>，在 Colab 左侧 <b>🔑 Secrets（密钥）</b> 新增 <code>BAIDU_COOKIE</code> 并打开授权开关；</li>
        <li>点击 Colab「全部运行」即可利用 Google 机房内网直写你的 Google Drive（0 本机带宽 / 0 VPN 流量）；完成后直接在 <b>NotebookLM → Add source → Google Drive</b> 载入文件！</li>
      </ol>
      <details>
        <summary class="hint" style="cursor:pointer">查看核心 Python 流式传输脚本预览</summary>
        <pre class="code-pre" style="max-height:240px">${esc((r.script_preview || "").slice(0, 4000))}</pre>
      </details>
      <div class="modal-actions"><button class="btn" onclick="closeModal()">关闭</button></div>`, true);
  }catch(e){ toast(e.message, true); }
}

async function copyColabBaiduCookie(){
  try{
    const r = await api("/api/bridge/colab/cookie-header", {method:"POST"});
    await copyTextValue(r.cookie_header || "");
    toast("已复制百度 Cookie，请在 Colab 左侧 Secrets 存为 BAIDU_COOKIE");
  }catch(e){ toast(e.message, true); }
}

async function saveOpenlistConfig(){
  const base_url = ($("#olBaseUrl") && $("#olBaseUrl").value || "").trim();
  const token = ($("#olToken") && $("#olToken").value || "").trim();
  const baidu_mount = ($("#olBaiduMount") && $("#olBaiduMount").value || "/baidu").trim();
  const gdrive_mount = ($("#olGdriveMount") && $("#olGdriveMount").value || "/gdrive").trim();
  try{
    const r = await api("/api/bridge/openlist/config", {
      method: "POST",
      body: JSON.stringify({base_url, token, baidu_mount, gdrive_mount})
    });
    if($("#olToken")) $("#olToken").value = "";
    const pill = $("#brOpenlistStatusPill");
    if(pill){
      if(!r.configured){ pill.className = "pill p-gray"; pill.textContent = "未配置"; }
      else if(r.ping && r.ping.reachable){ pill.className = "pill p-green"; pill.textContent = "在线 (" + (r.ping.mounts || []).length + " 挂载)"; }
      else{ pill.className = "pill p-red"; pill.textContent = "连接失败"; }
    }
    if(r.ping && r.ping.reachable){
      toast("OpenList 配置已保存并连通！发现挂载点: " + (r.ping.mounts || []).join(", "));
      loadOpenlistStatus();
    }else if(r.configured){
      toast("配置已保存，但连通测试失败: " + ((r.ping && r.ping.error) || "不可达"), true);
    }else{
      toast("已清空 OpenList 配置");
    }
  }catch(e){ toast(e.message, true); }
}

async function loadOpenlistStatus(){
  try{
    const r = await api("/api/bridge/openlist/status");
    const pill = $("#brOpenlistStatusPill");
    if(pill){
      if(!r.configured){ pill.className = "pill p-gray"; pill.textContent = "未配置"; }
      else if(r.reachable){ pill.className = "pill p-green"; pill.textContent = "在线 (" + (r.mounts || []).length + " 挂载)"; }
      else{ pill.className = "pill p-red"; pill.textContent = "不可达"; }
    }
    const wrap = $("#olTasksWrap");
    if(wrap){
      const undone = (r.tasks && r.tasks.undone) || [];
      const done = (r.tasks && r.tasks.done) || [];
      if(r.error){
        wrap.innerHTML = `<div class="hint" style="color:var(--red)">OpenList 连接错误: ${esc(r.error)}</div>`;
      }else if(undone.length || done.length){
        wrap.innerHTML = `<div class="hint">OpenList 进行中任务: <b>${undone.length}</b> · 已完成最近任务: <b>${done.length}</b></div>`;
      }else if(r.configured){
        wrap.innerHTML = `<div class="hint">挂载目录: ${(r.mounts || []).map(m => `<code>${esc(m)}</code>`).join(" ") || "无"}</div>`;
      }
    }
    const pre = $("#olRclonePre");
    if(pre && r.rclone_example){
      pre.style.display = "block";
      pre.textContent = "# 如需命令行跑 TB 级 WebDAV 同步（无需本机中转可挂到 VPS）：\n" + r.rclone_example;
    }
  }catch(_){}
}

async function startOpenlistCopy(direction="baidu_to_gdrive"){
  const source_paths = direction === "baidu_to_gdrive"
    ? Array.from(STATE.bridge.selectedBaidu)
    : Array.from(STATE.bridge.selectedGdrive);
  if(!source_paths.length){
    return toast(direction === "baidu_to_gdrive" ? "请先在左侧百度网盘勾选至少 1 项" : "请先在右侧 Google 云盘勾选至少 1 项", true);
  }
  const target_subdir = direction === "baidu_to_gdrive"
    ? (($("#brTargetGdriveSubdir") && $("#brTargetGdriveSubdir").value) || "百度网盘同步").trim()
    : (($("#brTargetBaiduDir") && $("#brTargetBaiduDir").value) || "/NotebookLM_同步").trim();
  try{
    const r = await api("/api/bridge/openlist/copy", {
      method: "POST",
      body: JSON.stringify({direction, source_paths, target_subdir})
    });
    toast(`已向远端 OpenList 下发 ${r.dispatched.length} 组云端复制任务 -> ${r.dst_dir}`);
    if($("#brOpenlistDetails")) $("#brOpenlistDetails").open = true;
    const pre = $("#olRclonePre");
    if(pre && r.rclone_command){
      pre.style.display = "block";
      pre.textContent = "# 若需极速 Rclone WebDAV 重试/校验命令：\n" + r.rclone_command;
    }
    loadOpenlistStatus();
  }catch(e){ toast(e.message, true); }
}

async function startGDriveToBaidu(){
  const local_paths = Array.from(STATE.bridge.selectedGdrive);
  if(!local_paths.length) return toast("请先在右侧 Google 云盘勾选至少 1 个文件或文件夹", true);
  const baidu_target_dir = ($("#brTargetBaiduDir") && $("#brTargetBaiduDir").value || "/NotebookLM_同步").trim();
  try{
    const r = await api("/api/bridge/jobs/gdrive-to-baidu", {
      method:"POST",
      body:JSON.stringify({
        local_paths,
        baidu_target_dir,
        preserve_tree: Boolean($("#brPreserveTree") && $("#brPreserveTree").checked),
        skip_existing: Boolean($("#brSkipExisting") && $("#brSkipExisting").checked)
      })
    });
    toast(`已启动反向上传任务 ${r.job_id}（Google ➔ 百度）`);
    STATE.bridge.selectedGdrive.clear();
    updateBridgeSelCounts();
    renderGdriveItems();
    await loadBridgeJobs();
  }catch(e){ toast(e.message, true); }
}

function bridgeStatusPill(st){
  const map = {
    queued:["排队中","p-blue"], scanning:["扫描中","p-blue"], running:["传输中","p-green"],
    completed:["已完成","p-green"], partial_failed:["部分失败","p-amber"],
    failed:["失败","p-red"], cancelled:["已取消","p-gray"], interrupted:["重启中断","p-amber"]
  };
  const [lbl, cls] = map[st] || [st || "未知", "p-gray"];
  return `<span class="pill ${cls}">${esc(lbl)}</span>`;
}

async function loadBridgeJobs(){
  try{
    const r = await api("/api/bridge/jobs?limit=30");
    STATE.bridge.jobs = r.jobs || [];
    renderBridgeJobs();
    const hasActive = STATE.bridge.jobs.some(j => ["queued","scanning","running"].includes(j.status));
    if(hasActive && !STATE.bridge.timer){
      STATE.bridge.timer = setInterval(loadBridgeJobs, 2200);
    }else if(!hasActive && STATE.bridge.timer){
      clearInterval(STATE.bridge.timer);
      STATE.bridge.timer = null;
      if($("#panelBridge") && $("#panelBridge").classList.contains("show")){
        loadGdriveBridge();
      }
      refreshAll();
    }
  }catch(_){}
}

function renderBridgeJobs(){
  const tb = $("#brJobsBody");
  if(!tb) return;
  const jobs = STATE.bridge.jobs || [];
  if(!jobs.length){
    tb.innerHTML = '<tr><td colspan="7" class="empty">暂无跨云同步任务记录</td></tr>';
    return;
  }
  tb.innerHTML = jobs.map(j => {
    const dirBadge = j.direction === "gdrive_to_baidu"
      ? '<span class="pill p-blue">Google ➔ 百度</span>'
      : '<span class="pill p-green">百度 ➔ Google</span>';
    const pct = Number(j.progress_percent || 0).toFixed(1);
    const encTarget = encodeURIComponent(j.target_dir || "");
    const active = ["queued","scanning","running"].includes(j.status);
    const canRetry = ["failed","partial_failed","cancelled","interrupted"].includes(j.status);
    return `<tr>
      <td class="mono">${esc(j.job_id)}</td>
      <td>${dirBadge}</td>
      <td class="mono" style="max-width:240px;word-break:break-all">${esc(j.target_dir)}</td>
      <td>
        <div class="prog-wrap"><div class="prog-bar" style="width:${Math.min(100, pct)}%"></div></div>
        <div class="sub mono">${pct}% · ${fmtBytes(j.transferred_bytes)} / ${fmtBytes(j.total_bytes)}</div>
      </td>
      <td class="mono">${j.completed_files}/${j.skipped_files}/${j.failed_files} (共 ${j.total_files})</td>
      <td>${bridgeStatusPill(j.status)}</td>
      <td class="ops">
        <button class="link" onclick="openBridgeJobModal(decodeURIComponent('${encodeURIComponent(j.job_id || "").replaceAll("\u0027","%27")}'))">详情</button>
        ${active ? `<button class="link danger" onclick="cancelBridgeJob(decodeURIComponent('${encodeURIComponent(j.job_id || "").replaceAll("\u0027","%27")}'))">取消</button>` : ""}
        ${canRetry ? `<button class="link" onclick="retryBridgeJob(decodeURIComponent('${encodeURIComponent(j.job_id || "").replaceAll("\u0027","%27")}'))">重试</button>` : ""}
        ${j.direction === "baidu_to_gdrive" ? `<button class="link" onclick="revealPath(decodeURIComponent('${encTarget}'))">打开目录</button>` : ""}
      </td>
    </tr>`;
  }).join("");
}

async function openBridgeJobModal(jobId){
  try{
    const j = await api(`/api/bridge/jobs/${encodeURIComponent(jobId)}`);
    const items = j.items || [];
    const rows = items.map(it => `<tr>
      <td class="mono" style="max-width:240px;word-break:break-all">${esc(it.source_path)}</td>
      <td class="mono" style="max-width:240px;word-break:break-all">${esc(it.target_path)}</td>
      <td class="num mono">${fmtBytes(it.file_size)}</td>
      <td>${bridgeStatusPill(it.status)}</td>
      <td style="color:var(--red);font-size:11.5px">${esc(it.error_message || "")}</td>
    </tr>`).join("");
    showModal(`<h3>🔎 同步任务明细 · ${esc(j.job_id)}</h3>
      <div class="hint mono" style="margin-bottom:8px">目标: ${esc(j.target_dir)} · ${bridgeStatusPill(j.status)} ${j.error_message ? " · " + esc(j.error_message) : ""}</div>
      <div class="tablebox" style="max-height:380px">
        <table style="min-width:560px">
          <thead><tr><th>源路径</th><th>目标路径</th><th class="num">大小</th><th>状态</th><th>错误</th></tr></thead>
          <tbody>${rows || '<tr><td colspan="5" class="empty">暂无文件明细</td></tr>'}</tbody>
        </table>
      </div>
      <div class="modal-actions"><button class="btn" onclick="closeModal()">关闭</button></div>`);
  }catch(e){ toast(e.message, true); }
}

async function cancelBridgeJob(jobId){
  try{ await api(`/api/bridge/jobs/${encodeURIComponent(jobId)}/cancel`, {method:"POST"}); toast("已取消任务 " + jobId); await loadBridgeJobs(); }
  catch(e){ toast(e.message, true); }
}

async function retryBridgeJob(jobId){
  try{ const r = await api(`/api/bridge/jobs/${encodeURIComponent(jobId)}/retry`, {method:"POST"}); toast("已创建重试任务 " + r.job_id); await loadBridgeJobs(); }
  catch(e){ toast(e.message, true); }
}

