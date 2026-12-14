/* Read-only snapshots from one explicitly selected loopback Fleet.
 * The desktop account table and scheduler always retain their own state. */
const FleetQuotaSource = (() => {
  "use strict";
  const byId = id => document.getElementById(id);
  const key = row => typeof row.email === "string" ? row.email.trim().toLowerCase() : "";
  const validPercent = n => Number.isFinite(n) && n >= 0 && n <= 100 ? n : null;
  const localTime = text => {
    const date = new Date(String(text || "").replace(" ", "T"));
    return Number.isFinite(date.getTime()) ? date.getTime() : null;
  };
  const validPort = value => /^87(?:6[5-9]|7[0-5])$/.test(String(value)) && String(value) !== location.port;
  let port = "", identity = "", inFlight = null, sequence = 0;
  let snapshots = new Map(), message = "", failed = false;

  function unique(rows) {
    const result = new Map();
    for (const row of rows) {
      if (!row || typeof row !== "object") continue;
      const email = key(row);
      if (email && email.includes("@")) result.set(email, result.has(email) ? null : row);
    }
    return result;
  }

  function normalizeMetrics(src) {
    if (!src || typeof src !== "object") return null;
    const five = validPercent(src.five_hour_remaining_pct);
    const week = validPercent(src.weekly_remaining_pct);
    const at = localTime(src.quota_captured_at);
    if ((five === null && week === null) || at === null || at > Date.now() + 60000) return null;
    return {five_hour_remaining_pct:five, weekly_remaining_pct:week, captured:at};
  }

  function matching(local, remote, ids, fallback) {
    const desktop = unique(local), original = unique(remote), matched = new Map();
    for (const [email, account] of desktop) {
      const src = original.get(email);
      if (!account?.enabled || !ids.has(String(account.id)) || !src?.enabled) continue;
      const current = src.nlm_auth_status === "ok" && ["ready","exhausted","depleted"].includes(src.quota_status);
      const expired = src.nlm_auth_status === "expired";
      const previous = snapshots.get(email);
      const samePair = previous && previous.accountId===account.id && previous.sourceId===src.id;
      let values;
      if (current) {
        values = normalizeMetrics(src);
      } else if (expired || (src.nlm_auth_status==="ok" && src.quota_status==="error")) {
        // Older 1.0.0 servers only expose the most recent sample. Accept a
        // recovered measurement only when both identities still match.
        const old = fallback.find(row => row?.accountId===account.id && row.sourceId===src.id);
        const choices = [normalizeMetrics(src.last_successful_quota), normalizeMetrics(old)];
        if (samePair) choices.push(previous);
        const failedAt = localTime(src.quota_captured_at);
        values = choices.filter(v => v && failedAt !== null && v.captured <= failedAt)
          .sort((a,b)=>b.captured-a.captured)[0];
      }
      if (!values) continue;
      matched.set(email, Object.freeze({
        accountId:account.id, sourceId:src.id, captured:values.captured,
        historical:!current, expired,
        five_hour_remaining_pct:values.five_hour_remaining_pct,
        weekly_remaining_pct:values.weekly_remaining_pct,
        five_hour_resets_at:!current || localTime(src.five_hour_resets_at) === null ? null : src.five_hour_resets_at,
        tier:["free","pro","ultra"].includes(src.tier) ? src.tier : null
      }));
    }
    return matched;
  }

  async function fetchSnapshots(targetPort, local, ids) {
    if (!validPort(targetPort) || !["127.0.0.1","localhost"].includes(location.hostname)) {
      throw Error("请选择另一个本机 Fleet 端口");
    }
    const base = "http://127.0.0.1:" + targetPort;
    async function request(path) {
      const r = await fetch(base + path, {
        method:"GET", credentials:"omit", cache:"no-store", redirect:"error",
        referrerPolicy:"no-referrer", signal:AbortSignal.timeout(22000)
      });
      if (!r.ok) throw Error("读取原服务失败");
      return r.json();
    }
    const health = await request("/api/health");
    if (health.service !== "notebooklm-fleet" || health.status !== "ok") throw Error("无法确认本机服务");
    const data = await request("/api/accounts?quota_view=true");
    if (!Array.isArray(data.accounts)) throw Error("数据格式不兼容");
    let fallback = [];
    if (data.quota_view !== 1 && STATE.settings?.quota_reference_history) {
      try {
        const recovery = JSON.parse(STATE.settings.quota_reference_history);
        if (recovery.port === targetPort && Array.isArray(recovery.rows)) fallback = recovery.rows;
      } catch { /* Ignore a malformed local snapshot. */ }
    }
    return matching(local, data.accounts, ids, fallback);
  }

  // Prefer the independent desktop reading for this row only. Reference
  // samples remain read-only and never make an account eligible to run tasks.
  function displayed(a) {
    const old=snapshots.get(key(a));
    if(!a.enabled || a.nlm_auth_status!=="ok" || !["ready","exhausted","depleted"].includes(a.quota_status))return old;
    const values=normalizeMetrics(a);
    if (!values) return old;
    const stale=Date.now()-values.captured > Math.max(30, 3*Number(STATE.settings?.poll_interval_min||12))*60000;
    if(stale && old && !old.historical && old.captured>values.captured)return old;
    return {...values,desktop:true,sourceId:null,accountId:a.id,historical:stale,expired:false,
      tier:a.tier,five_hour_resets_at:stale?null:a.five_hour_resets_at};
  }
  function summary() {
    if(!snapshots.size)return null;
    const all = (STATE.accounts||[]).map(displayed).filter(Boolean);
    if (!all.length) return null;
    const entries = all.filter(item => !item.historical);
    const samples = entries.length ? entries : all;
    function mean(field) {
      const values = entries.map(x => x[field]).filter(Number.isFinite);
      return values.length ? values.reduce((a,b) => a+b, 0) / values.length : null;
    }
    return {
      count:entries.length, historical:all.length - entries.length, matched:all.length, desktop:all.filter(x=>x.desktop&&!x.historical).length,
      five:mean("five_hour_remaining_pct"), week:mean("weekly_remaining_pct"),
      oldest:Math.min(...samples.map(s => s.captured)), latest:Math.max(...samples.map(s => s.captured))
    };
  }

  function printDate(timestamp, full=false) {
    return new Date(timestamp).toLocaleString("zh-CN", {
      ...(full ? {month:"2-digit",day:"2-digit"} : {}),
      hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false
    });
  }
  function paint() {
    const info = summary(), status = byId("quotaSourceStatus");
    const board = byId("quotaSourceBar");
    const label = port ? (info?.desktop?"桌面实测优先 · ":"")+"原服务 127.0.0.1:" + port + " 只读" : "";
    if (board) {
      board.hidden = !port;
      board.classList.toggle("source-error", failed);
      byId("quotaSourceName").textContent = label;
      byId("readQuotaSource").disabled = !!inFlight;
      let detail = message;
      if (info) {
        const since = printDate(info.oldest,true);
        const range = info.latest === info.oldest ? since : since + " – " + printDate(info.latest);
        const stale = Date.now() - info.oldest > 30 * 60000 ? " · 部分快照超过 30 分钟" : "";
        const counts = info.historical ? `${info.matched} 个账号 · 有效 ${info.count} · 历史 ${info.historical}（不计入均值）` : `${info.count} 个账号`;
        detail = `${counts} · 测量时间 ${range}${stale}。只有独立登录的账号可执行 CH2 任务。`;
      }
      byId("quotaSourceDetail").textContent = detail;
      if (status) status.textContent = port ? label + "　" + detail : "仅使用本客户端的授权与实测数据。";
      const ledger = byId("ledgerQuotaSource");
      if (ledger) {
        ledger.hidden = !port;
        ledger.textContent = info ? label + "　已匹配 " + info.matched + " 个账号" + (info.historical ? "，其中 " + info.historical + " 个为历史读数" : "") + "。此页授权状态仅代表本客户端。" : label + "　" + detail;
      }
    }
  }

  function refresh() {
    const value = String(STATE.settings?.quota_reference_port || "");
    const ids = new Set(String(STATE.settings?.quota_reference_account_ids || "").split(",").filter(x => /^\d+$/.test(x)));
    const local = STATE.accounts || [];
    const signature = JSON.stringify([value,Array.from(ids),local.map(a=>[a.id,key(a),a.enabled])]);
    if (inFlight && identity === signature) return inFlight;
    const changed = signature !== identity;
    identity = signature;
    const current = ++sequence;
    if (changed) snapshots = new Map();
    port = validPort(value) ? value : "";
    failed = false;
    if (!port || !local.length || !ids.size) {
      message = port ? "没有选中可匹配的本机账号，请重新选择额度来源。" : "";
      inFlight = null;
      snapshots.clear();
      paint();
      return Promise.resolve();
    }
    message = "正在读取原服务的额度快照…";
    inFlight = fetchSnapshots(port, local, ids).then(data => {
      if (sequence !== current) return;
      snapshots = data;
      if (!data.size) {
        failed = true;
        message = "没有找到邮箱一致且已测额的账号，当前显示桌面数据。";
      }
    }).catch(() => {
      if (sequence !== current) return;
      snapshots.clear();
      failed = true;
      message = "暂时无法读取原服务，已隐藏旧快照。请检查端口或启动原服务。";
    }).finally(() => {
      if (sequence === current) { inFlight = null; paint(); }
    });
    paint();
    return inFlight;
  }
  return {
    refresh, summary, validPort, printDate,
    get:account => snapshots.size ? displayed(account) : undefined,
    get port(){ return port; },
    get active(){ return snapshots.size > 0; }
  };
})();
