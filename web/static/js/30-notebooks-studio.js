/* ================= Notebook Panorama & Studio Proportions ================= */
const notebookSelection = new Map();
function renderNotebookSelection(){
  const total = notebookSelection.size;
  $("#nbGenerateBatch").textContent = "批量生成（" + total + "）";
  $("#nbGenerateBatch").disabled = !total;
  $("#nbResearch").disabled = total !== 1;
  $("#nbBrowser").disabled = total !== 1;
}
function selectNotebookPage(){
  for(const nb of STATE.nb.items){
    if(notebookSelection.size >= 50) break;
    if(!["unknown","viewer"].includes(nb.role)) notebookSelection.set(nb.id, nb);
  }
  renderNotebooks();
}
function openNotebookBatch(){
  const books = [...notebookSelection.values()];
  const kinds = [["cinematic_video","电影级视频"],["video","讲解视频"],["audio","音频"],["slide_deck","幻灯片"],["quiz","测验"],["flashcards","闪卡"],["infographic","信息图"],["mind_map","思维导图"],["report","报告"],["study_guide","学习指南"],["chat","依据来源生成文字"],["browser_site","交互 Site（专属浏览器）"]];
  showModal(
    '<h3>批量生成 · ' + books.length + ' 本</h3>' +
    '<p class="hint">使用每本所属账号与全部来源。Studio 任务提交后在云端渲染。</p>' +
    '<div class="toolbar">' + kinds.map(([key,label]) =>
      '<label class="check-inline"><input name="nbBatchKind" type="checkbox" value="' + key + '">' + label + '</label>').join("") + '</div>' +
    '<label>通用提示词<textarea id="nbBatchPrompt" rows="3" placeholder="选填"></textarea></label>' +
    '<details><summary>为个别笔记本自定义提示词</summary>' + books.map(nb =>
      '<label>' + esc(nb.title) + ' · ' + esc(nb.account_alias) + '<textarea rows="2" data-nb-prompt="' + nb.id + '"></textarea></label>').join("") + '</details>' +
    '<p><button class="btn primary" onclick="submitNotebookBatch(this)">提交队列</button></p>', true);
}
async function submitNotebookBatch(button){
  const actions = [...document.querySelectorAll('input[name="nbBatchKind"]:checked')].map(el => el.value);
  if(!actions.length) return toast("请选择生成类型", true);
  const prompts = Object.fromEntries([...document.querySelectorAll("[data-nb-prompt]")]
    .map(el => [el.dataset.nbPrompt, el.value.trim()]).filter(([, value]) => value));
  button.disabled = true;
  try{
    const result = await api("/api/notebooks/generate-batch", {method:"POST", body:JSON.stringify({
      notebook_ids:[...notebookSelection.keys()], actions, instructions:$("#nbBatchPrompt").value,
      notebook_instructions:prompts
    })});
    closeModal();
    toast("已入队 " + result.created_count + " 项，跳过相同请求 " + result.skipped_count + " 项");
    await refreshAll();
  }catch(e){ toast(e.message, true); }
  finally{ button.disabled = false; }
}
async function openFleetBrowser(button){
  const [id] = notebookSelection.keys();
  if(!id) return;
  button.disabled = true;
  try{
    await api("/api/notebooks/" + id + "/browser", {method:"POST"});
    toast("已切换专属浏览器中的 NotebookLM 标签页");
  }catch(e){ toast(e.message, true); }
  finally{ renderNotebookSelection(); }
}
function openNotebookResearch(){
  const [nb] = notebookSelection.values();
  if(!nb) return;
  showModal('<h3>联网检索 · ' + esc(nb.title) + '</h3>' +
    '<input id="nbResearchQuery" type="search" maxlength="1000" placeholder="输入检索问题">' +
    '<button class="btn primary" onclick="runNotebookResearch(this,' + nb.id + ')">检索</button>' +
    '<div id="nbResearchResults" aria-live="polite"></div>', true);
}
async function runNotebookResearch(button, id){
  const query = $("#nbResearchQuery").value.trim();
  if(!query) return toast("请输入检索问题", true);
  const results = $("#nbResearchResults");
  button.disabled = true;
  results.textContent = "正在检索…";
  try{
    const data = await api("/api/notebooks/" + id + "/research", {method:"POST", body:JSON.stringify({query})});
    const sources = Array.isArray(data.sources) ? data.sources : [];
    results.innerHTML = sources.length ? '<ul>' + sources.map(source => {
      const title = esc(source.title || source.url || "无标题");
      const url = safeHttpUrl(source.url || "");
      return '<li>' + (url ? '<label><input type="checkbox" name="nbResearchUrl" value="' +
        esc(url) + '"> ' + title + '</label> <a href="' + esc(url) + '">查看原文</a>' : title) + '</li>';
    }).join("") + '</ul><button class="btn" onclick="importNotebookResearch(this,' + id +
      ')">导入选中的来源</button>' : '<p>未返回可展示的网页来源。</p>';
  }catch(e){ results.textContent = e.message; }
  finally{ button.disabled = false; }
}
async function importNotebookResearch(button, id){
  const urls = [...new Set([...document.querySelectorAll('input[name="nbResearchUrl"]:checked')].map(el => el.value))];
  if(!urls.length) return toast("请先选择来源", true);
  button.disabled = true;
  try{
    const result = await api("/api/notebooks/" + id + "/ingest", {method:"POST", body:JSON.stringify({urls})});
    toast("已导入 " + result.success_count + " / " + urls.length + " 个来源", result.success_count < urls.length);
    closeModal();
    await loadNotebooks();
  }catch(e){ toast(e.message, true); }
  finally{ button.disabled = false; }
}
function onNbFilterChange(){
  clearTimeout(window._nbFilterT);
  window._nbFilterT = setTimeout(() => {
    STATE.nb.offset = 0;
    loadNotebooks();
  }, 180);
}
function nbPageStep(dir){
  const next = Math.max(0, STATE.nb.offset + dir * STATE.nb.limit);
  if(next >= STATE.nb.total) return;
  STATE.nb.offset = next;
  loadNotebooks();
}
function renderStudioBarHtml(byKind, small=false){
  if(!byKind || !byKind.length) return "";
  return `<div class="studio-stack ${small ? "sm" : ""}">${byKind.map(x => `<div class="studio-seg" title="${esc(x.label)}: ${x.count} 项 (${x.pct}%)" style="width:${Math.max(1.5, x.pct)}%;background:${esc(x.color)}"></div>`).join("")}</div>`;
}
function filterNotebooksByAccount(acctId){
  const sel = $("#nbAcctFilter");
  if(sel) sel.value = String(acctId);
  STATE.nb.offset = 0;
  switchTab("panelNotebooks");
}
function onNbLimitChange(){
  const sel = $("#nbLimitSelect");
  STATE.nb.limit = Number((sel && sel.value) || 36);
  STATE.nb.offset = 0;
  loadNotebooks();
}
function setNbViewMode(mode){
  STATE.nb.viewMode = (mode === "list") ? "list" : "grid";
  const g = $("#btnNbViewGrid"), l = $("#btnNbViewList");
  if(g) g.classList.toggle("active", STATE.nb.viewMode === "grid");
  if(l) l.classList.toggle("active", STATE.nb.viewMode === "list");
  renderNotebooks();
}
function toggleStudioKindFilter(kind){
  STATE.nb.studioKind = (STATE.nb.studioKind === kind) ? "" : kind;
  STATE.nb.offset = 0;
  loadNotebooks();
}
async function loadNotebooks(){
  const grid = $("#notebooksGrid");
  if(!grid) return;
  const q = ($("#nbSearchInput") && $("#nbSearchInput").value || "").trim();
  const accountId = ($("#nbAcctFilter") && $("#nbAcctFilter").value || "").trim();
  const sort = ($("#nbSortSelect") && $("#nbSortSelect").value) || "recent";
  const onlyStudio = Boolean($("#nbOnlyStudio") && $("#nbOnlyStudio").checked);
  const onlyOwner = Boolean($("#nbOnlyOwner") && $("#nbOnlyOwner").checked);
  const qs = new URLSearchParams({
    q, sort, limit: String(STATE.nb.limit), offset: String(STATE.nb.offset),
    only_with_studio: String(onlyStudio), only_owner: String(onlyOwner)
  });
  if(accountId) qs.set("account_id", accountId);
  if(STATE.nb.studioKind) qs.set("studio_kind", STATE.nb.studioKind);
  try{
    const d = await api("/api/notebooks?" + qs.toString());
    STATE.nb.items = d.notebooks || [];
    STATE.nb.total = d.total || 0;
    STATE.nb.summary = d.global_studio_summary || null;
    renderNotebooks();
  }catch(e){
    grid.innerHTML = `<div class="card-box empty">加载笔记本列表失败: ${esc(e.message)}</div>`;
  }
}
function renderNotebooks(){
  renderNotebookSelection();
  const gs = STATE.nb.summary || {};
  const byKind = gs.by_kind || [];
  const activeKind = STATE.nb.studioKind || "";
  $("#nbGlobalScanHint").textContent = gs.total_notebooks
    ? `已统计 ${gs.scanned_notebooks || 0} / ${gs.total_notebooks} 本不同笔记本 · 共 ${gs.total_artifacts || 0} 项 Studio 产物，按下方类型筛选`
    : "尚未同步笔记本";
  $("#nbGlobalStack").innerHTML = byKind.length
    ? byKind.map(x => `<div class="studio-seg clickable" onclick="toggleStudioKindFilter(decodeURIComponent('${encodeURIComponent(x.kind).replaceAll("\u0027","%27").replaceAll("\u0027","%27")}'))" title="点击筛选：${esc(x.label)} (${x.count} · ${x.pct}%)" style="width:${Math.max(1.2, x.pct)}%;background:${esc(x.color)}"></div>`).join("")
    : "";
  $("#nbGlobalLegend").innerHTML = byKind.length
    ? byKind.map(x => `<span class="st-leg-item clickable ${activeKind === x.kind ? "active" : ""}" onclick="toggleStudioKindFilter(decodeURIComponent('${encodeURIComponent(x.kind).replaceAll("\u0027","%27").replaceAll("\u0027","%27")}'))" title="点击筛选含 ${esc(x.label)} 的笔记本"><span class="st-dot" style="background:${esc(x.color)}"></span>${esc(x.icon)} <b>${esc(x.label)}</b> ${x.pct}% (${x.count})</span>`).join("")
    : '<span class="hint">尚无已统计的 Studio 数据，点击右上角「批量统计 Studio 占比」即可采集。</span>';

  const chip = $("#nbKindFilterChip");
  if(chip){
    if(activeKind){
      const matchKind = byKind.find(x => x.kind === activeKind);
      chip.style.display = "inline-block";
      chip.innerHTML = `类型筛选: ${esc(matchKind ? matchKind.label : activeKind)} <button class="link danger" style="padding:0 2px" onclick="toggleStudioKindFilter('')">✕</button>`;
    }else{
      chip.style.display = "none";
    }
  }

  const grid = $("#notebooksGrid");
  if(!STATE.nb.items.length){
    grid.className = "nb-grid";
    grid.innerHTML = `<div class="card-box empty" style="grid-column:1/-1">暂无匹配的笔记本${activeKind ? '（当前已启用 Studio 类型筛选，点击红色 ✕ 可恢复全部）' : '。可先点击右上角或上方「🔄 同步全部笔记本」拉取全库笔记本与来源数量。'}</div>`;
    $("#nbPager").style.display = "none";
    return;
  }

  if(STATE.nb.viewMode === "list"){
    grid.className = "";
    const rowsHtml = STATE.nb.items.map(nb => {
      const st = nb.studio_stats || {};
      const kinds = st.by_kind || [];
      const scanned = Boolean(nb.studio_scanned || kinds.length);
      const totalStudio = Number(st.total || nb.artifact_count || 0);
      const encTitle = encodeURIComponent(nb.title || "").replaceAll("\u0027","%27");
      const rolePill = nb.is_master ? '<span class="pill p-green">自有</span>' : `<span class="pill p-blue">${esc(({unknown:"角色待核验",owner:"持有人",editor:"编辑者",viewer:"查看者"})[nb.role] || "共享")}</span>`;
      const studioMini = scanned
        ? (totalStudio ? `<div style="min-width:170px">${renderStudioBarHtml(kinds, true)}<div class="sub">${kinds.slice(0,3).map(k => `${esc(k.icon)}${k.pct}%`).join(" · ")}</div></div>` : '<span class="hint">无产物</span>')
        : `<button class="btn sm" onclick="refreshSingleNbStats(${nb.id}, this)">🔍 扫描</button>`;
      return `<tr>
        <td>
          <a class="nb-title-link" style="font-size:13.5px" href="/notebooks/${nb.id}" onclick="event.preventDefault();openNotebookSubpage(${nb.id}, decodeURIComponent('${encTitle}'))">${esc(nb.title)}</a>
          <div class="sub mono">${esc((nb.remote_notebook_id || "").slice(0, 14))}…</div>
        </td>
        <td><span class="pill p-gray">${esc(nb.account_alias)}</span> ${rolePill}</td>
        <td class="num mono">${nb.source_count || 0}</td>
        <td class="num mono"><b>${totalStudio}</b></td>
        <td>${studioMini}</td>
        <td class="ops">
          ${studioControls(nb)}
          <a class="btn primary sm" href="/notebooks/${nb.id}" onclick="event.preventDefault();openNotebookSubpage(${nb.id}, decodeURIComponent('${encTitle}'))" style="text-decoration:none">打开</a>
          <a class="btn sm" href="/notebooks/${nb.id}" target="_blank" rel="noopener" style="text-decoration:none" title="在浏览器新标签页打开">↗ 标签</a>
          ${nb.web_url && safeHttpUrl(nb.web_url) ? `<a class="btn sm" href="${esc(safeHttpUrl(nb.web_url))}" target="_blank" rel="noopener" style="text-decoration:none">原页</a>` : ""}
        </td>
      </tr>`;
    }).join("");
    grid.innerHTML = `<div class="tablebox"><table><thead><tr><th>笔记本名称</th><th>账号 / 角色</th><th class="num">来源</th><th class="num">Studio</th><th>占比分布</th><th>操作</th></tr></thead><tbody>${rowsHtml}</tbody></table></div>`;
  }else{
    grid.className = "nb-grid";
    grid.innerHTML = STATE.nb.items.map(nb => {
      const st = nb.studio_stats || {};
      const kinds = st.by_kind || [];
      const scanned = Boolean(nb.studio_scanned || kinds.length);
      const totalStudio = Number(st.total || nb.artifact_count || 0);
      let studioBlock = "";
      if(!scanned){
        studioBlock = `<div class="hint" style="display:flex;justify-content:space-between;align-items:center;gap:6px;padding:6px 8px;background:#faf8f3;border-radius:8px;border:1px dashed var(--line)">
          <span>尚未统计 Studio 占比</span>
          <button class="btn sm" onclick="refreshSingleNbStats(${nb.id}, this)">🔍 立即统计占比</button>
        </div>`;
      }else if(totalStudio === 0){
        studioBlock = `<div class="hint" style="padding:5px 8px;background:#faf8f3;border-radius:8px">已扫描 Studio：暂无产物（进入子页可一键生成）</div>`;
      }else{
        studioBlock = `<div>
          ${renderStudioBarHtml(kinds, true)}
          <div class="chips" style="margin-top:6px">
            ${kinds.map(k => `<span class="chip" title="点击按 ${esc(k.label)} 筛选" style="cursor:pointer" onclick="toggleStudioKindFilter(decodeURIComponent('${encodeURIComponent(k.kind).replaceAll("\u0027","%27").replaceAll("\u0027","%27")}'))"><span class="st-dot" style="background:${esc(k.color)};width:7px;height:7px;vertical-align:middle;margin-right:3px"></span>${esc(k.icon)} ${esc(k.label)} <b>${k.pct}%</b> (${k.count})</span>`).join("")}
          </div>
        </div>`;
      }
      const rolePill = nb.is_master
        ? '<span class="pill p-green">自有</span>'
        : `<span class="pill p-blue">${esc(({unknown:"角色待核验",owner:"持有人",editor:"编辑者",viewer:"查看者"})[nb.role] || "共享")}</span>`;
      const encTitle = encodeURIComponent(nb.title || "").replaceAll("\u0027","%27");
      return `<div class="nb-card">
        <div class="nb-meta-row">
          <span style="display:flex;gap:5px;align-items:center;flex-wrap:wrap">
            <span class="pill p-gray">${esc(nb.account_alias)}</span>
            ${rolePill}
            ${nb.topic_name ? `<span class="pill p-amber">${esc(nb.topic_name)}</span>` : ""}
          </span>
          <span class="sub mono">${nb.source_count || 0} 源 · ${totalStudio} Studio</span>
        </div>
        <a class="nb-title-link" href="/notebooks/${nb.id}" onclick="event.preventDefault();openNotebookSubpage(${nb.id}, decodeURIComponent('${encTitle}'))">${esc(nb.title)}</a>
        ${studioBlock}
        ${studioControls(nb)}
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;padding-top:6px;border-top:1px dashed var(--line);margin-top:auto">
          <span class="sub mono" title="${esc(nb.remote_notebook_id)}">编号 · ${nb.id}</span>
          <div style="display:flex;gap:6px;flex-wrap:wrap">
            <a class="btn primary sm" href="/notebooks/${nb.id}" onclick="event.preventDefault();openNotebookSubpage(${nb.id}, decodeURIComponent('${encTitle}'))" style="text-decoration:none">打开详情</a>
            <a class="btn sm" href="/notebooks/${nb.id}" target="_blank" rel="noopener" style="text-decoration:none" title="在新标签页打开">↗ 新标签</a>
            ${scanned ? `<button class="btn sm" aria-label="刷新 Studio 统计" title="刷新统计" onclick="refreshSingleNbStats(${nb.id}, this)">↻</button>` : ""}
            ${nb.web_url && safeHttpUrl(nb.web_url) ? `<a class="btn sm" href="${esc(safeHttpUrl(nb.web_url))}" target="_blank" rel="noopener" style="text-decoration:none">↗ 原页</a>` : ""}
          </div>
        </div>
      </div>`;
    }).join("");
  }

  for(const link of grid.querySelectorAll(".nb-title-link")){
    const id = Number(link.pathname.split("/").pop());
    const nb = STATE.nb.items.find(item => item.id === id);
    if(!nb) continue;
    const choice = document.createElement("input");
    choice.type = "checkbox";
    choice.checked = notebookSelection.has(id);
    choice.disabled = ["unknown","viewer"].includes(nb.role);
    choice.setAttribute("aria-label", "选择 " + nb.title);
    choice.onchange = () => {
      if(!choice.checked) notebookSelection.delete(id);
      else if(notebookSelection.size < 50) notebookSelection.set(id, nb);
      else { choice.checked = false; toast("每批最多 50 本", true); }
      renderNotebookSelection();
    };
    const row = link.closest(".nb-card")?.querySelector(".nb-meta-row");
    if(row)row.prepend(choice);else link.before(choice," ");
  }
  const totalPages = Math.max(1, Math.ceil(STATE.nb.total / STATE.nb.limit));
  const curPage = Math.floor(STATE.nb.offset / STATE.nb.limit) + 1;
  $("#nbPager").style.display = STATE.nb.total > STATE.nb.limit ? "flex" : "none";
  $("#nbPagerInfo").textContent = `共 ${STATE.nb.total} 个笔记本 · 第 ${curPage} / ${totalPages} 页`;
  $("#btnNbPrev").disabled = STATE.nb.offset <= 0;
  $("#btnNbNext").disabled = (STATE.nb.offset + STATE.nb.limit) >= STATE.nb.total;
}
async function refreshSingleNbStats(id, btn=null){
  if(btn){ btn.disabled = true; btn.textContent = "统计中…"; }
  try{
    await api(`/api/notebooks/${id}/refresh`, {method:"POST"});
    await Promise.all([refreshAll(), loadNotebooks()]);
    toast("已完成该笔记本 Studio 占比统计");
  }catch(e){ toast(e.message, true); }
  finally{ if(btn){ btn.disabled = false; } }
}
async function batchScanStudio(limit=30){
  const btn = $("#btnScanMoreStudio");
  if(btn){ btn.disabled = true; btn.textContent = "正在扫描…"; }
  try{
    const acctId = ($("#nbAcctFilter") && $("#nbAcctFilter").value) ? Number($("#nbAcctFilter").value) : null;
    const r = await api("/api/notebooks/scan-studio", {
      method:"POST",
      body: JSON.stringify({account_id: acctId, limit, only_unscanned: true})
    });
    await Promise.all([refreshAll(), loadNotebooks()]);
    toast(`已统计 ${r.scanned} 个笔记本 Studio 占比（剩余未扫描 ${r.remaining_unscanned} 个）`);
  }catch(e){ toast(e.message, true); }
  finally{ if(btn){ btn.disabled = false; btn.textContent = "📊 批量统计 Studio 占比 (+30本)"; } }
}

