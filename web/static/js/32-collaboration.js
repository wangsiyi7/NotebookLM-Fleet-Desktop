/* 共同入口。所有笔记本、授权状态、价格和任务都来自当前本机服务。 */
(() => {
  "use strict";
  const types = {
    slide_deck:["幻灯片","用简体中文制作一套演示稿。开场提出问题，每页只讲一个要点，关键数字标明来源，末页给出可执行的结论。"],
    cinematic_video:["电影级视频","先提出一个矛盾，再以连续镜头呈现证据与转折。旁白简洁，字幕仅保留关键词，最终回到开场问题。"],
    audio:["音频概览","安排两位主持人分别提出质疑和解释证据。用一个生活例子讲清难点，最后归纳三条听众可以复述的结论。"],
    video:["讲解视频","按问题、机制、例证和局限四部分展开。用时间线或因果图展示关系，避免虚构引文。"],
    infographic:["信息图","用单幅纵向信息图解释最重要的因果关系。保留直接比较所需的单位与样本范围，用短标题标出关键结论。"],
    mind_map:["思维导图","以材料主问题为中心，组织概念、证据、反例和应用。每个分支使用材料中的术语。"],
    flashcards:["闪卡","用单一概念设计每张卡片，正面给问题，背面写定义和一个反例。"],
    quiz:["测验","设计循序渐进的理解与应用题。给出正确选项、解释以及常见误解的纠正。"],
    report:["简报","从决策者角度归纳结论、可信证据和风险，清楚区分数据与推断。"],
    study_guide:["学习指南","为第一次学习本主题的人安排概念、练习与自测，并指出哪些来源适合继续阅读。"],
    data_table:["数据表","只提取可比较的原始数据，按指标、数值、单位、时间范围和来源排列，缺失处留空。"],
    long_comic:["漫画","以一名好奇的观察者为主角，分镜呈现一个问题从提出到解决的过程。每格只突出一个动作和一句对白，依据来源收尾。"],
    site:["交互站","围绕一个核心问题设计可探索的站点。先给出来源与背景，再安排交互式对照、知识核对和延伸阅读。"]
  };
  const labels = {done:"已完成", pending:"排队中", running:"正在派发", waiting_quota:"等待额度",
    deferred_later:"云端生成中", failed:"未完成", canceled:"已取消"};
  const policies = {imminent_reset:"优先即将刷新", max_remaining:"优先余额最多", conserve_ultra:"优先保留 Ultra", balanced:"均衡使用"};
  const h = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
  const pc = x => x == null ? "未测" : Number(x).toFixed(2) + "%";
  const el = document.createElement("dialog");
  el.id = "collabStudio";
  el.className = "fleet-dialog co";
  el.setAttribute("aria-labelledby","coTitle");
  document.body.append(el);
  const one = selector => el.querySelector(selector);
  const all = selector => [...el.querySelectorAll(selector)];
  const checked = group => all('input[name="'+group+'"]:checked').map(x=>x.value);
  const title = (heading, info="") => `<header class="co-top"><div><span class="co-kicker">协作 Studio</span>
    <h2 id="coTitle">${h(heading)}</h2>${info}</div><button type="button" class="co-close" aria-label="关闭协作面板" data-co="close">×</button></header>`;
  const status = '<p id="coStatus" role="status" aria-live="polite"></p>';
  let data, others = [], busy=false, timer, requestNo=0, recent=[], focusNative=false, pollCount=0;
  async function call(url, payload){
    const resp=await fetch("/api/"+url,payload===undefined?{cache:"no-store"}:
      {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
    const r=await resp.json().catch(()=>({}));
    if(!resp.ok)throw Error(typeof r.detail==="string"?r.detail:r.detail?.[0]?.msg || "服务响应异常 ("+resp.status+")");
    return r;
  }
  const path = (action,id=data.notebook_id) => `notebooks/${id}/${action}`;
  function say(text, error=false){
    if(!one("#coStatus"))return;
    one("#coStatus").textContent=text;
    one("#coStatus").classList.toggle("is-error",error);
  }
  function candidates(){return data.candidates.filter(r=>checked("coActor").includes(String(r.id)));}
  function languages(){
    return Object.entries({zh_Hans:"简体中文",zh_Hant:"繁體中文",en:"英语",ja:"日语",ko:"韩语",fr:"法语",de:"德语",es:"西班牙语", [data.language]:({zh_Hans:"简体中文",zh_Hant:"繁體中文",en:"英语",ja:"日语",ko:"韩语"})[data.language]||data.language})
      .map(([key,value])=>`<option value="${h(key)}" ${key===data.language?"selected":""}>${h(value)}</option>`).join("");
  }
  function clock(){
    for(const item of all("[data-reset]")){
      const left=Date.parse(item.dataset.reset)-Date.now();
      let mins=Math.max(0,Math.floor(left/60000));
      const soon=left>0 && mins<60 && +item.dataset.pct>0;
      item.closest(".co-radar-card").classList.toggle("soon",soon);
      item.textContent= !item.dataset.reset ? "重置时间未知" : left <= 0 ? "已到重置时间，请测额" :
        (soon?"即将刷新 · 优先消耗 · ":"")+(mins>=60?Math.floor(mins/60)+" 小时 ":"")+(mins%60)+" 分钟后重置";
    }
  }
  function radar(){
    return data.candidates.map(x=>`<article class="co-radar-card">
      <div><strong title="${h(x.email)}">${h(x.alias)}</strong><b>${pc(x.five_hour_remaining_pct)}</b></div>
      <progress max="100" aria-label="${h(x.alias)} 5 小时余量" ${x.five_hour_remaining_pct==null?"":'value="'+Number(x.five_hour_remaining_pct)+'"'}></progress>
      <small>${x.online?h(x.tier.toUpperCase()):"待授权"} · 周余 ${pc(x.weekly_remaining_pct)} · 空位 ${x.remaining_deferred_artifact_generations??"—"}/6</small>
      <small data-pct="${Number(x.five_hour_remaining_pct)}" data-reset="${h(x.five_hour_resets_at)}"></small>
    </article>`).join("");
  }
  function build(){
    const pick=data.recommended_account_id;
    el.innerHTML=title(data.title,`<small>所有者 ${h(data.owner.alias)}　·　${data.source_count} 个来源　·　${data.is_public?"已公开链接":"未公开链接"}　·　${data.editors.length} 位编辑者</small>`)+
    `<div class="co-scroll">
       <div class="co-row"><h3>账号余量 <small>5 小时窗口</small></h3><button class="btn sm" data-co="refresh">重新测额</button></div>
       <div class="co-radar">${radar()}</div>
       <div class="co-columns">
        <section>
          <div class="co-row"><h3>来源 <small id="coCount"></small></h3><label><input id="coAll" type="checkbox" checked> 全选就绪来源</label></div>
          <div class="co-source-list">${data.sources.map(s=>`<label><input type="checkbox" name="coSource" value="${h(s.id)}" ${s.ready?"checked":"disabled"}><span>${h(s.title)}${s.ready?"":" · 未就绪"}</span></label>`).join("")||"<p>添加来源后即可生成。</p>"}</div>
          ${others.length?`<details class="co-extra" open><summary>另选 ${others.length} 本，使用各自全部来源</summary>${others.map(n=>`<label><input type="checkbox" name="coBook" value="${Number(n.id)}" checked>${h(n.title)}</label>`).join("")}</details>`:""}
          <div class="co-row"><h3>生成内容</h3><select id="coLanguage" aria-label="生成语言">${languages()}</select></div>
          <div class="co-types">${Object.entries(types).slice(0,-2).map(([key,[name]])=>`<label><input type="checkbox" name="coType" value="${key}" ${key==="slide_deck"?"checked":""}>${name}</label>`).join("")}</div>
          <div class="co-row"><h3><label for="coPrompt">提示词</label></h3><select id="coTemplate" aria-label="选择提示词模板"><option value="">插入模板</option>${Object.entries(types).map(([k,[v]])=>`<option value="${k}">${v}</option>`).join("")}</select></div>
          <textarea id="coPrompt" rows="4" maxlength="10000" placeholder="可留空，或插入模板后继续编辑"></textarea>
        </section>
        <section>
          <div class="co-row"><h3>执行账号与权限</h3><select id="coStrategy" aria-label="账号选择策略"><option value="">手动选择</option>${Object.entries(policies).map(([k,v])=>`<option value="${k}">${v}</option>`).join("")}</select></div>
          <div id="coMatrix">${data.candidates.map(x=>`<div>
            <label title="${h(x.blocked || x.email)}"><input type="checkbox" name="coActor" value="${x.id}" ${!x.online?"disabled":x.id===pick?"checked":""}>
              <span><b>${h(x.alias)}</b><small>${h(x.email)}</small></span><em>${x.is_owner?"所有者":x.is_editor?"编辑者":"待授权"}</em>
              <strong>${x.online?pc(x.five_hour_remaining_pct):"离线"}</strong></label>
              <input class="co-angle" data-angle="${x.id}" aria-label="${h(x.alias)} 的独立提示" placeholder="仅此账号的补充视角" maxlength="1600" hidden>
            </div>`).join("")}</div>
          <label class="co-check"><input id="coGrant" type="checkbox" ${data.auto_grant_editor?"checked":""}> 生成前自动授予编辑权限，不发通知</label>
          <div class="co-buttons"><button class="btn sm" data-co="grant">为所选账号授予 Editor</button>
            ${data.is_public?'<button class="btn sm" data-co="copylink">复制公开链接</button>':data.can_publish===false?'<small>组织禁止公开</small>':'<button class="btn sm" data-co="publish">开启公开链接…</button>'}</div>
          <div class="co-summary"><b id="coEstimate"></b><div id="coCosts"></div></div>
          <details id="coNative" ${focusNative?"open":""}><summary>原生 Studio · 漫画与交互站</summary>
            <p>选中一个账号即可打开原笔记本。提示词可复制到原生工作区。</p>
            <label>打开方式<select id="coMode"><option value="embedded_webview">内嵌 Edge 分屏</option><option value="edge_profile">本机 Edge</option><option value="isolated_browser">独立浏览器</option></select></label>
            <small>首次打开请在对应配置中完成登录。</small>
            <div class="co-buttons"><button class="btn sm" data-co="copy">复制提示词</button><button class="btn sm" data-co="open">打开原生 Studio</button></div>
          </details>
        </section>
       </div>
       <div class="co-row"><h3>协作记录</h3><div class="co-buttons"><button class="btn sm" data-co="audit">核对云端</button><button class="btn sm" data-co="export">导出审计</button></div></div>
       <div id="coAudit"></div>
    </div><footer>${status}<button class="btn primary" id="coSubmit" data-co="submit">借额度生成</button></footer>`;
    clock();update();
    if(focusNative)one("#coNative").scrollIntoView({block:"nearest"});
  }
  function update(){
    if(!data || !one("#coSubmit"))return;
    const typesNow=checked("coType"), sources=checked("coSource");
    const total=data.sources.filter(s=>s.ready).length;
    const count=1+checked("coBook").length;
    const strategy=one("#coStrategy").value;
    const selected=candidates(), automatic=!!strategy;
    one("#coAll").checked=!!total && total===sources.length;
    one("#coAll").indeterminate=!!sources.length && sources.length<total;
    one("#coAll").disabled=!total;
    one("#coCount").textContent="已选 "+sources.length+" / "+data.sources.length;
    all("[data-angle]").forEach(field=>{
      field.hidden=automatic || selected.length<2 || !selected.some(x=>String(x.id)===field.dataset.angle);
    });
    const canUse = x => !x.blocked && (!typesNow.includes("cinematic_video") || x.tier==="ultra");
    const possible=data.candidates.filter(x=>!x.is_owner && canUse(x));
    const order=x=> strategy==="max_remaining"?-x.five_hour_remaining_pct:
      strategy==="conserve_ultra"?((x.tier==="ultra"?200:0)-x.five_hour_remaining_pct):
      strategy==="balanced"? x.local_in_flight*200-Math.min(x.five_hour_remaining_pct,x.weekly_remaining_pct||0):
      (x.minutes_to_reset ?? 9999);
    possible.sort((a,b)=>order(a)-order(b));
    const used=automatic?possible.slice(0,1):selected;
    const plans=count*typesNow.length*(automatic?1:selected.length);
    const prices=used.map(x=>{
      const valid=typesNow.every(k=>x.costs[k]!=null);
      const price=valid ? typesNow.reduce((v,k)=>v+x.costs[k],0)*count:null;
      return `<div><span>${h(x.alias)} · ${h(x.tier.toUpperCase())}</span><b>${valid?"约 "+pc(price):"暂无报价"}</b></div>`;
    });
    let why="";
    if(!sources.length)why="请选择至少一个就绪来源";
    else if(!typesNow.length || typesNow.length>6)why="请选择 1 至 6 种内容";
    else if(!used.length)why=automatic?"暂无符合条件的副号":"请选择执行账号";
    else if(!automatic && selected.some(x=>typesNow.includes("cinematic_video") && x.tier!=="ultra"))why="电影级视频需要 Ultra";
    else if(!automatic && selected.some(x=>!x.is_owner && !x.is_editor) && !one("#coGrant").checked)why="请先授予所选账号编辑权限";
    else if(!automatic && selected.some(x=>x.blocked))why=selected.find(x=>x.blocked).blocked;
    else if(!automatic && count*typesNow.length>6)why="每个账号最多 6 个槽位，请减少笔记本或生成类型";
    else if(plans>150)why="每批最多 150 项";
    one("#coEstimate").textContent=why || (plans+" 项任务 · 预计使用 5 小时额度");
    one("#coCosts").innerHTML=prices.join("")+(automatic?"<small>自动策略会在派发时重新测额，以上为当前推荐。</small>":"");
    one("#coSubmit").disabled=!!why || busy;
    one("#coSubmit").textContent="借额度生成"+(plans?" · "+plans+" 项":"");
    one('[data-co="grant"]').disabled=automatic || !selected.some(x=>!x.is_owner && !x.is_editor);
    one('[data-co="open"]').disabled=automatic || selected.length!==1;
    one('[data-co="copy"]').disabled=!one("#coPrompt").value.trim();
    all('input[name="coActor"]').forEach(box=>{
      box.disabled=automatic || !data.candidates.find(x=>x.id===+box.value)?.online;
    });
  }
  async function audit(refresh=false){
    if(!one("#coAudit"))return;
    const slot=one("#coAudit");
    let result;
    if(refresh) result=await call("studio-audit/refresh",{});
    const log=await call("studio-audit?limit=200");
    if(one("#coAudit")!==slot)return;
    const rows=log.items.filter(t=>!data || t.notebook_id===data.notebook_id || recent.includes(t.batch_id));
    one("#coAudit").innerHTML=rows.length?
      `<table><thead><tr><th>笔记本与类型</th><th>执行账号</th><th>进度</th><th>5 小时余量变化</th><th>实测差值</th></tr></thead><tbody>${rows.map(t=>`<tr>
        <td>${h(t.notebook_title)}<small>${h(types[t.task_type]?.[0]||t.task_type)} · ${h(t.batch_id)}</small></td>
        <td>${h(t.executor_alias)}${t.policy==="native_observation"?"（观察）":""}</td><td>${h(labels[t.status]||t.status)}<small>${h(t.error_msg || t.artifact_title || (t.status==="pending"||t.status==="waiting_quota"?t.result_text:""))}</small></td>
        <td>${pc(t.before_remaining_pct)} → ${pc(t.after_remaining_pct)}</td><td>${t.actual_delta_5h_pct==null?"—":pc(t.actual_delta_5h_pct)}</td></tr>`).join("")}</tbody></table>`:
      "<p>暂无协作记录。派发后可在这里核对进度和实测用量。</p>";
    if(refresh)say(result.busy?"正在同步云端进度":`已更新 ${result.updated} 项${result.errors?"，有 "+result.errors+" 个笔记本暂不可读":""}`,!!result.errors);
    if(rows.some(r=>["running","pending","waiting_quota","deferred_later"].includes(r.status)))pollCount=6;
  }
  async function chooseBook(query=""){
    const seq=++requestNo;
    const r=await call("notebooks?only_owner=true&limit=60&q="+encodeURIComponent(query));
    if(seq!==requestNo || !one("#coBooks"))return;
    one("#coBooks").innerHTML=r.notebooks.map(b=>`<button data-book="${b.id}"><b>${h(b.title)}</b><small>${h(b.account_alias)} · ${b.source_count} 个来源</small></button>`).join("")||
      '<p>找不到匹配的自有笔记本。请核对搜索词，或先在笔记本库同步清单。</p>';
  }
  async function launch(id, native=false){
    if(busy)return;
    const seq=++requestNo;
    focusNative=native;
    clearInterval(timer);
    data=null;others=[];recent=[];
    const selection = typeof notebookSelection!=="undefined" ? [...notebookSelection.values()] : [];
    if(!id && selection.length) {
      const seen=new Set();
      const selected=selection.filter(n=>!seen.has(n.remote_notebook_id) && seen.add(n.remote_notebook_id));
      id=selected[0].id;
      others=selected.slice(1);
    }
    if(!el.open) el.showModal();
    try{
      if(!id){
        el.innerHTML=title("选择笔记本")+`<div class="co-scroll"><input type="search" id="coSearch" placeholder="搜索自有笔记本或来源" aria-label="搜索自有笔记本">
          <div id="coBooks"></div><details><summary>全部协作记录</summary><div id="coAudit"></div>
          <button class="btn" data-co="export">导出审计</button></details></div>${status}`;
        one("#coSearch").focus();
        await Promise.all([chooseBook(),audit()]);
        return;
      }
      el.innerHTML=title("正在核对共享与来源")+`<div class="co-scroll">${status}<progress aria-label="读取中"></progress></div>`;
      const live=await call(path("collaboration",id)+"?actions=slide_deck");
      if(!el.open || requestNo!==seq)return;
      data=live;
      build();
      await audit();
      timer=setInterval(()=>{
        clock();
        if(!busy && pollCount>0){pollCount--;audit().catch(e=>say(e.message,true));}
      },5500);
    }catch(e){
      if(seq===requestNo){one("progress")?.remove();say(e.message,true);}
    }
  }
  function promptFor(id){
    return [one("#coPrompt").value.trim(),candidates().length>1 && id?
      one('input[data-angle="'+id+'"]').value.trim():""].filter(Boolean).join("\n");
  }
  async function submit(){
    const books=[data.notebook_id,...checked("coBook").map(Number)];
    const actions=checked("coType");
    const strategy=one("#coStrategy").value;
    const ids=strategy?[null]:candidates().map(a=>a.id);
    const n=books.length*ids.length*actions.length;
    const grant=one("#coGrant").checked;
    const who=strategy?policies[strategy]+"的副号":candidates().map(x=>x.alias).join("、");
    const detail=`向 ${who} 派发 ${n} 项任务，涉及 ${books.length} 本笔记本。${grant?"需要时将授予编辑权限。":""}不更改公开链接。`;
    if(!(await confirmAction("确认派发",detail)))return;
    const batchToken=crypto.randomUUID();
    const errors=[];
    recent=[];
    for(const book of books)for(const id of ids){
      const payload={actions,language:one("#coLanguage").value, executor_account_id:id,
        auto_pick_strategy:strategy||null, auto_grant_editor:grant, ensure_public:false,
        instructions:promptFor(id),source_ids:book===data.notebook_id?checked("coSource"):null,
        request_id:batchToken+"-"+book+"-"+(id||"auto")};
      say("正在核验权限并派发第 "+(recent.length+errors.length+1)+" 批…");
      try{
        const response=await call(path("borrow-generate",book),payload);
        recent.push(response.batch_id);
      }catch(e){
        errors.push(`笔记本 #${book} · ${id?"账号 #"+id:"自动选择"} · ${e.message}`);
      }
    }
    await audit();
    one("#coAudit").scrollIntoView({block:"nearest",behavior:"instant"});
    say([`已登记 ${recent.length} 批。`,...errors].join(" "),!!errors.length);
    if(recent.length){
      one("#coMatrix").querySelectorAll('input[type="checkbox"]').forEach(b=>b.checked=false);
      one("#coStrategy").value="";
      await reloadState();
    }
  }
  function confirmAction(label,message){
    const dialog=document.createElement("dialog");
    dialog.className="fleet-dialog co-confirm";
    dialog.innerHTML=`<form method="dialog"><h3>${h(label)}</h3><p>${h(message)}</p><div class="co-buttons"><button class="btn" value="cancel" autofocus>取消</button>
      <button class="btn primary" id="coConfirm" value="ok">${h(label)}</button></div></form>`;
    document.body.append(dialog);
    return new Promise(resolve=>{
      dialog.addEventListener("close",()=>{const result=dialog.returnValue==="ok";dialog.remove();resolve(result);},{once:true});
      dialog.showModal();
    });
  }
  async function reloadState(){
    const url=path("collaboration")+"?"+new URLSearchParams(checked("coType").map(k=>["actions",k]));
    const current=await call(url);
    const prompt=one("#coPrompt").value, lang=one("#coLanguage").value, strategy=one("#coStrategy").value;
    const saved=all("input").map(n=>[n.name,n.value,n.id,n.checked,n.dataset.angle]);
    const scroll=one(".co-scroll").scrollTop;
    const message=one("#coStatus").textContent, isError=one("#coStatus").classList.contains("is-error");
    data=current;
    build();
    one("#coPrompt").value=prompt;
    one("#coLanguage").value=lang;
    one("#coStrategy").value=strategy;
    for(const n of all("input")){
      const row=saved.find(([name,v,id,,angle])=>n.dataset.angle ? angle===n.dataset.angle : n.id ? n.id===id : name===n.name && v===n.value);
      if(n.dataset.angle && row)n.value=row[1];
      if(n.name==="coSource" && n.disabled) continue;
      if(n.type==="checkbox")n.checked=!!row?.[3];
    }
    update();await audit();
    one(".co-scroll").scrollTop=scroll;
    say(message,isError);
  }
  async function openNative(){
    const acct=candidates()[0];
    if(!acct)throw Error("请手动选择一个在线账号");
    if(!acct.is_editor && !acct.is_owner){
      if(!one("#coGrant").checked)throw Error("请先授予此账号编辑权限");
      if(!await confirmAction("授权并打开","为 "+acct.alias+" 赋予此笔记本编辑权限，不公开链接。"))return;
    }
    say("正在核对账号并启动工作区…");
    const opened=await call(path("open-studio-session"),{
      account_id:acct.id,mode:one("#coMode").value,auto_grant_editor:one("#coGrant").checked
    });
    if(!opened.opened)throw Error("工作区启动失败");
    say(opened.mode==="embedded_webview"?"已打开此账号的独立工作区。":"已请求在对应浏览器中打开。");
  }
  async function act(command){
    switch(command){
      case "submit": return submit();
      case "audit": return audit(true);
      case "export":{
        const result=await call("studio-audit/export",{});
        say("已导出 "+result.count+" 条记录至 "+result.path);break;
      }
      case "refresh": {
        say("正在更新各账号的实际用量…");
        const result=await call("accounts/poll-all",{});
        await reloadState();
        const failures=result.results.filter(x=>x.status==="error"||x.nlm_auth_status!=="ok").length;
        say(`已测 ${result.count} 个账号，${failures} 个尚未核实。`,failures>0);break;
      }
      case "grant":{
        const targets=candidates().filter(a=>!a.is_owner && !a.is_editor);
        if(!targets.length)throw Error("请勾选需要授权的账号");
        if(!await confirmAction("授予 Editor",`为 ${targets.map(a=>a.email).join("、")} 授予「${data.title}」的编辑权限，不发送通知。`))return;
        await call(path("share-grant"),{target_account_ids:targets.map(a=>a.id),notify:false});
        await reloadState();say("已完成授权核验。");break;
      }
      case "publish":
        if(!await confirmAction("开启公开链接",`任何持有链接的人都将可以查看「${data.title}」中的内容。确定要公开吗？`))return;
        await call(path("share-grant"),{set_public:true});
        await reloadState();say("已核对公开链接状态。");break;
      case "copylink":
        if(!data.share_url)throw Error("上游未返回可复制的公开链接，请刷新核对");
        await navigator.clipboard.writeText(data.share_url);say("公开链接已复制。");break;
      case "copy":
        await navigator.clipboard.writeText(promptFor(candidates()[0]?.id));say("提示词已复制。");break;
      case "open":return openNative();
    }
  }
  el.addEventListener("click",async e=>{
    const btn=e.target.closest("[data-co],[data-book]");
    if(!btn || busy)return;
    if(btn.dataset.book)return launch(+btn.dataset.book);
    if(btn.dataset.co==="close"){el.close();return;}
    busy=true;
    el.setAttribute("aria-busy","true");
    one(".co-scroll")?.setAttribute("inert","");
    say("");
    try{await act(btn.dataset.co);}
    catch(err){say(err.message,true);}
    finally{
      busy=false;el.removeAttribute("aria-busy");
      one(".co-scroll")?.removeAttribute("inert");
      update();
    }
  });
  el.addEventListener("change",e=>{
    const field=e.target;
    if(field.id==="coAll") all('input[name="coSource"]:not(:disabled)').forEach(x=>x.checked=field.checked);
    if(field.id==="coTemplate" && field.value){
      const key=field.value;
      const p=one("#coPrompt");
      p.value=[p.value.trim(),types[key][1]].filter(Boolean).join("\n");
      p.focus();field.value="";
      if(["long_comic","site"].includes(key))one("#coNative").open=true;
      else all('input[name="coType"]').forEach(x=>x.checked=x.value===key);
    }
    update();
  });
  let searchTimer;
  el.addEventListener("input",e=>{
    if(e.target.id==="coSearch"){
      clearTimeout(searchTimer);
      searchTimer=setTimeout(()=>chooseBook(e.target.value).catch(err=>say(err.message,true)),220);
    }else if(e.target.id==="coPrompt")update();
  });
  el.addEventListener("cancel",e=>{if(busy)e.preventDefault();});
  el.addEventListener("close",()=>{requestNo++;clearInterval(timer);clearTimeout(searchTimer);});
  window.openCollaboration=launch;
  window.studioControls=nb=>{
    const people=Array.isArray(nb.shared_emails)?nb.shared_emails:[];
    return `<div class="co-card-actions"><div class="co-avatars" title="${h(people.join("、"))}">
      ${people.slice(0,3).map(email=>`<i>${h(email[0]?.toUpperCase())}</i>`).join("")}
      <small>${nb.is_public?"已公开":nb.sharing_synced_at?(people.length?people.length+" 位编辑者":"私密"):"共享待核对"}</small></div>
      <button class="btn sm" onclick="openCollaboration(${nb.id})">借额度生成</button>
      <button class="btn sm" onclick="openCollaboration(${nb.id},true)">原生 Studio</button></div>`;
  };
})();
