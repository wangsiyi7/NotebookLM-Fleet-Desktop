let STATE = {
  accounts: [], topics: [], tasks: [], settings: {}, dashboard: null,
  officialStatus: null, officialTools: [], sys: null,
  libSubpath: "", selectedTopics: new Set(), selectedDriveFiles: new Set(),
  ws: { root: "workspace", subpath: "", q: "", entries: [], currentPath: "" },
  nb: { items: [], total: 0, limit: 36, offset: 0, summary: null, studioKind: "", viewMode: "grid" },
  bridge: {
    status: null, baiduPath: "/", baiduItems: [], selectedBaidu: new Set(),
    gdriveRoot: "drive_library", gdriveSubpath: "", gdriveItems: [], selectedGdrive: new Set(),
    jobs: [], timer: null
  },
  colab: {
    overview: null, direction: "baidu_to_gdrive", baiduPath: "/", baiduItems: [],
    gdriveRoot: "drive_library", gdriveSubpath: "", gdriveItems: [],
    selected: new Set(), jobs: [], hubFiles: [], lastSavedPath: ""
  },
  stagedFiles: new Map()
};

const OFFICIAL_TOOL_TEMPLATES = {
  list_notebooks: { pageSize: 20 },
  create_notebook: { notebook: { displayName: "Workspace Research Notebook" } },
  get_notebook: { name: "notebooks/<NOTEBOOK_ID>" },
  update_notebook: { notebook: { name: "notebooks/<NOTEBOOK_ID>", displayName: "New Name" }, updateMask: "display_name" },
  create_source: { parent: "notebooks/<NOTEBOOK_ID>", source: { displayName: "My Doc", mimeType: "text/markdown", textContent: { content: "# Hello Notebook" } } },
  get_source: { name: "notebooks/<NOTEBOOK_ID>/sources/<SOURCE_ID>" },
  list_sources: { parent: "notebooks/<NOTEBOOK_ID>", pageSize: 20 }
};

