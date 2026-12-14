/* Account metadata and health. No credentials are presented in the UI. */
function browserSyncTime(iso) {
  if (!iso) return "";
  const t = new Date(iso);
  return Number.isFinite(t.getTime()) ? t.toLocaleString("zh-CN", {hour12:false}) : "";
}

function browserSyncStatus(browser, anyConnected) {
  if (browser.connected) return "已连接";
  if (browser.last_seen) return "连接超时";
  return anyConnected ? "未连接（可选）" : "等待首次同步";
}

function browserSyncGuide(data) {
  const live = data.browsers.some(b => b.connected);
  const discovered = data.browsers.some(b => b.connected && b.detected_count);
  const text = discovered ? "已收到账号。只需连接你使用的浏览器，授权状态请在账号台账查看。"
    : live ? "扩展已连接，尚未识别账号。请在该浏览器配置中登录 NotebookLM 后重新扫描。"
    : "请在 Edge 或 Chrome 的 Fleet 扩展中点“扫描并同步账号”，核对扩展显示的地址与此处一致。";
  return `本机服务 ${location.host}　·　${text}`;
}

function refreshBrowserCards(container, html) {
  // Keep the details the user opened and the keyboard focus across updates.
  if (container._fleetCards === html) return;
  const expanded = new Set(Array.from(container.querySelectorAll("details[open]"), el =>
    el.closest("[data-browser-kind]")?.dataset.browserKind));
  const focused = container.contains(document.activeElement)
    ? document.activeElement.closest("[data-browser-kind]")?.dataset.browserKind : null;
  container.innerHTML = html;
  container._fleetCards = html;
  for (const card of container.querySelectorAll("[data-browser-kind]")) {
    const kind = card.dataset.browserKind;
    if (expanded.has(kind)) card.querySelector("details").open = true;
    if (focused === kind) card.querySelector("summary").focus({preventScroll:true});
  }
}

let ledgerRequest = null;
async function loadBrowserDiscovery() {
  const box = $("#browserLinks");
  if (!box) return;
  if (ledgerRequest) return ledgerRequest;
  ledgerRequest = api("/api/system/browser-discovery").then(data => {
    STATE.discovery = data;
    const guide = $("#accountSyncGuide");
    if (guide) guide.textContent = browserSyncGuide(data);
    const anyConnected = data.browsers.some(b => b.connected);
    const cards = data.browsers.map(b => {
      const name = b.browser_kind === "edge" ? "Microsoft Edge" : "Google Chrome";
      const last = browserSyncTime(b.last_seen);
      const badge = b.connected ? "p-green" : b.last_seen || !anyConnected ? "p-amber" : "p-gray";
      return `<article class="browser-link" data-browser-kind="${esc(b.browser_kind)}">
        <header><strong>${name}</strong><span class="pill ${badge}">${browserSyncStatus(b, anyConnected)}</span></header>
        <p class="hint">${b.profiles.length} 个配置文件 · ${b.connected_profiles} 个活跃连接 · ${b.detected_count} 个账号槽位</p>
        <small class="hint">${last ? "最近同步　" + esc(last) : "尚未收到此浏览器的同步结果"}</small>
        <details><summary>查看配置与安装路径</summary>
          <p class="hint">${esc(b.executable || "未检测到可执行文件")}</p>
          ${b.profiles.map(p => `<div class="profile-row"><span class="identity-icon">${esc(p.initial)}</span>
            <span>${esc(p.name)} · ${esc(p.directory)}<br><small>${esc(p.email || "未提供主邮箱")}</small></span></div>`).join("") || '<p class="hint">未读取到可用的浏览器配置。</p>'}
          <p class="hint">配置中的主邮箱仅作识别参考。只有扩展完成握手后才会显示连接。</p>
        </details></article>`;
    }).join("");
    refreshBrowserCards(box, cards);
    return data;
  }).catch(e => {
    box._fleetCards = null;
    box.textContent = "浏览器检查失败，" + e.message;
    const guide = $("#accountSyncGuide");
    if (guide) guide.textContent = "";
    STATE.discovery = null;
  }).finally(() => { ledgerRequest = null; });
  return ledgerRequest;
}