async function syncAllNotebooks(){
  toast("正在同步全池笔记本及首批 Studio 构成占比…");
  try{
    const r = await api("/api/notebooks/sync-all?scan_studio_limit=12", {method:"POST"});
    await Promise.all([refreshAll(), loadNotebooks()]);
    switchTab("panelNotebooks");
    const errNote = (r.errors && r.errors.length) ? `（部分异常: ${r.errors.length}）` : "";
    toast(`同步完成：共 ${r.total_in_db || r.synced_notebooks} 个笔记本，已统计 ${r.studio_scanned || 0} 本 Studio 占比${errNote}`);
  }catch(e){ toast(e.message, true); }
}
async function shareTopicAll(topicId){
  try{ const r = await api(`/api/topics/${topicId}/share-all`, {method:"POST"}); await refreshAll(); toast(`已共享给 ${r.shared.length} 个账号`); }
  catch(e){ toast(e.message, true); }
}
async function deleteTopic(topicId){
  if(!confirm("确定删除该主题索引吗？（不会删除本地文件）")) return;
  try{ await api(`/api/topics/${topicId}`, {method:"DELETE"}); STATE.selectedTopics.delete(topicId); await refreshAll(); toast("已删除主题"); }
  catch(e){ toast(e.message, true); }
}
async function deleteAccount(id){
  if(!confirm("确定从台账移除该账号吗？")) return;
  try{ await api(`/api/accounts/${id}`, {method:"DELETE"}); await refreshAll(); toast("账号已删除"); }
  catch(e){ toast(e.message, true); }
}
async function importExistingProfiles(btn){
  if(btn){ btn.disabled=true; btn.textContent="校验配置中…"; }
  try{
    const r = await api("/api/accounts/import-existing-profiles", {method:"POST"});
    await refreshAll();
    showModal('<h3>本机授权配置</h3><p>检查 ' + r.discovered.length + ' 个配置，新增或关联 ' + r.imported.length +
      ' 个，跳过 ' + r.skipped.length + ' 个。</p>' +
      r.skipped.map(x => '<p class="hint">' + esc(x.profile) + ' · ' + esc(x.reason) + '</p>').join("") +
      '<div class="modal-actions"><button class="btn" onclick="closeModal()">关闭</button></div>');
  }catch(e){ toast(e.message,true); }
  finally{ if(btn){btn.disabled=false;btn.textContent="导入本机授权配置";} }
}
async function triggerTick(){
  try{ const r = await api("/api/tasks/tick", {method:"POST"}); await refreshAll(); toast(`调度本轮已执行 ${r.dispatched} 个任务`); }
  catch(e){ toast(e.message, true); }
}
async function cancelTask(id){
  try{ await api(`/api/tasks/${id}/cancel`, {method:"POST"}); await refreshAll(); toast("已取消任务 #" + id); }
  catch(e){ toast(e.message, true); }
}
async function retryTask(id){
  try{
    await api(`/api/tasks/${id}/retry`, {method:"POST"});
    api("/api/tasks/tick", {method:"POST"}).catch(() => {});
    await refreshAll();
    toast("已重新入队并触发调度 #" + id);
  }catch(e){ toast(e.message, true); }
}
async function backupDriveNow(){
  try{ const r = await api("/api/drive/backup-now", {method:"POST"}); toast("已备份至 " + r.backup_path); }
  catch(e){ toast(e.message, true); }
}
async function ingestSelectedDriveFiles(alsoGenerate){
  const topicId = Number($("#driveTargetTopic").value);
  if(!topicId) return toast("请先选择或创建一个目标主题", true);
  const files = Array.from(STATE.selectedDriveFiles);
  if(!files.length) return toast("请先勾选要导入的文件", true);
  try{
    await api(`/api/topics/${topicId}/ingest`, {method:"POST", body:JSON.stringify({file_paths:files})});
    if(alsoGenerate){
      await api("/api/tasks/batch", {method:"POST", body:JSON.stringify({topic_ids:[topicId], actions:["audio","quiz","report"], language:$("#stLang").value || "zh_Hans"})});
    }
    STATE.selectedDriveFiles.clear();
    await Promise.all([refreshAll(), loadDrive()]);
    toast(`已排入 ${files.length} 个文件${alsoGenerate ? "并追加学习套装生成任务" : ""}`);
  }catch(e){ toast(e.message, true); }
}
async function exportBackupJson(){
  try{
    const data = await api("/api/export/json");
    const blob = new Blob([JSON.stringify(data, null, 2)], {type:"application/json"});
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "notebooklm_fleet_backup_" + new Date().toISOString().slice(0,10) + ".json";
    a.click();
  }catch(e){ toast(e.message, true); }
}

