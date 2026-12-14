/* Shared by the popup and MV3 worker. The popup never needs a worker reply. */
"use strict";
const FleetDiscovery = (() => {
  const MAX_AUTHUSER_SLOTS = 16;
  const FIRST_PORT = 8765;
  const LAST_PORT = 8775;
  const EMAIL = /^[a-z0-9_%+-]+(?:\.[a-z0-9_%+-]+)*@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/i;
  const ALARM = "fleet_discovery_v2";

  function identifyBrowser(ua = navigator.userAgent) {
    return /\bEdg(?:A|iOS)?\//i.test(ua) ? "edge" : "chrome";
  }

  function activeEmail(html) {
    // Scope to the account header when available. Never register a collaborator
    // mentioned in a notebook title, a support address, or an ambiguous list.
    const area = html.match(/WIZ_global_data\s*=\s*(\{.*?\})\s*;/s)?.[1] || html;
    const canonical = area.match(/"(?:oPEP7c|accountEmail)"\s*:\s*"([^"]+)"/i)?.[1];
    const emails = new Set();
    const candidates = canonical ? [canonical] :
      Array.from(area.matchAll(/"([^"\s<>@]{1,64}@[^"\s<>@]{1,253})"/g), match => match[1]);
    for (const value of candidates) {
      const email = value.toLowerCase();
      if (EMAIL.test(email) && !/^(?:no-?reply|support|help|privacy|abuse|press|example)@(?:accounts\.)?(?:google|gmail)\.com$/i.test(email)) {
        emails.add(email);
      }
    }
    return emails.size === 1 ? [...emails][0] : "";
  }

  async function connect() {
    const {port} = await chrome.storage.local.get("port");
    const ports = Array.from({length: LAST_PORT - FIRST_PORT + 1}, (_, i) => FIRST_PORT + i);
    if (ports.includes(port)) ports.unshift(...ports.splice(ports.indexOf(port), 1));
    for (const candidate of ports) {
      const base = `http://127.0.0.1:${candidate}`;
      try {
        const reply = await fetch(base + "/api/accounts/heartbeat-config?protocol=2", {
          cache: "no-store", redirect: "error", credentials: "omit", signal: AbortSignal.timeout(1600)
        });
        if (!reply.ok) continue;
        const config = await reply.json();
        if (config.service !== "notebooklm-fleet" || config.protocol !== 2 ||
            typeof config.token !== "string" || config.token.length < 24) continue;
        await chrome.storage.local.set({port: candidate});
        return {...config, base};
      } catch { /* absent or incompatible service */ }
    }
    throw new Error("未找到本机 Fleet v1 客户端。请启动桌面端后重试（8765–8775）。");
  }

  async function probe(slot) {
    const url = new URL("https://notebook.google.com/");
    url.searchParams.set("authuser", String(slot));
    const response = await fetch(url, {
      cache: "no-store", credentials: "include", redirect: "follow", signal: AbortSignal.timeout(8500)
    });
    const target = new URL(response.url);
    if (!response.ok || target.protocol !== "https:" ||
        !["notebook.google.com", "notebooklm.google.com"].includes(target.hostname)) return "";
    return activeEmail(await response.text());
  }

  async function scan(limit, progress, read = probe) {
    const accounts = [];
    const seen = new Set();
    let first = "", failures = 0;
    for (let slot = 0; slot < Math.min(limit, MAX_AUTHUSER_SLOTS); slot++) {
      progress?.(slot);
      let email;
      try { email = await read(slot); }
      catch { failures++; continue; }
      if (!email) continue;
      if (!slot) first = email;
      else if (email === first) break;
      if (seen.has(email)) continue;
      seen.add(email);
      accounts.push({email, authuser: slot});
    }
    return {accounts, failures};
  }

  async function ensureAlarm(period = 15) {
    const current = await chrome.alarms.get(ALARM);
    if (current?.periodInMinutes !== period) {
      await chrome.alarms.create(ALARM, {periodInMinutes: period});
    }
  }

  async function synchronize(reason, progress) {
    const state = await chrome.storage.local.get(["enabled", "instanceId"]);
    if (reason !== "manual" && state.enabled === false) return;
    const instanceId = state.instanceId || crypto.randomUUID();
    if (!state.instanceId) await chrome.storage.local.set({instanceId});
    const config = await connect();
    await ensureAlarm(config.interval_minutes);
    const {accounts, failures} = await scan(config.max_slots || MAX_AUTHUSER_SLOTS, progress);
    const reply = await fetch(config.base + "/api/accounts/sync-discovered-batch", {
      method: "POST", credentials: "omit", redirect: "error", signal: AbortSignal.timeout(15000),
      headers: {"Content-Type":"application/json", "X-Fleet-Heartbeat-Token":config.token},
      body: JSON.stringify({browser_kind:identifyBrowser(), instance_id:instanceId,
                            accounts, auto_register:config.auto_register})
    });
    if (!reply.ok) throw new Error(`同步未完成（HTTP ${reply.status}），请重试。`);
    const data = await reply.json();
    const detail = accounts.length
      ? `发现 ${accounts.length} 个，已同步 ${data.synced_count} 个，新增 ${data.created_count} 个。`
      : "已连接。当前未识别出账号，请确认此浏览器能访问已登录的 NotebookLM。";
    return {ok: !failures, results:data.results, base:config.base,
            detail:detail + (failures ? ` ${failures} 个槽位连接失败。` : "")};
  }

  async function sync(reason = "manual", progress) {
    const run = async () => {
      let result;
      try { result = await synchronize(reason, progress); }
      catch (error) { result = {ok:false, detail:error.message}; }
      if (!result) return;
      result.ts = Date.now();
      await chrome.storage.local.set({lastResult:result});
      return result;
    };
    if (!navigator.locks) return run();
    return navigator.locks.request("fleet-scan", run);
  }

  return {ALARM, connect, sync, scan, ensureAlarm, activeEmail, identifyBrowser};
})();
