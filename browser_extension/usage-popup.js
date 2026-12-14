"use strict";
(() => {
  const byId = id=>document.getElementById(id);
  const start=byId("measureUsage"),stop=byId("stopUsage"),info=byId("usageInfo"),slots=byId("usageRows");
  const actions={signed_out:"需要登录",identity_mismatch:"账号不匹配",wrong_page:"页面已切换",
    unavailable:"无法读取页面",timeout:"页面等待超时",unsupported:"无法识别用量",ambiguous:"未能确认账号",
    browser_closed:"标签已关闭或切换至前台",scan_failed:"扫描中断",empty:"未发现已登录账号",
    pairing:"配对未完成",disconnected:"请先打开桌面版",send_failed:"未能提交到桌面",paused:"已停止本轮"};
  function show(s) {
    if(!s)return;
    const active=s.running && Date.now()-s.ts<120000;
    start.disabled=!!active;
    stop.hidden=!active;
    const tag=s.preview?"仅预览":`桌面收到 ${s.sent||0} 份结果`;
    info.textContent=`${active?"检测中":"上次检测"}　${s.done||0}/${s.total||0} · 读到 ${s.ok||0} 个 · ${tag}`+
      (s.reason?" · "+(actions[s.reason]||s.reason):"")+
      (s.ts?" · "+new Date(s.ts).toLocaleTimeString():"");
    slots.replaceChildren();
    for(const row of s.slots||[]){
      const el=document.createElement("div");
      el.textContent=`#${row.slot}　`+(row.ok?`5 小时剩余 ${+(100-row.five_used).toFixed(2)}% · 本周剩余 ${+(100-row.weekly_used).toFixed(2)}%`:actions[row.reason]||"未取得数据");
      slots.append(el);
    }
  }
  async function startCheck() {
    start.disabled=true;
    byId("usageTrace").replaceChildren();
    try{
      info.textContent="正在检查已配对的账号…";
      const current=await chrome.tabs.getCurrent();
      if(!current){
        await chrome.tabs.create({url:chrome.runtime.getURL("popup.html?measure=1"),active:true});
        return;
      }
      await FleetUsage.manual();
    }catch{
      info.textContent="未能启动网页读取，请重新加载扩展或检查已登录账号。";
    }finally{ start.disabled=false; }
  }
  start.addEventListener("click",startCheck);
  if(new URLSearchParams(location.search).get("measure")==="1"){
    history.replaceState(null,"",chrome.runtime.getURL("popup.html"));
    void startCheck();
  }
  stop.addEventListener("click",async()=>{
    await chrome.storage.session.set({usageStop:true});
    info.textContent="当前标签检查结束后停止。";
  });
  chrome.storage.onChanged.addListener((change,area)=>{
    if(area==="session"&&change.usageProgress)show(change.usageProgress.newValue);
  });
  chrome.storage.session.get("usageProgress").then(r=>show(r.usageProgress));
})();