/* Modals */
function showModal(html, wide=false){
  const body = $("#modalBody");
  body.classList.toggle("wide", Boolean(wide));
  body.innerHTML = html;
  $("#overlay").classList.add("show");
}
function closeModal(){
  if(window._oauthPollTimer){ clearInterval(window._oauthPollTimer); window._oauthPollTimer = null; }
  if(window._ch2PollTimer){ clearInterval(window._ch2PollTimer); window._ch2PollTimer = null; }
  window._webFolderPicker = null;
  $("#overlay").classList.remove("show");
  const body = $("#modalBody");
  if(body){
    body.classList.remove("wide");
    body.innerHTML = "";
  }
}
document.addEventListener("keydown", e => { if(e.key === "Escape") closeModal(); });

window._webFolderPicker = null;
async function openWebFolderPickerModal(opts={}){
  const mode = opts.mode || "drive_rel";
  const rootKind = opts.rootKind || "drive_library";
  const initSub = String(opts.initialSubpath || "").replace(/^[\\/]+|[\\/]+$/g, "").replace(/\\/g, "/");
  window._webFolderPicker = {
    title: opts.title || "选择目标文件夹",
    mode,
    rootKind,
    subpath: initSub,
    currentPath: String(opts.initialAbsPath || ""),
    rootPath: "",
    mounts: [],
    entries: [],
    showMounts: Boolean(opts.showMounts),
    onSelect: typeof opts.onSelect === "function" ? opts.onSelect : null,
  };
  const mountsHtml = opts.showMounts ? `<div id="wfpMounts" class="wfp-mounts"></div>` : "";
  const manualHtml = mode === "abs_path"
    ? `<div class="wfp-manual">
         <input id="wfpManualPath" value="${esc(opts.initialAbsPath || "")}" placeholder="或直接输入本地完整目录路径，如 G:\\我的云端硬盘" onkeydown="if(event.key==='Enter' && !event.isComposing && event.keyCode!==229){event.preventDefault();confirmWebFolderPickerManual();}">
         <button type="button" class="btn sm" onclick="confirmWebFolderPickerManual()">使用输入路径</button>
       </div>`
    : "";
  showModal(`
    <h3>${esc(window._webFolderPicker.title)}</h3>
    <div class="hint" style="margin-bottom:8px">点击文件夹名称进入下一级；点击右侧「选定」或下方「选定当前目录」立即生效（无需阻塞系统原生弹窗）。</div>
    ${mountsHtml}
    <div class="wfp-bar">
      <div class="wfp-crumb" id="wfpBreadcrumb">正在加载目录...</div>
      <div style="display:flex;gap:6px;flex:none">
        <button type="button" class="btn sm" onclick="loadWebFolderPickerDir('')">根目录</button>
        <button type="button" class="btn sm" onclick="goWebFolderPickerUp()">上一级</button>
      </div>
    </div>
    <div class="wfp-list" id="wfpList"><div class="empty">正在读取目录...</div></div>
    <div class="wfp-mkdir">
      <input id="wfpNewName" placeholder="在当前目录下新建子文件夹（回车创建并进入）" onkeydown="if(event.key==='Enter' && !event.isComposing && event.keyCode!==229){event.preventDefault();createWebFolderPickerSubdir();}">
      <button type="button" class="btn sm" onclick="createWebFolderPickerSubdir()">新建并进入</button>
    </div>
    ${manualHtml}
    <div class="modal-actions">
      <button type="button" class="btn" onclick="closeModal()">取消</button>
      <button type="button" class="btn primary" id="wfpConfirmBtn" onclick="confirmWebFolderPickerCurrent()">选定当前目录</button>
    </div>
  `);
  await loadWebFolderPickerDir(initSub, true);
}

