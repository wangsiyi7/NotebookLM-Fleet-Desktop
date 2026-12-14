/* Account metadata and health. No credentials are presented in the UI. */
async function loadBrowserDiscovery() {
  const box = $("#browserLinks");
  if (!box) return;
  try {
    const data = await api("/api/system/browser-discovery");
    STATE.discovery = data;
    box.innerHTML = data.browsers.map(b => {
      const name = b.browser_kind === "edge" ? "Microsoft Edge" : "Google Chrome";
      const last = b.last_seen ? new Date(b.last_seen).toLocaleString() : "等待首次连接";
      return `<article class="browser-link">
        <header><strong>${name}</strong><span class="pill ${b.connected ? "p-green":"p-gray"}">
        ${b.connected ? "已连接" : b.last_seen ? "心跳超时" : "等待配对"}</span></header>
        <p class="hint">${b.profiles.length} 个配置文件 · ${b.connected_profiles} 个活跃连接 · ${b.detected_count} 个账号槽位</p>
        <small class="hint">${esc(last)}</small>
        <details><summary>查看配置与安装路径</summary>
          <p class="hint">${esc(b.executable || "未检测到可执行文件")}</p>
          ${b.profiles.map(p => `<div class="profile-row"><span class="identity-icon">${esc(p.initial)}</span>
            <span>${esc(p.name)} · ${esc(p.directory)}<br><small>${esc(p.email || "未提供主邮箱")}</small></span></div>`).join("") || '<p class="hint">未读取到可用的浏览器配置。</p>'}
          <p class="hint">配置中的主邮箱仅作识别参考。只有扩展完成握手后才会显示连接。</p>
        </details></article>`;
    }).join("");
  } catch(e) {
    box.textContent = "浏览器检查失败，" + e.message;
  }
}

async function openKeepaliveGuideModal() {
  await loadBrowserDiscovery();
  const data = STATE.discovery;
  if (!data) return;
  showModal(`<h3>连接 Edge 或 Chrome</h3>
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
    await loadBrowserDiscovery();
    if ($("#pairingLive")) $("#pairingLive").textContent = STATE.discovery.browsers
      .map(b => b.browser_kind + (b.connected ? " 已连接" : " 等待握手")).join("　");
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