async function openKeepaliveGuideModal() {
  await loadBrowserDiscovery();
  const data = STATE.discovery;
  if (!data) return;
  showModal(`<h3>连接 Edge 或 Chrome</h3>
    <p class="hint">本窗口使用 ${esc(location.host)}。请核对扩展中显示的地址，若有多个服务请勾选“仅同步到桌面客户端”。</p>
    <ol class="guide-list">
      <li>在需要同步的浏览器配置中打开扩展管理，启用开发者模式。</li>
      <li>选择“加载已解压的扩展程序”，指定下方目录。已安装的旧版请点“重新加载”。</li>
      <li>在浏览器内登录 NotebookLM，点击扩展的“扫描并同步账号”。可在扩展中暂停自动同步。</li>
    </ol>
    <div class="toolbar bridge-tools">${data.browsers.map(b => `<button class="btn" ${b.executable ? "" : "disabled"} onclick="openExtensionPage('${b.browser_kind}')">打开 ${esc(b.extensions_url)}</button>`).join("")}</div>
    <div class="path-row"><input class="mono" readonly id="mv3ExtDirField" value="${esc(data.extension_dir)}" aria-label="扩展目录">
    <button class="btn sm" onclick="revealPath($('#mv3ExtDirField').value)">定位目录</button>
    <button class="btn sm" onclick="copyTextValue($('#mv3ExtDirField').value)">复制目录</button></div>
    <p class="hint bridge-tools">每 ${data.interval_minutes} 分钟扫描最多 ${data.max_slots} 个槽位。${data.auto_register ? "新邮箱自动登记。" : "自动登记已关闭。"} 扩展只同步账号标识，生成任务需要单独授权。</p>
    <div id="pairingLive" role="status"></div>
    <div class="modal-actions"><button class="btn primary" onclick="closeModal()">完成</button></div>`);
  clearInterval(window.fleetPairingMonitor);
  const update = async () => {
    if (!$("#pairingLive") || !$("#overlay").classList.contains("show")) {
      clearInterval(window.fleetPairingMonitor);
      return;
    }
    const snapshot = await loadBrowserDiscovery();
    if (!$("#pairingLive")) return;
    if (!snapshot) {
      $("#pairingLive").textContent = "未能读取浏览器状态，正在等待重试。";
      return;
    }
    const anyConnected = snapshot.browsers.some(b => b.connected);
    $("#pairingLive").textContent = snapshot.browsers.map(b =>
      (b.browser_kind === "edge" ? "Edge" : "Chrome") + " " + browserSyncStatus(b,anyConnected) +
      (b.connected ? " · " + b.detected_count + " 个账号槽位" : "")).join("　");
  };
  window.fleetPairingMonitor = setInterval(update, 4000);
  await update();
}

async function openExtensionPage(browser_kind) {
  try {
    await api("/api/system/open-extensions", {method:"POST", body:JSON.stringify({browser_kind})});
  } catch (e) { $("#pairingLive").textContent = e.message; }
}

async function testFleetNetwork(btn, target = "networkReport") {
  const report = document.getElementById(target);
  report.hidden = false;
  report.textContent = "正在核验 Google 和 NotebookLM 的 TLS 连接…";
  btn.disabled = true;
  try {
    const data = await api("/api/system/network-test", {method:"POST"});
    report.innerHTML = `<div class="probe-route">${esc(data.proxy || "直连")} · ${esc(data.ca)} · 本机直连 ${esc(data.no_proxy)}</div>`
      + data.results.map(row => `<p><b>${esc(row.host)}</b>　${row.latency_ms} ms${row.attempts>1?"（含一次重试）":""} · ${esc(row.error || "HTTP " + row.status)}
        <span class="pill ${row.ok ? "p-green":"p-red"}">${row.tls_verified ? esc(row.tls_version || "TLS 已验证") : "未验证"}</span>
        ${row.issuer ? " · " + esc(row.issuer) : ""}</p>`).join("")
      + (data.cleaned.length ? "已清理进程变量 " + data.cleaned.map(esc).join("、") : "");
  } catch (e) { report.textContent = "诊断失败，" + e.message; }
  finally { btn.disabled = false; }
}