async function loadWebFolderPickerDir(subpath=null, allowFallbackToRoot=false){
  const st = window._webFolderPicker;
  if(!st) return;
  let targetSub = subpath !== null ? String(subpath).replace(/^[\\/]+|[\\/]+$/g, "").replace(/\\/g, "/") : st.subpath;
  let resp = null;
  const candidates = allowFallbackToRoot && targetSub ? [targetSub] : [targetSub];
  if(allowFallbackToRoot && targetSub){
    const parts = targetSub.split("/").filter(Boolean);
    while(parts.length > 0){
      parts.pop();
      candidates.push(parts.join("/"));
    }
  }
  let lastErr = null;
  for(const cand of candidates){
    try{
      const r = await api(`/api/bridge/gdrive/browse?root=${encodeURIComponent(st.rootKind)}&subpath=${encodeURIComponent(cand)}`);
      if(r.exists !== false){
        resp = r;
        targetSub = cand;
        break;
      }
      if(!allowFallbackToRoot){
        resp = r;
        break;
      }
    }catch(e){
      lastErr = e;
      if(!allowFallbackToRoot) break;
    }
  }
  if(!resp){
    const listEl = $("#wfpList");
    if(listEl) listEl.innerHTML = `<div class="empty">${esc((lastErr && lastErr.message) || "读取目录失败")}</div>`;
    return;
  }
  st.subpath = resp.subpath || targetSub || "";
  st.rootPath = resp.root || st.rootPath || "";
  st.currentPath = resp.current_path || st.rootPath || "";
  st.mounts = resp.mounts || [];
  st.entries = (resp.entries || []).filter(e => e.is_dir);

  const crumbEl = $("#wfpBreadcrumb");
  if(crumbEl){
    crumbEl.textContent = st.mode === "drive_rel"
      ? (st.subpath ? `/${st.subpath}` : `/ (云盘根目录: ${st.rootPath || "未配置"})`)
      : (st.currentPath || st.rootPath || "未配置目录");
  }
  const manualEl = $("#wfpManualPath");
  if(manualEl && st.currentPath) manualEl.value = st.currentPath;

  const mountsEl = $("#wfpMounts");
  if(mountsEl){
    if(st.mounts.length){
      mountsEl.innerHTML = `<span class="hint" style="align-self:center">本机挂载盘符:</span>` + st.mounts.map((m, idx) =>
        `<button type="button" class="btn sm" onclick="selectWebFolderPickerMount(${idx})">${esc(m.label || m.path)}</button>`
      ).join("");
    }else{
      mountsEl.innerHTML = "";
    }
  }

  const listEl = $("#wfpList");
  if(!listEl) return;
  if(!st.entries.length){
    listEl.innerHTML = `<div class="empty">当前目录下暂无子文件夹，可直接点击右下角「选定当前目录」或下方新建子文件夹。</div>`;
    return;
  }
  listEl.innerHTML = st.entries.map((e, idx) => `
    <div class="wfp-item">
      <div class="wfp-name" onclick="loadWebFolderPickerDir(window._webFolderPicker.entries[${idx}].relative_path)">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
        <span>${esc(e.name)}</span>
      </div>
      <button type="button" class="btn sm" onclick="selectWebFolderPickerItem(${idx})">选定</button>
    </div>
  `).join("");
}

