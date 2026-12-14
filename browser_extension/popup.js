const syncBtn = document.getElementById("syncBtn");
const statusBox = document.getElementById("statusBox");
const acctList = document.getElementById("acctList");
const automatic = document.getElementById("automatic");
const endpoint = document.getElementById("endpoint");

function render(result) {
  if (!result) return;
  statusBox.className = "status " + (result.ok ? "ok" : "err");
  statusBox.textContent = result.detail + (result.ts ? " · " + new Date(result.ts).toLocaleTimeString() : "");
  if (result.base) endpoint.textContent = result.base;
  acctList.replaceChildren();
  for (const row of result.results || []) {
    const container = document.createElement("div");
    container.className = "acct-item";
    const name = document.createElement("span");
    name.className = "acct-email";
    name.textContent = row.email;
    name.title = row.email;
    const status = document.createElement("span");
    status.className = "tag" + (row.ok ? " ok" : "");
    status.textContent = `#${row.authuser} · ` +
      ({created:"新增", matched:"已登记", disabled:"已停用", registration_disabled:"未自动登记"}[row.status] || "待检查");
    container.append(name, status);
    acctList.append(container);
  }
}

async function runSync() {
  syncBtn.disabled = true;
  statusBox.className = "status";
  statusBox.textContent = "正在连接本机 Fleet…";
  try {
    render(await FleetDiscovery.sync("manual", slot => {
      statusBox.textContent = "正在检查账号槽位 " + slot + "…";
    }));
  } finally { syncBtn.disabled = false; }
}

async function init() {
  const state = await chrome.storage.local.get(["enabled", "lastResult"]);
  automatic.checked = state.enabled !== false;
  render(state.lastResult);
  if (new URLSearchParams(location.search).get("autosync") === "1") return runSync();
  try {
    const cfg = await FleetDiscovery.connect();
    endpoint.textContent = cfg.base;
    document.getElementById("period").textContent = cfg.interval_minutes + " 分钟";
    if (!state.lastResult) statusBox.textContent = "本机已连接，可立即扫描。";
  } catch (e) { render({ok:false, detail:e.message}); }
}
syncBtn.addEventListener("click", runSync);
automatic.addEventListener("change", async () => {
  await chrome.storage.local.set({enabled:automatic.checked});
  if (automatic.checked) await runSync();
  else statusBox.textContent = "已暂停自动同步，仍可手动扫描。";
});
chrome.storage.onChanged.addListener(changes => {
  if (changes.lastResult) render(changes.lastResult.newValue);
});
init();
