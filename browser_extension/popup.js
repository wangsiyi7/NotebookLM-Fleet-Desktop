const syncBtn = document.getElementById("syncBtn");
const statusBox = document.getElementById("statusBox");
const acctList = document.getElementById("acctList");
const automatic = document.getElementById("automatic");
const endpoint = document.getElementById("endpoint");
const desktopOnly = document.getElementById("desktopOnly");

function destination(config) {
  if (!config?.base) return;
  const role = config.desktop_mode === true ? "桌面客户端" :
    config.desktop_mode === false ? "Web 服务" : "本机服务";
  endpoint.textContent = role + " · " + config.base;
  if (typeof config.desktopOnly === "boolean") desktopOnly.checked = config.desktopOnly;
  if (config.interval_minutes) document.getElementById("period").textContent = config.interval_minutes + " 分钟";
}

function render(result) {
  if (!result) return;
  statusBox.className = "status " + (result.ok ? "ok" : "err");
  statusBox.textContent = result.detail + (result.ts ? " · " + new Date(result.ts).toLocaleTimeString() : "");
  if (result.base) destination(result);
  else endpoint.textContent = "尚未连接本机客户端";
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
    if (row.ok && Number.isInteger(row.authuser) && row.authuser>=0 && row.authuser<16) {
      const link=document.createElement("a");
      link.href="https://notebook.google.com/?authuser="+String(row.authuser);
      link.target="_blank";
      link.rel="noopener noreferrer";
      link.title="打开对应账号的 Gemini Notebook，在设置中查看用量";
      link.textContent="打开";
      link.style.color="var(--accent)";
      container.append(name, status, link);
    } else {
      container.append(name, status);
    }
    acctList.append(container);
  }
}

let sequence = 0;
async function runSync() {
  const current = ++sequence;
  syncBtn.disabled = desktopOnly.disabled = true;
  statusBox.className = "status";
  statusBox.textContent = "正在查找桌面客户端…";
  try {
    render(await FleetDiscovery.sync("manual", (slot, config) => {
      destination(config);
      statusBox.textContent = "正在检查账号槽位 " + slot + "…";
    }));
  } catch (error) {
    render({ok:false,detail:error.message});
  } finally {
    if (sequence === current) syncBtn.disabled = desktopOnly.disabled = false;
  }
}

async function inspect(lastResult) {
  const current = ++sequence;
  try {
    const cfg = await FleetDiscovery.connect();
    if (sequence !== current) return;
    if (lastResult?.base === cfg.base) render(lastResult);
    else {
      acctList.replaceChildren();
      statusBox.className = "status";
      statusBox.textContent = lastResult?.base
        ? "连接目标已变化，请点击“扫描并同步账号”更新当前客户端。"
        : "已找到本机服务，请点击“扫描并同步账号”。";
    }
    destination(cfg);
  } catch (e) {
    if (sequence === current) render({ok:false, detail:e.message});
  }
}

async function init() {
  const state = await chrome.storage.local.get(["enabled", "lastResult", "desktopOnly"]);
  automatic.checked = state.enabled !== false;
  desktopOnly.checked = !!state.desktopOnly;
  if (new URLSearchParams(location.search).get("autosync") === "1") return runSync();
  await inspect(state.lastResult);
}
syncBtn.addEventListener("click", runSync);
automatic.addEventListener("change", async () => {
  await chrome.storage.local.set({enabled:automatic.checked});
  if (automatic.checked) await runSync();
  else statusBox.textContent = "已暂停自动同步，仍可手动扫描。";
});
desktopOnly.addEventListener("change", async () => {
  await chrome.storage.local.set({desktopOnly:desktopOnly.checked});
  await inspect();
});
chrome.storage.onChanged.addListener(changes => {
  if (changes.lastResult) {
    const result = changes.lastResult.newValue;
    render(result);
    // A previously running v2 worker may report a base without its role.
    if (result?.base && typeof result.desktop_mode !== "boolean" && !syncBtn.disabled) {
      void inspect(result);
    }
  }
});
init();