function goWebFolderPickerUp(){
  const st = window._webFolderPicker;
  if(!st || !st.subpath) return loadWebFolderPickerDir("");
  const parts = st.subpath.split("/").filter(Boolean);
  parts.pop();
  return loadWebFolderPickerDir(parts.join("/"));
}

async function finishWebFolderPickerSelection(value){
  const st = window._webFolderPicker;
  const cb = st ? st.onSelect : null;
  closeModal();
  if(cb) await cb(value);
}

function selectWebFolderPickerItem(idx){
  const st = window._webFolderPicker;
  if(!st || !st.entries[idx]) return;
  const entry = st.entries[idx];
  const val = st.mode === "drive_rel"
    ? String(entry.relative_path || "").replace(/\\/g, "/")
    : String(entry.path || "");
  finishWebFolderPickerSelection(val);
}

function selectWebFolderPickerMount(idx){
  const st = window._webFolderPicker;
  if(!st || !st.mounts[idx]) return;
  finishWebFolderPickerSelection(String(st.mounts[idx].path || ""));
}

function confirmWebFolderPickerCurrent(){
  const st = window._webFolderPicker;
  if(!st) return;
  const val = st.mode === "drive_rel"
    ? String(st.subpath || "").replace(/\\/g, "/")
    : String(st.currentPath || st.rootPath || "");
  if(st.mode === "abs_path" && !val) return toast("当前未定位到有效目录", true);
  finishWebFolderPickerSelection(val);
}