function $(s){ return document.querySelector(s); }
function esc(s){ return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c])); }
function safeHttpUrl(u){
  const s = String(u || "").trim();
  return (s.startsWith("https://") || s.startsWith("http://")) ? s : "";
}
function fileTypeIcon(entry){
  if(entry.is_dir) return "📁";
  const ext = String(entry.extension || "").toLowerCase();
  if(ext === ".md") return "📘";
  if(ext === ".pdf") return "📕";
  if([".png",".jpg",".jpeg",".gif",".webp",".bmp"].includes(ext)) return "🖼️";
  if([".mp3",".m4a",".wav",".ogg",".aac"].includes(ext)) return "🎙️";
  if([".mp4",".webm",".mov"].includes(ext)) return "🎬";
  if([".py",".js",".ts",".tsx",".jsx",".json",".yaml",".yml",".sql",".ps1",".sh",".css"].includes(ext)) return "💻";
  return "📄";
}
function renderMarkdownSafe(md){
  const text = String(md || "").replace(/\r\n/g, "\n");
  const codeBlocks = [];
  const withPlaceholders = text.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
    const idx = codeBlocks.length;
    codeBlocks.push(`<pre><code class="lang-${esc(lang)}">${esc(code)}</code></pre>`);
    return `\n@@CODEBLOCK_${idx}@@\n`;
  });
  function inlineFmt(raw){
    const codes = [];
    let s = String(raw || "").replace(/`([^`\n]+)`/g, (_, c) => {
      const idx = codes.length;
      codes.push(`<code>${esc(c)}</code>`);
      return `@@ICODE_${idx}@@`;
    });
    s = esc(s);
    s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => {
      const safe = safeHttpUrl(url.replace(/&amp;/g, "&"));
      return safe ? `<a href="${esc(safe)}" target="_blank" rel="noopener">${label}</a>` : label;
    });
    s = s.replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>");
    s = s.replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
    s = s.replace(/@@ICODE_(\d+)@@/g, (_, i) => codes[Number(i)] || "");
    return s;
  }
  const lines = withPlaceholders.split("\n");
  const out = [];
  let inUl = false, inOl = false, inTable = false;
  const closeLists = () => {
    if(inUl){ out.push("</ul>"); inUl = false; }
    if(inOl){ out.push("</ol>"); inOl = false; }
    if(inTable){ out.push("</tbody></table>"); inTable = false; }
  };
  for(const line of lines){
    const trim = line.trim();
    const cbMatch = trim.match(/^@@CODEBLOCK_(\d+)@@$/);
    if(cbMatch){ closeLists(); out.push(codeBlocks[Number(cbMatch[1])] || ""); continue; }
    if(!trim){ closeLists(); continue; }
    if(/^---+$/.test(trim)){ closeLists(); out.push("<hr style='border:none;border-top:1px solid var(--line);margin:12px 0'>"); continue; }
    const hMatch = trim.match(/^(#{1,4})\s+(.+)$/);
    if(hMatch){ closeLists(); out.push(`<h${hMatch[1].length}>${inlineFmt(hMatch[2])}</h${hMatch[1].length}>`); continue; }
    if(trim.startsWith(">")){ closeLists(); out.push(`<blockquote>${inlineFmt(trim.replace(/^>\s?/, ""))}</blockquote>`); continue; }
    if(trim.startsWith("|") && trim.endsWith("|")){
      const cells = trim.slice(1, -1).split("|").map(c => c.trim());
      if(cells.every(c => /^:?-{2,}:?$/.test(c))) continue;
      if(!inTable){
        closeLists();
        inTable = true;
        out.push(`<table><thead><tr>${cells.map(c => `<th>${inlineFmt(c)}</th>`).join("")}</tr></thead><tbody>`);
      }else{
        out.push(`<tr>${cells.map(c => `<td>${inlineFmt(c)}</td>`).join("")}</tr>`);
      }
      continue;
    }
    const ulMatch = trim.match(/^[-*+]\s+(.+)$/);
    if(ulMatch){
      if(inOl){ out.push("</ol>"); inOl = false; }
      if(inTable){ out.push("</tbody></table>"); inTable = false; }
      if(!inUl){ out.push("<ul>"); inUl = true; }
      out.push(`<li>${inlineFmt(ulMatch[1])}</li>`);
      continue;
    }
    const olMatch = trim.match(/^\d+\.\s+(.+)$/);
    if(olMatch){
      if(inUl){ out.push("</ul>"); inUl = false; }
      if(inTable){ out.push("</tbody></table>"); inTable = false; }
      if(!inOl){ out.push("<ol>"); inOl = true; }
      out.push(`<li>${inlineFmt(olMatch[1])}</li>`);
      continue;
    }
    closeLists();
    out.push(`<p>${inlineFmt(trim)}</p>`);
  }
  closeLists();
  return out.join("\n");
}
function toast(msg, isErr=false){
  const el = $("#toast");
  el.textContent = msg;
  el.className = "toast show" + (isErr ? " err" : "");
  clearTimeout(window._tt);
  window._tt = setTimeout(() => el.classList.remove("show"), 3800);
}
async function api(path, opts={}){
  const headers = opts.body instanceof FormData ? {} : {"Content-Type":"application/json"};
  const res = await fetch(path, { headers, ...opts });
  const data = await res.json().catch(() => ({}));
  if(!res.ok) throw new Error(data.detail || ("HTTP " + res.status));
  return data;
}

function fmtBytes(n){
  if(!n) return "0 B";
  if(n < 1024) return n + " B";
  if(n < 1048576) return (n/1024).toFixed(1) + " KB";
  return (n/1048576).toFixed(1) + " MB";
}
function fmtReset(iso){
  if(!iso) return "未知";
  const dt = new Date(iso);
  if(isNaN(dt)) return iso;
  const diffMs = dt.getTime() - Date.now();
  const hhmm = dt.toLocaleTimeString("zh-CN", {hour:"2-digit", minute:"2-digit", hour12:false});
  if(diffMs <= 0) return hhmm + " (即将刷新)";
  const mins = Math.round(diffMs / 60000);
  if(mins < 60) return `${hhmm} (${mins}m 后)`;
  const h = Math.floor(mins / 60), m = mins % 60;
  return `${hhmm} (${h}h${m}m 后)`;
}
function daysLeftBadge(end){
  if(!end) return '<span class="hint">—</span>';
  const a = new Date(String(end).slice(0,10) + "T00:00:00");
  const today = new Date(); today.setHours(0,0,0,0);
  if(isNaN(a)) return esc(end);
  const dl = Math.round((a - today) / 86400000);
  if(dl < 0) return `<span class="pill p-red">已到期 ${-dl} 天</span>`;
  if(dl === 0) return '<span class="pill p-red">今天到期</span>';
  if(dl <= 7) return `<span class="pill p-amber">${dl} 天</span>`;
  return `<span class="pill p-green">${dl} 天</span>`;
}
function authPill(st){
  const map = { ok:["已就绪","p-green"], unauthenticated:["待登录","p-amber"], expired:["已过期","p-red"], error:["异常","p-red"], not_configured:["未配置","p-gray"] };
  const [txt, cls] = map[st] || [st||"未知","p-gray"];
  return `<span class="pill ${cls}">${esc(txt)}</span>`;
}
function tierPill(tier){
  const map = { ultra:["ULTRA","p-gold"], pro:["PRO","p-blue"], plus:["PLUS","p-green"], free:["FREE","p-gray"] };
  const [txt, cls] = map[tier] || [tier,"p-gray"];
  return `<span class="pill ${cls}">${txt}</span>`;
}
function taskPill(st){
  const map = {
    pending:["待调度","p-blue"], waiting_quota:["等额度","p-amber"], running:["执行中","p-green"],
    deferred_later:["云端已受理","p-amber"], done:["已完成","p-green"], failed:["失败","p-red"], canceled:["已取消","p-gray"]
  };
  const [txt, cls] = map[st] || [st,"p-gray"];
  return `<span class="pill ${cls}">${txt}</span>`;
}
function barColor(rem){
  if(rem == null) return "bar-ok";
  if(rem <= 10) return "bar-crit";
  if(rem <= 30) return "bar-warn";
  return "bar-ok";
}

function toggleSidebar(){
  $("#wsSidebar").classList.toggle("collapsed");
}
function toggleSidebarWidth(){
  const sb = $("#wsSidebar");
  if(sb.classList.contains("collapsed")) sb.classList.remove("collapsed");
  sb.classList.toggle("wide");
}
function selectAllWsFiles(){
  const files = (STATE.ws.entries || []).filter(e => !e.is_dir);
  if(!files.length) return toast("当前目录暂无可选文件", true);
  let added = 0;
  for(const f of files){
    if(!STATE.stagedFiles.has(f.path)){
      STATE.stagedFiles.set(f.path, { path: f.path, name: f.name, relative_path: f.relative_path, root: STATE.ws.root });
      added++;
    }
  }
  renderBasket();
  loadWorkspaceTree();
  toast(added ? `已将当前目录 ${added} 个文件加入选材篮` : "当前目录可见文件均已在选材篮中");
}
function revealCurrentWsDir(){
  if(STATE.ws.currentPath) revealPath(STATE.ws.currentPath);
  else toast("目录路径尚未加载", true);
}

function applyKineticTheme(theme){
  const t = theme === "obsidian" ? "obsidian" : "atelier";
  document.documentElement.dataset.theme = t;
  try{ localStorage.setItem("fleet_theme", t); }catch(_){}
  const lbl = $("#themeToggleLabel");
  if(lbl) lbl.textContent = t === "obsidian" ? "暖纸主题" : "深色主题";
}

function toggleKineticTheme(){
  const next = document.documentElement.dataset.theme === "obsidian" ? "atelier" : "obsidian";
  if(document.startViewTransition){
    document.startViewTransition(() => applyKineticTheme(next));
  }else{
    applyKineticTheme(next);
  }
}

function selectColabArchStage(stage){
  const notes = {
    1: "01 本地选夹：在左侧勾选百度目录后，本机只生成一个几百字节的任务描述 JSON，完全不下载源文件。",
    2: "02 Drive 原子队列：先写隐藏 .tmp 文件再原子 replace() 到 ColabCloudRelay/queue/，杜绝云盘同步到半截残缺 JSON，且绝不含明文 Cookie。",
    3: "03 机房直拉：Google Colab 从内存中读取 Secret BAIDU_COOKIE，在 Google 机房内网直拉百度 SVIP10（大文件 4 并发 Range），0 本机宽带 / 0 VPN 流量。",
    4: "04 校验与自动切断：逐一核验目标文件精确字节数并调用 os.sync() 刷盘，写回 done/ 回执与心跳后立即执行 runtime.unassign() 释放算力。",
    5: "05 直载 NotebookLM：迁移落盘在 Google Drive 内的 PDF / Markdown / 音视频可直接在 NotebookLM 中选 Google 云盘瞬间载入。"
  };
  document.querySelectorAll(".arch-node").forEach(el => {
    el.classList.toggle("active", Number(el.dataset.stage) === Number(stage));
  });
  if($("#clArchCaption")) $("#clArchCaption").textContent = notes[stage] || notes[1];
}

function switchTab(panelId){
  FleetUI.navigate(panelId);
}

/* ================= Left Whole-Workspace Sidebar ================= */
async function switchWsRoot(rootKey){
  STATE.ws.root = rootKey;
  STATE.ws.subpath = "";
  STATE.ws.q = "";
  $("#wsSearch").value = "";
  document.querySelectorAll(".root-pill").forEach(p => p.classList.toggle("active", p.dataset.root === rootKey));
  await loadWorkspaceTree();
}
function onWsSearchInput(){
  clearTimeout(window._wsSearchT);
  window._wsSearchT = setTimeout(() => {
    STATE.ws.q = $("#wsSearch").value.trim();
    loadWorkspaceTree();
  }, 240);
}
function wsNavUp(){
  if(!STATE.ws.subpath) return;
  const parts = STATE.ws.subpath.split(/[\\/]+/).filter(Boolean);
  parts.pop();
  STATE.ws.subpath = parts.join("/");
  loadWorkspaceTree();
}
function wsNavDir(relPath){
  STATE.ws.subpath = relPath;
  STATE.ws.q = "";
  $("#wsSearch").value = "";
  loadWorkspaceTree();
}
let _wsReqSeq = 0;
let _wsAbort = null;
async function loadWorkspaceTree(){
  const listEl = $("#wsList");
  const seq = ++_wsReqSeq;
  if(_wsAbort){ try{ _wsAbort.abort(); }catch(_){} }
  _wsAbort = new AbortController();
  listEl.innerHTML = '<div class="empty">正在读取目录…</div>';
  try{
    const url = `/api/workspace/tree?root=${encodeURIComponent(STATE.ws.root)}&subpath=${encodeURIComponent(STATE.ws.subpath)}&q=${encodeURIComponent(STATE.ws.q)}`;
    const data = await api(url, { signal: _wsAbort.signal });
    if(seq !== _wsReqSeq) return;
    STATE.ws.entries = data.entries || [];
    STATE.ws.currentPath = data.current_path || data.root_path || "";
    $("#wsBreadcrumb").textContent = STATE.ws.currentPath;
    if(!data.exists){
      listEl.innerHTML = '<div class="empty">目录不存在或云盘尚未挂载</div>';
      return;
    }
    if(!STATE.ws.entries.length){
      listEl.innerHTML = '<div class="empty">当前目录为空或无匹配文件</div>';
      return;
    }
    listEl.innerHTML = STATE.ws.entries.map(e => {
      const encRel = encodeURIComponent(e.relative_path);
      const encPath = encodeURIComponent(e.path);
      const encName = encodeURIComponent(e.name);
      if(e.is_dir){
        return `<div class="ws-row">
          <span style="width:16px;text-align:center">📁</span>
          <span class="ws-name dir" title="${esc(e.relative_path)}" onclick="wsNavDir(decodeURIComponent('${encRel}'))">${esc(e.name)}</span>
          <span class="ws-meta">目录</span>
        </div>`;
      }
      const checked = STATE.stagedFiles.has(e.path) ? "checked" : "";
      const icon = fileTypeIcon(e);
      return `<div class="ws-row">
        <input type="checkbox" ${checked} onchange="toggleStageFile(decodeURIComponent('${encPath}'), decodeURIComponent('${encName}'), decodeURIComponent('${encRel}'), this.checked)">
        <span class="ws-name" title="${esc(e.relative_path)}" onclick="previewWsFile(decodeURIComponent('${encRel}'))">${icon} ${esc(e.name)}</span>
        <span class="ws-meta">${fmtBytes(e.size_bytes)}</span>
        <button class="ws-eye" title="阅读/预览内容" onclick="previewWsFile(decodeURIComponent('${encRel}'))">预览</button>
      </div>`;
    }).join("");
  }catch(err){
    if(err && err.name === "AbortError") return;
    if(seq !== _wsReqSeq) return;
    listEl.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
  }
}

function toggleStageFile(fullPath, name, relPath, checked){
  if(checked){
    STATE.stagedFiles.set(fullPath, { path: fullPath, name, relative_path: relPath, root: STATE.ws.root });
  }else{
    STATE.stagedFiles.delete(fullPath);
  }
  renderBasket();
}
function removeStagedFile(fullPath){
  STATE.stagedFiles.delete(fullPath);
  renderBasket();
  loadWorkspaceTree();
}
function clearBasket(){
  STATE.stagedFiles.clear();
  renderBasket();
  loadWorkspaceTree();
}
function renderBasket(){
  const items = Array.from(STATE.stagedFiles.values());
  $("#basketCount").textContent = items.length;
  const chipHtml = items.length
    ? items.map(f => `<span class="b-chip" title="${esc(f.path)}"><span>${esc(f.name)}</span><button onclick="removeStagedFile(decodeURIComponent('${encodeURIComponent(f.path).replaceAll("\u0027","%27")}'))">×</button></span>`).join("")
    : '<span class="hint">勾选上方文件即可直接调取</span>';
  $("#basketChips").innerHTML = chipHtml;

  const qaCount = $("#qaStagedCount");
  const qaChips = $("#qaStagedChips");
  if(qaCount) qaCount.textContent = items.length;
  if(qaChips) qaChips.innerHTML = items.length ? chipHtml : '<span class="hint">可在左侧工作目录勾选任意文件</span>';
}

window._previewMdMode = "rendered";
function renderFileModalBody(d){
  const kind = d.preview_kind || (d.is_binary ? "binary" : "text");
  const rawUrl = d.raw_url || "";
  if(kind === "image" && rawUrl){
    return `<div class="media-box"><img src="${esc(rawUrl)}" alt="${esc(d.name)}"></div>`;
  }
  if(kind === "pdf" && rawUrl){
    return `<iframe src="${esc(rawUrl)}" style="width:100%;height:68vh;border:1px solid var(--line);border-radius:8px;background:#fff"></iframe>`;
  }
  if(kind === "audio" && rawUrl){
    return `<div style="padding:26px 16px;background:#faf8f3;border:1px solid var(--line);border-radius:10px;text-align:center">
      <div style="font-weight:700;margin-bottom:12px">🎙️ ${esc(d.name)}</div>
      <audio controls style="width:100%" src="${esc(rawUrl)}"></audio>
    </div>`;
  }
  if(kind === "video" && rawUrl){
    return `<div class="media-box"><video controls style="max-width:100%;max-height:66vh" src="${esc(rawUrl)}"></video></div>`;
  }
  if(kind === "markdown"){
    if(window._previewMdMode === "raw"){
      return `<pre class="code-pre" style="max-height:66vh">${esc(d.content)}</pre>`;
    }
    return `<div class="md-view">${renderMarkdownSafe(d.content)}</div>`;
  }
  return `<pre class="code-pre" style="max-height:66vh">${esc(d.content)}</pre>`;
}
function toggleMdPreviewMode(){
  window._previewMdMode = (window._previewMdMode === "rendered") ? "raw" : "rendered";
  const d = window._lastPreviewDoc;
  if(!d) return;
  const wrap = $("#wsPreviewBodyWrap");
  if(wrap) wrap.innerHTML = renderFileModalBody(d);
  const btn = $("#btnToggleMdMode");
  if(btn) btn.textContent = (window._previewMdMode === "rendered") ? "📝 切换原始文本" : "📖 切换排版阅读";
}
async function previewWsFile(relPath){
  try{
    const d = await api(`/api/workspace/preview?root=${encodeURIComponent(STATE.ws.root)}&subpath=${encodeURIComponent(relPath)}`);
    window._lastPreviewDoc = d;
    window._previewMdMode = "rendered";
    const encPath = encodeURIComponent(d.full_path);
    const encName = encodeURIComponent(d.name);
    const encRel = encodeURIComponent(relPath);
    const isMd = d.preview_kind === "markdown";
    const hasTextCopy = !d.is_binary && typeof d.content === "string";
    showModal(`<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:8px">
        <h3 style="margin:0">📄 内容阅读器 · ${esc(d.name)}</h3>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          ${isMd ? `<button class="btn sm" id="btnToggleMdMode" onclick="toggleMdPreviewMode()">📝 切换原始文本</button>` : ""}
          ${hasTextCopy ? `<button class="btn sm" onclick="copyTextValue(window._lastPreviewDoc ? window._lastPreviewDoc.content : '')">📋 复制全文</button>` : ""}
          <button class="btn sm" onclick="revealPath(decodeURIComponent('${encPath}'))">📁 打开位置</button>
        </div>
      </div>
      <div class="hint mono" style="margin-bottom:8px;word-break:break-all">${esc(d.full_path)} · ${fmtBytes(d.size_bytes)} · ${esc(d.mime_type)} ${d.truncated ? "(文本预览截取前 64KB)" : ""}</div>
      <div id="wsPreviewBodyWrap">${renderFileModalBody(d)}</div>
      <div class="modal-actions">
        <button class="btn" onclick="closeModal()">关闭 (Esc)</button>
        <button class="btn primary" onclick="toggleStageFile(decodeURIComponent('${encPath}'), decodeURIComponent('${encName}'), decodeURIComponent('${encRel}'), true); loadWorkspaceTree(); closeModal(); toast('已加入选材篮')">＋ 加入选材篮</button>
      </div>`, true);
  }catch(e){ toast(e.message, true); }
}

function sendBasketToLab(){
  if(!STATE.stagedFiles.size) return toast("请先在左侧工作目录勾选至少 1 个文件", true);
  switchTab("panelLab");
  renderBasket();
  $("#labQuickAddBox").scrollIntoView({ behavior:"smooth", block:"start" });
  toast(`已携带 ${STATE.stagedFiles.size} 份资料进入官方 API & MCP 实验室`);
}

function sendBasketToTopic(){
  if(!STATE.stagedFiles.size) return toast("请先在左侧工作目录勾选至少 1 个文件", true);
  if(!STATE.topics.length){
    switchTab("panelTopics");
    return toast("请先新建一个学习主题后再导入", true);
  }
  const opts = STATE.topics.map(t => `<option value="${t.id}">${esc(t.name)}</option>`).join("");
  showModal(`<h3>📥 导入 ${STATE.stagedFiles.size} 份工作区资料到学习主题</h3>
    <div class="form-grid">
      <label class="full">选择目标主题
        <select id="basketTopicSel">${opts}</select>
      </label>
    </div>
    <div class="modal-actions">
      <button class="btn" onclick="closeModal()">取消</button>
      <button class="btn primary" onclick="confirmBasketToTopic()">加入导入队列</button>
    </div>`);
}
async function confirmBasketToTopic(){
  const topicId = Number($("#basketTopicSel").value);
  const files = Array.from(STATE.stagedFiles.keys());
  try{
    const r = await api(`/api/topics/${topicId}/ingest`, {method:"POST", body:JSON.stringify({file_paths:files})});
    closeModal();
    await refreshAll();
    toast(`已排入 ${r.created_count} 个导入任务`);
  }catch(e){ toast(e.message, true); }
}

