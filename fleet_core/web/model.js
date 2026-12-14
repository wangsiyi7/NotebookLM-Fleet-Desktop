/* 只处理目录投影。共享本只显示一次，执行账号由显式选择决定。 */
(function (scope) {
  "use strict";
  const labels = {
    done:"已完成", partial:"部分完成", running:"进行中", queued:"等待处理", no_match:"无匹配",
    uncertain:"待核实", blocked:"未执行", restricted:"访问已受限", removed:"资料已移除",
    pending:"已入队", waiting_quota:"等待额度", deferred_later:"云端生成中", failed:"失败", canceled:"已取消"
  };
  const esc = value => String(value ?? "").replace(/[&<>"']/g, c =>
    ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
  const stamp = n => new Date(n*1000).toLocaleString("zh-CN",{month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false});
  const id = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), x => x.toString(16).padStart(2,"0")).join("");
  const label = key => Object.hasOwn(labels,key) ? labels[key] : "未确认";
  function group(entries, query="", filter="") {
    const q = query.trim().toLowerCase();
    const byBook = new Map();
    for (const row of entries) {
      if (filter==="ready" ? !!row.blocked : filter && row.account!==filter) continue;
      const list=byBook.get(row.book)||[];
      list.push(row);
      byBook.set(row.book,list);
    }
    const result=[];
    for (const [book,rows] of byBook) {
      if (q && !rows.some(r => [r.title,r.label].some(s=>String(s).toLowerCase().includes(q)))) continue;
      // 有多个账号时保留全部，不自动指定消费身份。
      result.push({book,rows,local:rows[0].kind==="local",title:rows[0].title});
    }
    return result;
  }
  function reason(items, entries) {
    if (!items.length) return "先从资料库选择至少一项";
    if (items.length>12) return "每轮最多选择 12 本";
    const known=new Map(entries.map(r=>[r.entry,r]));
    const seen=new Set();
    for (const item of items) {
      const row=known.get(item.entry);
      if (!row) return "有资料已移除或账号发生变化，请移除该项并重新选择";
      if (seen.has(row.book)) return "同一本共享笔记本只能选一个账号";
      if (Array.isArray(item.source_ids)&&!item.source_ids.length) return "请选择来源或明确使用全部";
      seen.add(row.book);
    }
    return "";
  }
  const api={esc,stamp,id,label,group,reason};
  if (typeof module==="object" && module.exports) module.exports=api;
  else scope.FleetModel=Object.freeze(api);
})(globalThis);