function confirmWebFolderPickerManual(){
  const inp = $("#wfpManualPath");
  const val = inp ? inp.value.trim() : "";
  if(!val) return toast("请输入目录路径", true);
  finishWebFolderPickerSelection(val);
}

async function createWebFolderPickerSubdir(){
  const st = window._webFolderPicker;
  const inp = $("#wfpNewName");
  if(!st || !inp) return;
  const name = inp.value.trim();
  if(!name) return toast("请输入新文件夹名称", true);
  try{
    const r = await api("/api/bridge/gdrive/mkdir", {
      method: "POST",
      body: JSON.stringify({ root: st.rootKind, subpath: st.subpath, name })
    });
    inp.value = "";
    toast("已创建文件夹: " + r.name);
    await loadWebFolderPickerDir(r.relative_path || st.subpath);
  }catch(e){ toast(e.message, true); }
}

function openAccountModal(id=null){
  const a = id ? STATE.accounts.find(x => x.id === id) : null;
  showModal(`<h3>${a ? "编辑账号" : "新增 Google 账号"}</h3>
    <div class="form-grid">
      <label>别名 (如 ultra-2 / pro-1 / free-1)<input id="mAlias" value="${esc(a ? a.alias : "")}" placeholder="留空自动按档位编号"></label>
      <label>账号档位
        <select id="mTier">
          <option value="ultra" ${!a||a.tier==="ultra"?"selected":""}>Ultra (500本/600源)</option>
          <option value="pro" ${a&&a.tier==="pro"?"selected":""}>Pro (500本/300源)</option>
          <option value="plus" ${a&&a.tier==="plus"?"selected":""}>Plus (200本/100源)</option>
          <option value="free" ${a&&a.tier==="free"?"selected":""}>Free (100本/50源)</option>
        </select>
      </label>
      <label class="full">Google 邮箱<input id="mEmail" value="${esc(a ? a.email : "")}" placeholder="user@example.com"></label>
      <label>订阅到期日 (可选)<input id="mExpire" type="date" value="${esc(a && a.expire_date ? a.expire_date : "")}"></label>
      <label>状态<select id="mEnabled"><option value="1" ${!a||a.enabled?"selected":""}>启用调度</option><option value="0" ${a&&!a.enabled?"selected":""}>暂停使用</option></select></label>
      <label class="full">备注<input id="mNote" value="${esc(a ? a.note : "")}" placeholder="例如: 2号Ultra主做视频与音频"></label>
    </div>
    <div class="modal-actions">
      <button class="btn" onclick="closeModal()">取消</button>
      <button class="btn primary" onclick="submitAccount(${id || "null"})">保存</button>
    </div>`);
}
async function submitAccount(id){
  const body = {
    alias: $("#mAlias").value.trim() || null,
    email: $("#mEmail").value.trim(),
    tier: $("#mTier").value,
    expire_date: $("#mExpire").value || null,
    enabled: $("#mEnabled").value === "1",
    note: $("#mNote").value.trim()
  };
  if(!body.email) return toast("请输入邮箱", true);
  try{
    if(id) await api(`/api/accounts/${id}`, {method:"PUT", body:JSON.stringify(body)});
    else await api("/api/accounts", {method:"POST", body:JSON.stringify(body)});
    closeModal(); await refreshAll(); toast(id ? "账号已更新" : "账号已新增");
  }catch(e){ toast(e.message, true); }
}

