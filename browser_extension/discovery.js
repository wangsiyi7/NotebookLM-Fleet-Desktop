/* Shared by the popup and MV3 worker. The popup never needs a worker reply. */
"use strict";
const FleetDiscovery = (() => {
  const MAX_AUTHUSER_SLOTS = 16;
  const FIRST_PORT = 8765;
  const LAST_PORT = 8775;
  const EMAIL = /^[a-z0-9_%+-]+(?:\.[a-z0-9_%+-]+)*@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/i;
  const ALARM = "fleet_discovery_v2";

  function identifyBrowser(ua = navigator.userAgent) {
    const edgeBrand = navigator.userAgentData?.brands?.some(item => /Microsoft Edge/i.test(item.brand));
    return edgeBrand || /\bEdg(?:A|iOS)?\//i.test(ua) ? "edge" : "chrome";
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

  async function candidateConfig(port) {
    if (!Number.isInteger(port) || port < FIRST_PORT || port > LAST_PORT) return null;
    const base = `http://127.0.0.1:${port}`;
    async function get(path) {
      const reply = await fetch(base + path, {
        cache:"no-store", redirect:"error", credentials:"omit", signal:AbortSignal.timeout(25000)
      });
      if (!reply.ok) throw new Error("本机服务未就绪");
      return reply.json();
    }
    try {
      const config = await get("/api/accounts/heartbeat-config?protocol=2");
      if (config.service !== "notebooklm-fleet" || config.protocol !== 2 ||
          typeof config.token !== "string" || config.token.length < 24) return null;
      // v1.0.0 already exposes its actual window state here. Both the daemon
      // and desktop implement protocol 2 and may use different databases.
      const info = typeof config.desktop_mode === "boolean" ? config : await get("/api/system/info");
      if (typeof info.desktop_mode !== "boolean" || (info.port != null && info.port !== port)) return null;
      return {...config, base, port, desktop_mode:info.desktop_mode};
    } catch { return null; }
  }

  async function connect() {
    const {port, desktopOnly} = await chrome.storage.local.get(["port", "desktopOnly"]);
    const ports = Array.from({length: LAST_PORT - FIRST_PORT + 1}, (_, i) => FIRST_PORT + i);
    if (ports.includes(port)) ports.unshift(...ports.splice(ports.indexOf(port), 1));

    if (desktopOnly && ports.includes(port)) {
      const paired = await candidateConfig(port);
      if (paired?.desktop_mode) return {...paired,desktopOnly:true};
    }
    // The first compatible port can be a headless Fleet left running for other
    // tasks. Never send a batch until the destination has been selected.
    const probes = ports.map(candidateConfig);
    let selected;
    try {
      selected = await Promise.any(probes.map(async probe => {
        const result = await probe;
        if (!result?.desktop_mode) throw new Error("无桌面窗口");
        return result;
      }));
    } catch {
      const matches = (await Promise.all(probes)).filter(Boolean);
      if (desktopOnly) {
        throw new Error("未找到已配对的桌面客户端。请启动桌面版后重试，数据未发往其他服务。");
      }
      if (matches.length === 0) throw new Error("未找到本机 Fleet v1 客户端。请启动桌面端后重试（8765–8775）。");
      if (matches.length > 1 && !matches.some(row => row.port === port)) {
        throw new Error("检测到多个 Web 服务。请启动桌面客户端后重新同步。");
      }
      selected = matches[0];
    }
    const target = {port:selected.port};
    // Once paired, a sleeping or restarting desktop must not silently redirect
    // future scans to a web server. A user can explicitly allow that fallback.
    if (desktopOnly === undefined && selected.desktop_mode) target.desktopOnly = true;
    await chrome.storage.local.set(target);
    return {...selected, desktopOnly:target.desktopOnly ?? desktopOnly ?? false};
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
    const accounts = [], seen = new Set(), failed = new Set(), empty = [];
    let first = "";
    async function inspect(slot) {
      progress?.(slot);
      let email;
      try { email = await read(slot); }
      catch { failed.add(slot); return ""; }
      failed.delete(slot);
      if (!email || seen.has(email)) return email;
      seen.add(email);
      accounts.push({email, authuser:slot});
      return email;
    }
    for (let slot = 0; slot < Math.min(limit, MAX_AUTHUSER_SLOTS); slot++) {
      const email = await inspect(slot);
      if (!email) { empty.push(slot); continue; }
      if (!slot) first = email;
      else if (email === first) break;
    }
    // A failed request or a gap before another valid slot gets one more read.
    // Never fill a missing slot with the email remembered from a previous scan.
    const last = accounts.length ? accounts[accounts.length-1].authuser : -1;
    const retry = Array.from(new Set([...failed, ...empty.filter(slot => slot < last)]));
    for (const slot of retry.slice(0, 2)) await inspect(slot);
    accounts.sort((a,b) => a.authuser-b.authuser);
    return {accounts, failures:failed.size};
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
    const target = {base:config.base, desktop_mode:config.desktop_mode,
                    desktopOnly:config.desktopOnly, interval_minutes:config.interval_minutes};
    const {accounts, failures} = await scan(config.max_slots || MAX_AUTHUSER_SLOTS,
                                              slot => progress?.(slot, target));
    const reply = await fetch(config.base + "/api/accounts/sync-discovered-batch", {
      method: "POST", credentials: "omit", redirect: "error", signal: AbortSignal.timeout(45000),
      headers: {"Content-Type":"application/json", "X-Fleet-Heartbeat-Token":config.token},
      body: JSON.stringify({browser_kind:identifyBrowser(), instance_id:instanceId,
                            accounts, auto_register:config.auto_register})
    });
    if (!reply.ok) throw new Error(`同步未完成（HTTP ${reply.status}），请重试。`);
    const data = await reply.json();
    const detail = accounts.length
      ? `发现 ${accounts.length} 个，已同步 ${data.synced_count} 个，新增 ${data.created_count} 个。`
      : "已连接。当前未识别出账号，请确认此浏览器能访问已登录的 NotebookLM。";
    return {ok: !failures, results:data.results, ...target,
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

  return {ALARM, candidateConfig, connect, sync, scan, ensureAlarm, activeEmail, identifyBrowser};
})();