function openTopicModal(){
  const acctOpts = STATE.accounts.map(a => `<option value="${a.id}">${esc(a.alias)} (${esc(a.email)})</option>`).join("");
  showModal(`<h3>新建学习主题 (同步创建 Drive 目录)</h3>
    <div class="form-grid">
      <label class="full">主题名称<input id="tName" placeholder="例如: 强化学习论文精读_2026Q4"></label>
      <label>主管理账号<select id="tMaster">${acctOpts}</select></label>
      <label>跨账号协作模式
        <select id="tMode">
          <option value="shared_with_drive_fallback">主本共享 + Drive 镜像兜底</option>
          <option value="shared">仅主本共享 Editor</option>
          <option value="drive_mirror">仅 Drive 独立镜像</option>
        </select>
      </label>
      <label class="full">备注<input id="tNote" placeholder="学习目标或标签"></label>
    </div>
    <div class="modal-actions">
      <button class="btn" onclick="closeModal()">取消</button>
      <button class="btn primary" onclick="submitTopic()">创建</button>
    </div>`);
}
async function submitTopic(){
  const name = $("#tName").value.trim();
  if(!name) return toast("请输入主题名称", true);
  try{
    await api("/api/topics", {method:"POST", body:JSON.stringify({
      name, master_account_id: Number($("#tMaster").value) || null,
      coupling_mode: $("#tMode").value, note: $("#tNote").value.trim(), create_remote: true
    })});
    closeModal(); await refreshAll(); toast("主题与 Google Drive 文件夹已创建");
  }catch(e){ toast(e.message, true); }
}

function openIngestModal(topicId){
  showModal(`<h3>导入 URL 或文件到主题</h3>
    <div class="form-grid">
      <label class="full">网页 / YouTube 链接（每行一个）<textarea id="ingUrls" rows="4" placeholder="https://arxiv.org/abs/..."></textarea></label>
      <label class="full">本地工作区或云盘文件路径（每行一个）<textarea id="ingFiles" rows="3" placeholder="/path/to/workspace/doc.md"></textarea></label>
    </div>
    <div class="modal-actions">
      <button class="btn" onclick="closeModal()">取消</button>
      <button class="btn primary" onclick="submitIngest(${topicId})">加入导入队列</button>
    </div>`);
}
async function submitIngest(topicId){
  const urls = $("#ingUrls").value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
  const file_paths = $("#ingFiles").value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
  if(!urls.length && !file_paths.length) return toast("请输入至少一条链接或路径", true);
  try{
    const r = await api(`/api/topics/${topicId}/ingest`, {method:"POST", body:JSON.stringify({urls, file_paths})});
    closeModal(); await refreshAll(); toast(`已提交 ${r.created_count} 个导入任务`);
  }catch(e){ toast(e.message, true); }
}

function onBatchActChange(){
  const checked = Array.from(document.querySelectorAll('input[name="bAct"]:checked')).map(el => el.value);
  const hasCine = checked.includes("cinematic_video");
  const onlyCine = hasCine && checked.length === 1;
  const langSel = $("#bLang");
  const lockNote = $("#bLangLockNote");
  const cineWrap = $("#bCinematicPromptWrap");
  if(hasCine){
    if(langSel){
      if(!langSel.dataset.prevLang && langSel.value !== "en") langSel.dataset.prevLang = langSel.value;
      if(onlyCine){
        langSel.value = "en";
        langSel.disabled = true;
      }else{
        langSel.disabled = false;
      }
    }
    if(lockNote){
      lockNote.style.display = "block";
      lockNote.innerHTML = onlyCine
        ? '<span class="pill p-amber">🔒 电影级视频固定使用英文 (en) 生成</span>'
        : '<span class="pill p-amber">🔒 电影级视频自动锁定英文 (en)，其余项按上方语言生成</span>';
    }
    if(cineWrap) cineWrap.style.display = "block";
  }else{
    if(langSel){
      langSel.disabled = false;
      if(langSel.dataset.prevLang){
        langSel.value = langSel.dataset.prevLang;
        delete langSel.dataset.prevLang;
      }
    }
    if(lockNote) lockNote.style.display = "none";
    if(cineWrap) cineWrap.style.display = "none";
  }
}

function openBatchModal(singleTopicId=null){
  const ids = singleTopicId ? [singleTopicId] : Array.from(STATE.selectedTopics);
  if(!ids.length) return toast("请先勾选至少一个主题", true);
  const actions = [
    ["audio","🎙️ 音频播客"],["video","🎬 视频概览"],["cinematic_video","🎥 电影级视频(固定en)"],
    ["slide_deck","📊 幻灯片"],["quiz","📝 测验"],["flashcards","🗂️ 闪卡"],
    ["infographic","🖼️ 信息图"],["mind_map","🧠 思维导图"],["report","📄 简报文档"],
    ["study_guide","📚 学习指南"],["chat","💬 Chat 提问导出"]
  ];
  const acctOpts = ['<option value="">自动调度 (按 5h/周额度最优分配)</option>']
    .concat(STATE.accounts.map(a => `<option value="${a.id}">${esc(a.alias)} (${esc(a.tier)})</option>`)).join("");
  const defLang = (STATE.settings.default_language || "zh_Hans").replace("zh-Hans", "zh_Hans");
  showModal(`<h3>批量排程 Studio / Chat（已选 ${ids.length} 个主题）</h3>
    <div class="form-grid">
      <div class="full">
        <div style="font-size:12px;color:var(--muted)">选择要生成的产出（可多选）：</div>
        <div class="check-grid">
          ${actions.map(([v,lbl]) => `<label class="check-item"><input type="checkbox" name="bAct" value="${v}" onchange="onBatchActChange()"><span>${lbl}</span></label>`).join("")}
        </div>
      </div>
      <label>指定偏好账号<select id="bPref">${acctOpts}</select></label>
      <label>档位硬性要求<select id="bTier"><option value="any">不限（跟随全局策略）</option><option value="ultra">仅限 Ultra</option><option value="pro_plus">Pro / Plus / Ultra</option></select></label>
      <label>输出语言
        <select id="bLang">
          <option value="zh_Hans" ${defLang==="zh_Hans"?"selected":""}>中文（简体 · zh_Hans）</option>
          <option value="zh_Hant" ${defLang==="zh_Hant"?"selected":""}>中文（繁體 · zh_Hant）</option>
          <option value="en" ${defLang==="en"?"selected":""}>English (en)</option>
          <option value="ja" ${defLang==="ja"?"selected":""}>日本語 (ja)</option>
          <option value="ko" ${defLang==="ko"?"selected":""}>한국어 (ko)</option>
        </select>
      </label>
      <label>优先级<input id="bPrio" type="number" value="50"></label>
      <div class="full" id="bLangLockNote" style="display:none"></div>
      <label class="full">聚焦提示词 / Chat 提问内容<textarea id="bInst" rows="2" placeholder="可选聚焦方向"></textarea></label>
      <div class="full cinematic-box" id="bCinematicPromptWrap" style="display:none">
        <div style="font-weight:700;font-size:12.5px;color:#7a510c;margin-bottom:4px">🎥 电影级视频专属提示词（固定英文 en，留空也可直接生成）</div>
        <textarea id="bCinematicInst" rows="2" style="width:100%" placeholder="例如：Focus on visual intuition and core architecture trade-offs..."></textarea>
      </div>
    </div>
    <div class="modal-actions">
      <button class="btn" onclick="closeModal()">取消</button>
      <button class="btn primary" onclick="submitBatch([${ids.join(",")}])">加入调度队列</button>
    </div>`);
}
async function submitBatch(topicIds){
  const acts = Array.from(document.querySelectorAll('input[name="bAct"]:checked')).map(el => el.value);
  if(!acts.length) return toast("请至少勾选一种产出类型", true);
  try{
    const onlyCine = acts.length === 1 && acts[0] === "cinematic_video";
    const langVal = onlyCine ? "en" : ($("#bLang").value.trim() || "zh_Hans");
    const genInst = $("#bInst").value.trim() || null;
    const cineInst = ($("#bCinematicInst") && $("#bCinematicInst").value.trim()) || null;
    const r = await api("/api/tasks/batch", {method:"POST", body:JSON.stringify({
      topic_ids: topicIds, actions: acts,
      instructions: genInst,
      cinematic_instructions: cineInst,
      question: genInst,
      language: langVal,
      preferred_account_id: Number($("#bPref").value) || null,
      tier_requirement: $("#bTier").value,
      priority: Number($("#bPrio").value) || 50
    })});
    api("/api/tasks/tick", {method:"POST"}).catch(() => {});
    closeModal(); await refreshAll(); toast(`已排入 ${r.created_count} 个任务并启动调度 (批次 ${r.batch_id})`);
  }catch(e){ toast(e.message, true); }
}

