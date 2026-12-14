/* Fleet Core · 桌面和独立网页使用同一个组件和同一份协议。 */
(() => {
  "use strict";
  const {esc:h,stamp,id,label,group,reason}=window.FleetModel;
  const paths={
    add:"M12 5v14M5 12h14", close:"m6 6 12 12M18 6 6 18",
    search:"M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0M15 15l6 6",
    book:"M5 20h15V4H6a3 3 0 0 0-3 3v11a3 3 0 0 0 3 3M3 18a3 3 0 0 1 3-3h14M8 4v11",
    file:"M14 2H5v20h14V7Zm0 0v5h5M8 12h8M8 16h6",
    tick:"M4 13l5 5L20 6", arrow:"M4 12h15M13 6l6 6-6 6", back:"M20 12H5m6 6-6-6 6-6",
    refresh:"M20 10a8 8 0 1 0-.7 6M20 4v6h-6", prompt:"M4 5h16v12H9l-5 4ZM8 9h8M8 13h5",
    history:"M4 5v6h6M4 10a8 8 0 1 1 1 7M12 7v6l3 2", dots:"M5 11h2v2H5zM11 11h2v2h-2zM17 11h2v2h-2z",
    tools:"M3 7h6M13 7h8M3 17h11M18 17h3M13 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0m5 10a2 2 0 1 1-4 0 2 2 0 1 1 4 0",
    library:"M4 3h4v17H4zm6 0h4v17h-4zM16 5l3-1 3 15-3 1z", link:"M9 15l6-6m-4-2 3-3a4 4 0 0 1 6 6l-3 3M7 11l-3 3a4 4 0 1 0 6 6l3-3",
    copy:"M9 9h11v12H9zM5 16H3V3h12v2", write:"M3 21l4-1L20 7l-4-4L3 16zm11-16 4 4M11 21h10",
    folder:"M2 5h7l3 3h10v12H2zM2 11h20", upload:"M12 16V3M7 8l5-5 5 5M4 15v6h16v-6"
  };
  const icon = name => `<svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.7" fill="none" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[name]||paths.file}"/></svg>`;
  const btn=(action,title,glyph="",cls="",data="")=>`<button type="button" data-do="${action}" class="${cls}" ${data}>${glyph?icon(glyph):""}${h(title)}</button>`;
  const mini=(action,title,glyph,data="")=>btn(action,"",glyph,"icon",`aria-label="${h(title)}" title="${h(title)}" ${data}`);
  const option=(value,name,selected=false)=>`<option value="${h(value)}" ${selected?"selected":""}>${h(name)}</option>`;
  const attr=(key,value)=>`data-${key}="${h(value)}"`;
  const target=row=>({entry:row.entry,source_ids:null});
  const chip=(state)=>`<span class="state ${h(state)}">${h(label(state))}</span>`;
  const tabs=[["work","研究","library"],["prompts","提示词","prompt"],["history","记录","history"],["capabilities","能力","tools"]];
  const uid=()=>id().slice(0,12);
  const loading = title=>`<div class="loading" role="status"><span></span>${h(title)}</div>`;
  const pct = x=>typeof x==="number"?x.toFixed(1)+"%":"未测";
  const summarize=(row,ids)=>row?.kind==="local"?"原文匹配":ids?`${ids.length} 份来源`:"全部来源";
  const byName=(p)=>`${p.name} · v${p.version}`;

  async function api(op,args={},timeout=45000) {
    const controller=new AbortController(), timer=setTimeout(()=>controller.abort(),timeout);
    try {
      const res=await fetch("/api/knowledge/v1/"+op,{method:"POST",headers:{"Content-Type":"application/json","X-Fleet-Workspace":"1"},
        signal:controller.signal,body:JSON.stringify(args),cache:"no-store",credentials:"same-origin",redirect:"error"});
      let obj;
      try{obj=await res.json();}catch{throw Error("服务返回了无法识别的内容，请核对版本");}
      if(!res.ok){
        const err=Error(typeof obj.detail==="string"?obj.detail:"请求未完成，请重新核对参数");
        err.status=res.status; err.code=obj.error;
        throw err;
      }
      return obj;
    }catch(e){
      if(e.name==="AbortError")throw Error("未及时收到结果。请先核对运行记录，不要重复提交。");
      if(e instanceof TypeError)throw Error("无法连接工作区，请确认本机服务仍在运行。");
      throw e;
    }finally{clearTimeout(timer);}
  }

  class FleetResearch extends HTMLElement {
    constructor(){
      super();
      this.root=this.attachShadow({mode:"open"});
      this.$=q=>this.root.querySelector(q);
      this.$$=q=>Array.from(this.root.querySelectorAll(q));
      this.selected=[];
      this.picks=new Map();
      this.limit=36;
      this.tab="work";
      this.version=0;
      this.locked=false;
      this.setRef=null;
    }
    connectedCallback(){
      if(this.mounted)return;
      this.mounted=true;
      this.root.innerHTML=`<link rel="stylesheet" href="/knowledge-ui/workspace.css">
        <div class="workspace">
          <div class="toolbar">
            <nav aria-label="知识工作台视图">${tabs.map(([k,t,g])=>btn("tab",t,g,"",attr("tab",k))).join("")}</nav>
            <div class="row right"><small id="sync" aria-live="polite"></small>${mini("refresh","刷新工作区","refresh")}</div>
          </div>
          <div class="notice" id="notice" role="status" hidden></div>
          <div id="waiting">${loading("正在连接知识工作区")}</div>
          <div id="work" hidden>
            <section class="library paper">
              <div class="row head">
                <h2>资料库</h2><small id="totals"></small>
                ${btn("add","导入","add","small right")}
              </div>
              <div class="tools">
                <label class="find">${icon("search")}<input name="filter" id="search" type="search" placeholder="搜索标题或账号" aria-label="搜索资料" autocomplete="off"></label>
                <select id="filter" aria-label="筛选资料"></select>
              </div>
              <div id="sets" class="sets"></div>
              <div id="list" role="region" aria-label="资料列表"></div>
              <div id="listNote" class="meta"></div>
            </section>
            <div class="desk">
              <section class="paper compose">
                <div class="row head">
                  <h2 id="selectionTitle">本次研究</h2><small id="chosen"></small>
                  <div class="row right" id="selectionActions"></div>
                </div>
                <div id="scope"></div>
                <div class="question">
                  <label for="question" id="qLabel">想从资料里找到什么？</label>
                  <textarea id="question" rows="4" maxlength="4096" placeholder="输入问题或关键词，按 Ctrl + Enter 预览" spellcheck="false"></textarea>
                  <div class="composeTools">
                    <label class="selector">${icon("prompt")}<select aria-label="提示词版本" id="template"></select></label>
                    ${mini("edit-prompt","查看与编辑所选模板","write")}
                    ${btn("plan","预览执行","arrow","primary right")}
                  </div>
                </div>
                <p class="meta" id="scopeNote"></p>
              </section>
              <div id="result" tabindex="-1"></div>
            </div>
          </div>
          <section id="alternate" hidden></section>
          <footer id="foot"></footer>
        </div>
        <dialog aria-labelledby="modalTitle"><div class="dialogInner"></div></dialog>`;
      this.dialog=this.$("dialog");
      this.root.addEventListener("click",event=>{
        const b=event.target.closest("button[data-do]");
        if(!b||b.disabled)return;
        this.handle(b.dataset.do,b).catch(e=>this.error(e));
      });
      this.root.addEventListener("input",e=>this.input(e));
      this.root.addEventListener("change",e=>this.change(e).catch(err=>this.error(err)));
      this.root.addEventListener("keydown",e=>{
        if(this.dialog.open) e.stopPropagation();
        if(e.isComposing)return;
        if((e.ctrlKey||e.metaKey)&&e.key==="Enter"&&e.target===this.$("#question")){
          e.preventDefault();this.$('[data-do="plan"]').click();
        }
      });
      this.dialog.addEventListener("close",()=>{if(!this.dialog.open)this.$(".dialogInner").replaceChildren();});
      this.root.addEventListener("dragover",e=>{if(e.dataTransfer?.types.includes("Files"))e.preventDefault();});
      this.root.addEventListener("drop",e=>{
        if(!e.dataTransfer?.files.length)return;
        e.preventDefault();
        if(!this.dialog.open&&this.state&&!this.locked)this.openImport();
        if(this.$("#docBody"))this.readFile(e.dataTransfer.files).catch(err=>this.error(err));
      });
      if(this.hasAttribute("standalone"))this.activate();
      this.timer=setInterval(()=>{
        if(this.state&&this.getClientRects().length&&!document.hidden&&!this.dialog.open&&!this.locked&&!this.loading){
          this.refresh(true).catch(err=>this.error(err));
        }
      },60000);
    }
    disconnectedCallback(){clearInterval(this.timer);clearTimeout(this.pollTimer);}
    activate(rowId){
      this.pendingRow=Number(rowId)||null;
      return this.refresh().catch(e=>this.error(e));
    }
    note(message,error=false){
      const banner=this.dialog.open?this.$("#modalNotice"):this.$("#notice");
      if(!banner)return;
      banner.textContent=message;
      banner.classList.toggle("bad",error);
      banner.hidden=!message;
    }
    error(e){
      this.note(e.message||"操作未完成，请重试",true);
      if(!this.state)this.$("#waiting").innerHTML=`<div class="paper pad"><h2>工作区未连接</h2><p>核对运行中的服务，恢复后即可重新读取。</p>${btn("refresh","重新连接","refresh")}</div>`;
    }
    async refresh(quiet=false){
      if(this.locked)return;
      if(this.loading)return this.loading;
      if(!quiet)this.$("#sync").textContent="读取中…";
      this.loading=(async()=>{
        try{
          const state=await api("workspace.state");
          this.state=state;
          this.entries=new Map(state.entries.map(x=>[x.entry,x]));
          const caps=state.capabilities;
          const primary=this.template;
          this.template=state.prompts.find(p=>primary&&p.name===primary.name&&p.version===primary.version)||
            state.prompts.find(p=>p.name==="直接提问"&&p.version===1)||state.prompts[0];
          if(this.pendingRow){
            const e=state.entries.find(x=>x.row_id===this.pendingRow);
            if(e){this.selected=[target(e)];this.tab="work";this.picks.set(e.book,e.entry);this.resetDraft();}
            else this.note("目录里已找不到此笔记本，请刷新台账。",true);
            this.pendingRow=null;
          }
          this.$("#waiting").hidden=true;
          this.$("#sync").textContent="已更新 "+new Date().toLocaleTimeString("zh-CN",{hour12:false});
          this.$("#foot").textContent=`Fleet Core ${caps.core_version}　·　${caps.desktop?"桌面台账与本地资料":"本机工作区 · 无需登录"}　·　协议 v${caps.protocol}`;
          const heading=document.querySelector("#scope");
          if(this.hasAttribute("standalone")&&heading)heading.textContent=caps.desktop?"桌面工作区":"本机工作区";
          if(!quiet||this.tab==="capabilities"){
            this.draw();
          }else if(this.tab==="work"&&!this.shadowRoot.activeElement?.closest("#list,#scope,#sets,.composeTools")){
            this.refreshList();
            this.drawSelection();
          }
          if(this.viewed&&!this.locked&&!this.dialog.open&&this.tab==="work")await this.showRun(this.viewed,false);
        }catch(e){
          this.$("#sync").textContent="刷新未完成";
          if(quiet){this.note("数据暂时无法更新，当前展示的是上次读取结果。",true);return;}
          throw e;
        }finally{this.loading=null;}
      })();
      return this.loading;
    }
    draw(){
      const work=this.tab==="work";
      this.$("#work").hidden=!work;
      this.$("#alternate").hidden=work;
      this.$$("nav [data-tab]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.tab===this.tab)));
      if(work){
        this.refreshList();this.drawSelection();
        this.$("#template").innerHTML=this.state.prompts.map((p,i)=>option(i,byName(p),p===this.template)).join("");
      }else this.drawAlternate();
    }
    refreshList(){
      const {summary:s,accounts,collections}=this.state;
      this.$("#totals").textContent=`${s.notebooks+s.documents} 项${s.accounts?" · "+s.accounts+" 个账号":""}`;
      const filter=this.$("#filter"),now=filter.value;
      filter.hidden=!accounts.length;
      filter.innerHTML=option("","全部资料")+option("local","本机文档")+option("ready","可发起核验")+
        accounts.map(a=>option(a.key,a.label)).join("");
      if([...filter.options].some(o=>o.value===now))filter.value=now;
      this.$("#sets").hidden=!collections.length;
      this.$("#sets").innerHTML=collections.length?icon("folder")+`<select id="setMenu" aria-label="载入已保存集合">${option("","载入集合")}
        ${collections.map((s,i)=>option(i,s.name+" · "+s.targets.length+" 本",this.setRef?.name===s.name)).join("")}</select>${mini("manage-sets","管理集合","dots")}`:"";
      this.drawBooks();
    }
    drawBooks(){
      const query=this.$("#search").value, filter=this.$("#filter").value;
      const groups=group(this.state.entries,query,filter);
      this.groups=groups;
      const chosen=new Set(this.selected.map(x=>x.entry));
      let html="";
      if(!groups.length){
        html=this.state.entries.length?`<div class="empty"><strong>没有匹配的资料</strong>${btn("clear-filter","清除筛选","","link")}</div>`:
          `<div class="empty drop">${icon("upload")}<h3>导入第一份原文</h3><p>拖入 TXT 或 Markdown 文件，<br>也可以直接粘贴文本。</p>${btn("add","添加本地资料","add","primary")}${this.state.capabilities.desktop?btn("accounts","前往账号与同步","","link"):""}</div>`;
      }
      for(const [i,g] of groups.slice(0,this.limit).entries()){
        const selected=g.rows.find(r=>chosen.has(r.entry));
        const row=selected||g.rows.find(r=>this.picks.get(g.book)===r.entry)||(g.rows.length===1?g.rows[0]:null);
        const entry=row?.entry||"";
        const msg=g.local?"本机原文":row?row.label+" · "+(row.blocked||"CH2 待复核"):g.rows.length+" 个共享入口";
        const key=attr("idx",i);
        html+=`<article class="book ${selected?"selected":""}" data-book="${h(g.book)}">
          <button type="button" class="pick" data-do="pick" ${key} aria-pressed="${!!selected}" aria-label="${selected?"移除":"选择"} ${h(g.title)}">
            <span class="mark">${icon(selected?"tick":g.local?"file":"book")}</span>
            <span class="caption"><strong title="${h(g.title)}">${h(g.title)}</strong>
              <small class="${row?.blocked?"warn":""}" title="${h(msg)}">${h(msg)}</small>
            </span>
          </button>
          ${g.local?mini("doc","查看原文","dots",attr("entry",entry)):row?.row_id?mini("detail","打开笔记本详情","arrow",attr("row",row.row_id)):""}
          ${g.rows.length>1?`<select class="access" aria-label="选择 ${h(g.title)} 的执行账号" ${key}>
            ${option("","选择执行账号")+g.rows.map(r=>option(r.entry,r.label+(r.blocked?" · 待登录":""),r.entry===entry)).join("")}
          </select>`:""}
        </article>`;
      }
      if(groups.length>this.limit)html+=btn("more","显示更多资料","","more");
      this.$("#list").innerHTML=html;
      this.$("#listNote").textContent=groups.length?`显示 ${Math.min(groups.length,this.limit)} / ${groups.length} 项${this.state.summary.accounts?" · 共享本按编号合并":""}`:"";
    }
    resetDraft(){
      this.plan=null; this.viewed=null; this.run=null; this.follow=null; this.studioDraft=null;
      this.$("#result").replaceChildren();
      this.version++;
    }
    editScope(items){
      if(this.locked)return;
      if(items.length>12)throw Error("每次最多可以选择 12 本资料");
      this.selected=items;
      this.resetDraft();this.drawSelection();this.drawBooks();
    }
    toggle(index){
      const g=this.groups[index];
      const old=this.selected.find(x=>this.entries.get(x.entry)?.book===g.book);
      if(old&&g.rows.some(r=>r.entry===old.entry)){
        this.editScope(this.selected.filter(r=>r!==old));return;
      }
      const next=g.rows.length===1?g.rows[0]:g.rows.find(e=>e.entry===this.picks.get(g.book));
      if(!next){
        this.$(`select.access[data-idx="${index}"]`)?.focus();
        this.note("共享笔记本有多个入口，请先指定执行账号。");return;
      }
      if(old){
        this.note("这本资料已通过其他账号选中。请先移除原选择，再切换账号。",true);return;
      }
      this.editScope([...this.selected,target(next)]);
    }
    drawSelection(){
      const n=this.selected.length;
      const info=this.selected.map(s=>({s,row:this.entries.get(s.entry)}));
      const hasCloud=info.some(r=>r.row?.kind==="notebook");
      this.$("#chosen").textContent=n?`已选 ${n} / 12`:"";
      this.$("#selectionTitle").textContent=this.follow?"继续原生对话":this.setRef?.name||"本次研究";
      this.$("#selectionActions").innerHTML=(this.follow?btn("end-follow","退出续聊","","small"):"")+
        (n?btn("save-set","保存集合","folder","small")+btn("clear","清空","","link"):"");
      this.$("#scope").innerHTML=n?info.map(({s,row},i)=>{
        const data=attr("ix",i), unresolved=!row;
        const account=this.state.accounts.find(a=>a.key===row?.account);
        const official=account?.enabled&&account.ch1==="ok";
        return `<div class="target">
          ${icon(row?.kind==="local"?"file":"book")}
          <div class="caption"><strong title="${h(row?.title)}">${h(row?.title||"资料已被移除或身份已变化")}</strong>
            <small class="${row?.blocked||unresolved?"warn":""}">${h(row?(row.label+" · "+(row.blocked||(this.follow?"沿用已核实来源":summarize(row,s.source_ids)))):"请移除此项并重新选择")}</small>
          </div>
          ${official?btn("ch1-sources","CH1 目录","","small",data):""}
          ${row?.kind==="notebook"&&!this.follow?(row.blocked?btn("accounts","核对授权","","small"):btn("sources","选来源","","small",data)):""}
          ${mini("remove","从本轮移除","close",data)}
        </div>`;
      }).join(""):`<div class="scope-empty">${icon("library")}<div><strong>先选择研究范围</strong><p>添加最多 12 本资料。每本分别核对，保留出处。</p></div></div>`;
      this.$("#scopeNote").textContent=hasCloud?
        "原生问答会沿用各本当前对话，可能消耗额度。提交前可核对每个账号。":
        "本机按问题中的关键词检索，返回原文和行号。模板只影响原生问答。";
      this.buttons();
    }
    buttons(){
      const why=reason(this.selected,this.state?.entries||[])||(!this.$("#question").value.trim()?"请先输入问题或关键词":"");
      const button=this.$('[data-do="plan"]');
      button.disabled=!!why||this.locked;
      button.title=why||"预览本次研究";
      this.$(".toolbar").toggleAttribute("inert",this.locked);
      this.$(".compose").toggleAttribute("inert",this.locked);
      this.$(".library").toggleAttribute("inert",this.locked);
    }
    goto(tab){
      this.tab=tab;
      this.note(""); this.draw();
    }
    drawAlternate(){
      const {prompts,collections,runs,capabilities:caps,accounts}=this.state;
      const box=this.$("#alternate");
      if(this.tab==="prompts"){
        box.innerHTML=`<div class="paper pad"><div class="row head"><h2>提示词版本</h2>${btn("new-prompt","新建模板","add","right primary")}</div>
          <p class="meta">使用一个 {{topic}} 变量插入问题。修改会创建新版本，已保存的版本和历史任务保持不变。</p>
          <div class="catalog">${prompts.map((p,i)=>`<article class="item">
            <div class="row"><h3>${h(p.name)} <small>v${p.version}</small></h3><small class="right">${stamp(p.created)}</small></div>
            <p class="plain">${h(p.template)}</p><div class="row">${btn("use-prompt","应用到本轮","tick","small",attr("ix",i))}
            ${btn("prompt-item","编辑与预览","write","small",attr("ix",i))}</div>
          </article>`).join("")}</div></div>`;
      }else if(this.tab==="history"){
        box.innerHTML=`<div class="paper pad"><div class="row head"><h2>运行记录</h2><small>最近 40 次</small>
          ${btn("lookup","按编号查询","search","right small")}</div>
          <p class="meta">未收到回执时先查询原任务。查看记录不会再次向云端提问。</p>
          ${runs.length?runs.map(r=>`<div class="history row">${chip(r.state)}<div class="caption"><strong title="${h(r.preview)}">${h(r.preview||"研究记录")}</strong><small>${stamp(r.created)} · ${h(r.id.slice(0,10))}</small></div>
            ${btn("run","查看","arrow","right small",attr("rid",r.id))}</div>`).join(""):`<div class="empty"><h3>还没有运行记录</h3>${btn("work","开始研究","arrow")}</div>`}</div>`;
      }else{
        const host=caps.host;
        box.innerHTML=`<div class="paper pad"><div class="row head"><h2>能力与来源</h2><small>Core ${h(caps.core_version)}</small></div>
          <div class="facts">
            <div><strong>本地原文</strong><p>中英文关键词检索，单份最多 200 万字符。汇编按资料分组，不自动推断结论。</p></div>
            <div><strong>Agent 工具</strong><p>本机标准输入输出连接。支持查找文档、预览模板和检索原文。不会自动授权或发送问答。</p></div>
            <div><strong>终端协议 v${h(caps.protocol)}</strong><p>预设 library.summary 仅返回四项计数。未连接硬件。</p>${caps.desktop?btn("key","验证软件按键","tick","small")+'<p id="keyResult" role="status"></p>':""}</div>
          </div>
          ${caps.desktop?`<div class="row head"><h2>账号通道</h2>${btn("accounts","账号与同步","arrow","right small")}</div>
          <p class="meta">CH1 为官方授权，CH2 为桌面会话。用量取自桌面最近快照，原服务历史读数请在额度雷达查看。</p>
          ${accounts.map(a=>`<div class="cap row"><div class="caption"><strong>${h(a.label)}</strong><small>${a.discovered?h(a.browser)+" 发现 · "+h(a.discovered):"未记录浏览器发现时间"}</small></div>
            <span>CH1 · ${a.ch1==="ok"?"已授权":"待核验"}</span><span class="${a.blocked?"warn":""}">CH2 · ${h(a.blocked||"已登记会话")}</span>
            <span class="right">5 小时 ${pct(a.quota.five)} · 本周 ${pct(a.quota.week)}<small>${h(a.quota.measured_at||"未取得桌面快照")}</small></span>
          </div>`).join("")||'<p class="meta">还没有账号，前往账号与同步完成独立授权。</p>'}
          <div class="row head section"><h2>Studio</h2><small>notebooklm-py ${h(host.studio.sdk)}</small></div>
          <p class="meta">每次刷新检查当前 SDK 和客户端的方法。实际生成还要核对账号等级、共享和额度。</p>
          <div class="gridTable"><table><thead><tr><th>类型</th><th>创建入口</th><th>回查</th><th>下载</th><th>说明</th></tr></thead>
          <tbody>${host.studio.items.map(item=>`<tr><th>${h(item.title)}</th><td>${{adapter:"适配器",native:"原生页面",unavailable:"不可新建"}[item.create]}</td><td>${item.read?"支持":"未接入"}</td><td>${item.download?"支持":"未接入"}</td><td>${h(item.reason)}</td></tr>`).join("")}</tbody>
          </table></div>`:`<h2>独立网页模式</h2><p class="meta">此实例只处理本地文本。要使用已授权的 Google 账号、原生问答和 Studio，请打开桌面客户端中的知识工作台。</p>`}
          <details><summary>已注册操作 · ${caps.operations.length}</summary><div class="methods">${caps.operations.map(n=>`<code>${h(n)}</code>`).join("")}</div></details>
        </div>`;
      }
    }
    open(title,body,actions=""){
      if(this.dialog.open)this.dialog.close();
      this.$(".dialogInner").innerHTML=`<div class="row head"><h2 id="modalTitle">${h(title)}</h2>${mini("close","关闭窗口","close",'data-end="1"')}</div>
        <div id="modalNotice" class="notice" role="status" hidden></div><div class="modalBody">${body}</div>
        ${actions?`<div class="row end">${actions}</div>`:""}`;
      this.dialog.showModal();
      this.$("[autofocus]")?.focus();
    }
    openImport(){
      this.rawDoc=null;
      this.open("导入本地资料",`<p>正文只保存在此工作区，支持 UTF-8 文本或 Markdown，单份最多 200 万字符。</p>
        <input type="file" accept=".txt,.md,.markdown,text/plain,text/markdown" id="docFile" aria-label="选择文本文件">
        <label>标题<input id="docTitle" placeholder="给资料起一个能搜到的名字" maxlength="180" autofocus></label>
        <label>原文<textarea id="docBody" rows="9" placeholder="粘贴或拖入一份文本文件"></textarea></label>`,
        btn("add-save","保存并选中","tick","primary"));
    }
    async readFile(files){
      if(files.length!==1)throw Error("请一次导入一份文档");
      const f=files[0], body=this.$("#docBody");
      if(f.size>8000000||!/\.(?:txt|md|markdown)$/i.test(f.name))throw Error("请使用小于 8 MB 的 TXT 或 Markdown 文件");
      let text;
      try{text=new TextDecoder("utf-8",{fatal:true}).decode(await f.arrayBuffer());}
      catch{throw Error("无法读取此文件，请先另存为 UTF-8 文本");}
      if(body!==this.$("#docBody"))return;
      if(!text.trim()||text.includes("\0")||Array.from(text).length>2000000)throw Error("原文为空、含二进制内容或超过 200 万字符");
      this.rawDoc=text;
      this.$("#docTitle").value=f.name.slice(0,180);
      body.value=text;
      this.note("已读取文件，保存前可以修改标题和内容。");
    }
    async saveDoc(){
      const doc=await api("document.add",{title:this.$("#docTitle").value,body:this.rawDoc??this.$("#docBody").value});
      this.dialog.close();this.rawDoc=null;
      this.tab="work";
      this.$("#search").value="";this.$("#filter").value="";
      await this.refresh();
      const add=!this.selected.some(s=>s.entry===doc.entry);
      if(add&&this.selected.length<12)this.editScope([...this.selected,target(doc)]);
      this.note((doc.reused?"已存在相同正文，沿用原文档":"已保存“"+doc.title+"”")+
        (this.selected.some(s=>s.entry===doc.entry)?"，已加入本次研究。":"。本轮已满，请先移除部分资料。"));
    }
    async viewDoc(entry,start,end){
      const doc=await api("document.get",{entry});
      const chars=Array.from(doc.body);
      const valid=Number.isInteger(start)&&Number.isInteger(end)&&start>=0&&end>start&&end<=chars.length;
      const body=valid?h(chars.slice(0,start).join(""))+"<mark>"+h(chars.slice(start,end).join(""))+"</mark>"+h(chars.slice(end).join("")):h(doc.body);
      this.open(doc.title,`<div class="plain original" tabindex="0">${body}</div><small>SHA-256</small><code>${h(doc.sha)}</code>`,
        btn("doc-remove","移除资料","","danger link",attr("entry",entry))+btn("close","关闭","","right"));
      if(valid)this.$("mark")?.scrollIntoView({block:"center"});
    }
    async removeDoc(entry){
      const impact=await api("document.impact",{entry});
      this.removeImpact={entry,fingerprint:impact.fingerprint};
      this.open("移除资料前请确认",`<p>将从此工作区删除“${h(this.entries.get(entry)?.title)}”。原始文件不受影响。</p>
        <p>有 ${impact.runs} 条包含该原文的研究记录将清除全部结果，包括同一轮其他资料的回答。保留任务编号。</p>
        ${impact.sets.length?`<p>以下集合会移除此项，移除后为空的集合也会删除。</p><ul>${impact.sets.map(s=>`<li>${h(s)}${impact.empty.includes(s)?"（将删除集合）":""}</li>`).join("")}</ul>`:""}`,
        btn("close","取消")+btn("confirm-doc-remove","确认从工作区移除","","danger"));
    }
    openPrompt(row){
      const current=row?this.state.prompts.find(p=>p.name===row.name):null;
      this.editing=row||null;
      this.open(row?byName(row):"新建提示词",`<label>模板名称<input id="pName" value="${h(row?.name)}" maxlength="80" autofocus></label>
        <label>模板正文<textarea id="pBody" rows="6" maxlength="4000">${h(row?.template||"{{topic}}")}</textarea></label>
        <small>保留一个 {{topic}}。${current?"同名保存为 v"+(current.version+1)+"，修改名称可另存。":"新模板从 v1 开始。"}</small>
        <label>试填问题<input id="pTopic" value="${h(this.$("#question").value)}" maxlength="4096" placeholder="输入内容检查替换结果"></label>
        <div id="promptPeek" class="plain inset" aria-live="polite"></div>`,
        btn("prompt-preview","预览文本")+btn("prompt-save","保存并应用","tick","primary"));
    }
    async savePrompt(){
      const name=this.$("#pName").value.trim();
      const base=name===this.editing?.name?this.state.prompts.find(p=>p.name===name)?.version||0:0;
      const result=await api("prompt.save",{name,template:this.$("#pBody").value,base});
      this.template=result;
      this.dialog.close();this.tab="work";this.invalidate();
      await this.refresh();this.note("已应用 "+byName(result));
    }
    openSources(index){
      const selection=this.selected[index];
      this.open("选择本轮来源",loading("正在从当前账号读取可用来源"));
      const modal=this.$(".modalBody");
      return api("source.list",{entry:selection.entry},100000).then(({sources})=>{
        if(!this.dialog.open||modal!==this.$(".modalBody"))return;
        if(!sources.length){modal.textContent="当前没有可用来源，请在原生页面核对处理状态。";return;}
        this.sourceDraft={selection,sources,index};
        this.open("选择本轮来源",`<div class="row">${btn("source-all","勾选全部","","small") + btn("source-none","取消全选","","small")}<small>共 ${sources.length} 份可用来源</small></div>
          <div class="sources">${sources.map((s,i)=>`<label><input name="source" type="checkbox" value="${i}" ${!selection.source_ids||selection.source_ids.includes(s.id)?"checked":""}>${h(s.title)}</label>`).join("")}</div>
          <small>应用勾选后仅使用这些标识。也可以明确恢复为执行时的全部来源。</small>`,
          btn("source-reset","恢复全部来源")+btn("source-save","应用勾选","tick","primary"));
      });
    }
    invalidate(){
      this.plan=null;this.version++;
      if(!this.viewed)this.$("#result").replaceChildren();
      this.buttons();
    }
    async preview(){
      if(this.locked)return;
      const msg=reason(this.selected,this.state.entries);
      if(msg)throw Error(msg);
      const args={targets:this.selected,topic:this.$("#question").value.trim(),name:this.template.name,
        version:this.template.version,follow:this.follow};
      if(!args.topic)throw Error("请先输入问题");
      const check=++this.version;
      this.viewed=null;
      const box=this.$("#result");
      box.innerHTML=loading("正在核对范围与版本");
      let plan;
      try{plan=await api("research.plan",args);}
      catch(e){if(check===this.version)box.replaceChildren();throw e;}
      if(check!==this.version)return;
      this.plan={args,approval:plan.approval,request_id:id()};
      const usable=plan.items.filter(i=>i.state==="queued").length;
      box.innerHTML=`<section class="paper pad">
          <div class="row head"><h2>执行预览</h2><small>尚未发送</small></div>
          ${plan.items.map(i=>`<div class="target">${icon(i.kind==="local"?"file":"book")}<div class="caption"><strong>${h(i.title)}</strong>
            <small class="${i.reason?"warn":""}">${h(i.label)} · ${h(i.reason||(i.locked_ids?"沿用 "+i.locked_ids.length+" 份来源":summarize(i,i.source_ids)))}</small></div>
            <span>${i.reason?"跳过":i.kind==="local"?"检索原文":plan.follow?"继续会话":"原生问答"}</span></div>`).join("")}
          ${plan.cloud_calls?`<p class="kicker">发送到各本的问题 · ${h(byName(plan.prompt))}</p>
            <div class="inset plain">${h(plan.prompt.text)}</div>
            <p class="warn">将向 ${plan.cloud_calls} 本笔记分别发送问题，沿用对应对话，可能消耗额度。不会把其他资料的答案一并发送。</p>`:""}
          ${plan.items.some(i=>i.kind==="local")?`<p>本机检索词</p><div class="inset plain">${h(plan.topic)}</div>`:""}
          <div class="row end">${btn("cancel-plan","取消") + (usable?btn("run-plan",plan.cloud_calls?"确认并提问":"开始检索","arrow","primary"):btn("accounts","核对授权","arrow","primary"))}</div>
        </section>`;
      box.focus({preventScroll:true});box.scrollIntoView({block:"nearest"});
    }
    async execute(){
      if(!this.plan||this.locked)return;
      const {args,approval,request_id}=this.plan;
      this.plan=null; this.locked=true; this.buttons();
      const box=this.$("#result");
      const active=++this.version;
      this.viewed=request_id;
      box.innerHTML=loading("正在逐本核对，已登记请求编号")+`<code>${request_id}</code>`;
      const poll=async()=>{
        if(active!==this.version||!this.locked)return;
        try{
          const r=await api("run.get",{request_id},15000);
          if(active===this.version&&this.locked)this.renderRun(r);
        }catch{/* 登记可能尚未完成，最终结果由原请求或任务编号核对。 */}
        if(active===this.version&&this.locked)this.pollTimer=setTimeout(poll,2500);
      };
      this.pollTimer=setTimeout(poll,1800);
      try{
        const row=await api("research.run",{...args,approval,request_id},1250000);
        this.renderRun(row);this.remember(row);
      }catch(e){
        if(e.status===409||e.status===400){
          this.viewed=null;box.replaceChildren();throw e;
        }
        try{await this.showRun(request_id,false);}
        catch{
          box.innerHTML=`<section class="paper pad"><h3>还没有收到回执</h3><code>${request_id}</code>
            <p>请先查询已有任务，避免重复提问。</p>${btn("run","查询原任务","refresh","",attr("rid",request_id))}</section>`;
        }
      }finally{
        clearTimeout(this.pollTimer);this.locked=false;this.buttons();
        box.focus({preventScroll:true});box.scrollIntoView({block:"nearest"});
      }
    }
    remember(r){
      const {id,state,created,updated}=r;
      this.state.runs=[{id,state,created,updated,preview:r.topic?.slice(0,96)},...this.state.runs.filter(i=>i.id!==id)].slice(0,40);
    }
    async showRun(key,focus=true){
      if(this.locked&&this.viewed!==key)return;
      const r=await api("run.get",{request_id:key});
      if(!focus&&this.viewed!==key)return;
      this.plan=null;this.viewed=r.id;
      if(focus)this.goto("work");
      this.renderRun(r);
      if(focus){this.$("#result").focus();this.$("#result").scrollIntoView({block:"start"});}
    }
    renderRun(r){
      this.run=r;
      const box=this.$("#result");
      const items=r.items||[];
      const valid=items.filter(i=>i.state==="done");
      const cloud=valid.filter(i=>i.kind==="notebook");
      const done=["done","partial"].includes(r.state);
      const multi=items.length>1;
      box.innerHTML=`<section class="paper pad result">
        <div class="row head"><h2>${multi?"逐本结果":"研究结果"}</h2>${chip(r.state)}<small class="right">${stamp(r.created)}</small></div>
        ${r.state==="removed"?"<p>关联资料已移除，仅保留任务编号。</p>":`<h3 class="topic">${h(r.topic)}</h3>
        <div class="meta">${h(byName(r.prompt))} · ${valid.length} / ${items.length} 本已完成</div>`}
        ${r.restricted?'<p class="warn">部分访问权限已变化，对应回答已隐藏。</p>':""}
        ${items.map((item,k)=>`<article class="answer">
          <div class="row"><h3>${k+1}. ${h(item.title)}</h3>${chip(item.state)}</div>
          <p class="meta">${h(item.label)}${item.kind==="local"?" · 原文匹配":item.turn?" · 原生对话第 "+h(item.turn)+" 轮":""}</p>
          ${item.state!=="done"?`<p class="warn">${h(item.reason||label(item.state))}</p>`:
            `${item.kind==="notebook"?`<p class="plain answerBody">${h(item.answer)}</p>`:""}
            ${item.references.length?`<div class="cites">${item.references.map((ref,j)=>`<div class="citation">
              <div class="row"><strong>[${k+1}.${h(ref.number)}]　${ref.line?"第 "+ref.line+" 行":h(ref.title||ref.source_id)}</strong>
              ${item.kind==="local"?btn("quote","查看原文","link","link right",attr("ix",k)+" "+attr("ref",j)):
                item.row_id?btn("detail","打开笔记本","arrow","link right",attr("row",item.row_id)):""}</div>
              <div class="plain">${h(ref.quote||"只返回了来源标识，没有原文片段。")}</div>
              ${ref.start!=null?`<small>位置 ${ref.start}–${ref.end} · ${ref.unit==="utf16"?"UTF-16":"字符"}</small>`:""}
            </div>`).join("")}</div>`:'<p class="warn">未收到可核验引用，请回到原始来源确认。</p>'}`}
        </article>`).join("")}
        <details><summary>运行编号与可追溯信息</summary><code>${h(r.id)}</code>
          ${r.prompt?`<p>模板 SHA-256</p><code>${h(r.prompt.template_hash)}</code><p>展开内容 SHA-256</p><code>${h(r.prompt.prompt_hash)}</code><p class="plain">${h(r.prompt.text)}</p>`:""}
        </details>
        <div class="row end">
          ${r.state==="running"||r.state==="uncertain"?btn("run","核对进度","refresh","",attr("rid",r.id)):""}
          ${done&&valid.length?btn("brief","证据汇编","file"):""}
          ${done&&cloud.length===1&&!multi&&cloud[0].conversation_id?btn("follow","继续提问","prompt"):""}
          ${done&&cloud.length&&!r.restricted&&this.state.capabilities.desktop?btn("studio","送入 Studio","arrow","primary"):""}
        </div>
      </section>`;
    }
    async showBrief(){
      const result=await api("run.brief",{request_id:this.viewed});
      this.open("证据汇编",`<p>内容按本保留，序号分别对应笔记本与引用。核对后可复制到自己的工作流程。</p>
        <textarea id="brief" readonly rows="14" aria-label="Markdown 汇编">${h(result.markdown)}</textarea>`,
        btn("copy-brief","复制 Markdown","copy","primary"));
    }
    async studio(){
      const result=await api("run.get",{request_id:this.viewed});
      if(result.restricted||!result.items)throw Error("当前研究有访问受限的资料，请重新核验。");
      const bookItems=result.items.filter(i=>i.kind==="notebook"&&i.state==="done");
      const allowed=this.state.capabilities.host.studio.items.filter(i=>i.create==="adapter");
      if(!allowed.length||!bookItems.length)throw Error("当前没有可提交的类型或笔记本。");
      const brief=await api("run.brief",{request_id:result.id});
      this.studioDraft=null;
      this.open("送入 Studio 前审核",`<p class="warn">汇编可能包含其他账号或本机资料的内容。只保留允许发送给目标账号的段落，审核后再提交。</p>
        <label>目标与执行账号<select id="studioEntry">${option("","请选择已有编辑权限的笔记本")+bookItems.map(i=>option(i.entry,i.title+" · "+i.label)).join("")}</select></label>
        <label>要生成的产物<select id="studioType">${allowed.map(a=>option(a.key,a.title,a.key==="slide_deck")).join("")}</select></label>
        <label>将发送的完整提示词<textarea id="studioText" rows="10">${h(brief.markdown)}</textarea></label>
        <small>最多 10,000 个字符。沿用该本回答引用的来源范围，不新增 Editor，不修改链接权限。</small>
        <div id="review"></div>`,btn("studio-preview","核对目标与正文","arrow","primary"));
    }
    async reviewStudio(){
      const args={run_id:this.viewed,entry:this.$("#studioEntry").value,action:this.$("#studioType").value,
        instructions:this.$("#studioText").value.trim()};
      if(!args.entry)throw Error("请先选择目标笔记本与执行账号。");
      if(!args.instructions||args.instructions.length>10000)throw Error("请将提示词控制在 1 至 10,000 个字符内。");
      const modal=this.$("#review"),nonce=uid();
      modal.dataset.nonce=nonce;
      const plan=await api("studio.plan",args);
      if(this.$("#review")!==modal||modal.dataset.nonce!==nonce)return;
      this.studioDraft={...args,approval:plan.approval,request_id:id()};
      modal.innerHTML=`<div class="inset">
        <strong>${h(plan.title)} · ${h(plan.executor)}</strong><p>${h(plan.artifact)} · ${plan.source_ids.length} 份来源 · 简体中文</p>
        <label class="check"><input type="checkbox" id="approveStudio">我有权向此账号发送以上内容，并确认使用该账号的真实额度</label>
        ${btn("studio-submit","确认加入生成队列","","primary")}</div>`;
      modal.scrollIntoView({block:"nearest"});
    }
    async sendStudio(){
      if(!this.studioDraft||!this.$("#approveStudio")?.checked)throw Error("确认发送范围和额度后才能提交。");
      const draft=this.studioDraft;
      this.studioDraft=null;
      this.open("正在核对提交",`<p>提交编号</p><code>${draft.request_id}</code>${loading("已发出请求，等待队列回执")}`);
      try{
        await api("studio.submit",{...draft,confirmed:true},125000);
        await this.studioStatus(draft.request_id);
      }catch(e){
        this.open("尚未确认提交",`<p>${h(e.message)}</p><code>${draft.request_id}</code><p>请先核对队列记录，避免重复扣额。</p>`,
          btn("studio-status","查询原编号","refresh","primary",attr("rid",draft.request_id)));
      }
    }
    async studioStatus(request_id){
      const result=await api("studio.status",{request_id});
      this.open("Studio 队列回执",`<p>批次</p><code>${h(result.batch_id)}</code>
        ${result.tasks.map(t=>`<div class="cap row"><strong>任务 #${t.id}</strong>${chip(t.status)}<span class="right">预估 ${pct(t.est_cost_pct)} · 实测 ${pct(t.actual_delta_5h_pct)}</span></div>`).join("")}
        <p>回执来自本机任务台账。可在队列与审计里查看后续进度。</p>`,
        btn("studio-status","刷新进度","refresh","",attr("rid",request_id))+btn("queue","查看队列","arrow","primary"));
    }
    input(e){
      const el=e.target;
      if(el.id==="search"){this.limit=36;this.drawBooks();this.$("#list").scrollTop=0;}
      if(el.id==="question"){this.invalidate();this.note("");}
      if(el.id==="docBody")this.rawDoc=null;
      if(["studioEntry","studioType","studioText"].includes(el.id)){
        this.studioDraft=null;this.$("#review").dataset.nonce=uid();this.$("#review").replaceChildren();
      }
      if(["pName","pBody","pTopic"].includes(el.id))this.$("#promptPeek").replaceChildren();
    }
    async change(e){
      const el=e.target;
      if(el.id==="docFile"&&el.files.length)await this.readFile(el.files);
      if(el.id==="template"){this.template=this.state.prompts[+el.value];this.invalidate();}
      if(el.id==="filter"){this.limit=36;this.drawBooks();this.$("#list").scrollTop=0;}
      if(el.id==="setMenu"){
        if(el.value===""){this.setRef=null;this.editScope([]);return;}
        this.loadSet(this.state.collections[+el.value]);
      }
      if(el.classList.contains("access")){
        const g=this.groups[+el.dataset.idx];
        const other=this.selected.filter(t=>this.entries.get(t.entry)?.book!==g.book);
        if(el.value){
          if(other.length===this.selected.length&&this.selected.length===12){el.value="";throw Error("每次最多选择 12 本资料");}
          this.picks.set(g.book,el.value);
          this.editScope([...other,target(this.entries.get(el.value))]);
        }else{
          this.picks.delete(g.book);this.editScope(other);
        }
      }
    }
    loadSet(s){
      this.setRef={name:s.name,revision:s.revision};
      this.editScope(s.targets.map(t=>({...t})));
      const why=reason(this.selected,this.state.entries);
      this.note(why||"已载入集合，可调整本轮范围。",!!why);
    }
    move(tab){
      this.dialog.close();
      if(this.hasAttribute("standalone"))location.assign("/?tab="+tab);
      else this.dispatchEvent(new CustomEvent("fleet-navigate",{bubbles:true,detail:{tab}}));
    }
    async handle(action,b){
      if(!this.state&&!["refresh","close"].includes(action))return;
      const d=b.dataset, ix=Number(d.ix);
      if(this.locked&& !["run","close"].includes(action)){this.note("本轮尚在运行，请等回执返回。");return;}
      if(action!=="close"&&action!=="refresh")this.note("");
      if(b.dataset.sending)return;
      b.dataset.sending="1";
      try{
        switch(action){
          case "close":this.dialog.close();return;
          case "tab":
            this.goto(d.tab);
            if(d.tab!=="work")await this.refresh();
            break;
          case "refresh":this.note("");await this.refresh();break;
          case "add":this.rawDoc=null;this.openImport();break;
          case "add-save":await this.saveDoc();break;
          case "clear-filter":this.$("#filter").value="";this.$("#search").value="";this.drawBooks();break;
          case "pick":this.toggle(+d.idx);break;
          case "detail":{
            const n=Number(d.row);
            if(Number.isSafeInteger(n)&&n>0)location.assign("/notebooks/"+n);
            break;
          }
          case "doc":await this.viewDoc(d.entry);break;
          case "doc-remove":await this.removeDoc(d.entry);break;
          case "confirm-doc-remove":{
            const {removed}=await api("document.remove",this.removeImpact);
            this.dialog.close();this.setRef=null;
            this.editScope(this.selected.filter(x=>x.entry!==removed));
            await this.refresh();this.note("已移除本机副本并更新关联集合。");break;
          }
          case "more":this.limit+=50;this.drawBooks();break;
          case "remove":this.editScope(this.selected.filter((_,i)=>i!==ix));break;
          case "clear":this.setRef=null;this.editScope([]);this.refreshList();break;
          case "save-set":{
            const why=reason(this.selected,this.state.entries);
            if(why)throw Error(why);
            this.open("保存知识集合",`<p>保留这 ${this.selected.length} 本资料的执行账号和来源选择。不会复制原文或修改分享。</p>
              <label>集合名称<input id="setName" value="${h(this.setRef?.name)}" maxlength="80" autofocus></label>
              <small>输入新名称可另存为独立集合。</small>`,btn("set-save","保存集合","tick","primary"));break;
          }
          case "set-save":{
            const name=this.$("#setName").value.trim();
            const base=this.setRef?.name===name?this.setRef.revision:0;
            this.setRef=await api("collection.save",{name,base,targets:this.selected});
            this.dialog.close();await this.refresh();this.note("已保存集合“"+name+"”。");break;
          }
          case "manage-sets":
            this.open("知识集合",this.state.collections.map((s,i)=>`<div class="history row">
              <div class="caption"><strong>${h(s.name)}</strong><small>${s.targets.length} 本 · 修订 ${s.revision}</small></div>
              ${btn("set-open","载入","","small right",attr("ix",i))+btn("set-delete","删除","","link danger",attr("ix",i))}</div>`).join(""));break;
          case "set-open":this.dialog.close();this.loadSet(this.state.collections[ix]);this.refreshList();break;
          case "set-delete":{
            const s=this.state.collections[ix];this.deleteSet={name:s.name,base:s.revision};
            this.open("删除集合",`<p>确定删除“${h(s.name)}”？资料原文与已有研究结果保持不变。</p>`,btn("close","取消")+btn("set-confirm","删除集合","","danger"));break;
          }
          case "set-confirm":
            await api("collection.remove",this.deleteSet);
            this.dialog.close();if(this.setRef?.name===this.deleteSet.name)this.setRef=null;
            await this.refresh();this.note("集合已删除。");break;
          case "ch1-sources":{
            const item=this.selected[ix];
            const book=this.entries.get(item.entry);
            this.open("CH1 · 官方来源目录",loading("正在分批读取来源目录"));
            const modal=this.$(".modalBody");
            const result=await api("catalog.sources",{entry:item.entry},97000);
            if(!this.dialog.open||modal!==this.$(".modalBody"))break;
            modal.innerHTML=`<h3>${h(book.title)}</h3><p>${h(book.label)} · 共 ${result.sources.length} 份来源</p>
              <p>这里显示官方接口返回的目录。原生问答和来源勾选需要 CH2 会话。</p>
              <div class="sources">${result.sources.map((s,n)=>`<div class="cap"><strong>${n+1}. ${h(s.title)}</strong><small>${h([s.kind,s.state].filter(Boolean).join(" · "))}</small></div>`).join("")||"<p>未返回来源。</p>"}</div>`;
            break;
          }
          case "sources":await this.openSources(ix);break;
          case "source-all":
          case "source-none":this.$$('input[name="source"]').forEach(x=>x.checked=action==="source-all");break;
          case "source-save":
          case "source-reset":{
            const {index,selection,sources}=this.sourceDraft;
            const ids=action==="source-reset"?null:this.$$('input[name="source"]:checked').map(c=>sources[+c.value].id);
            if(ids&&!ids.length)throw Error("至少选择一份来源，空选不会自动改为全部。");
            const updated=this.selected.map((s,i)=>i===index?{entry:selection.entry,source_ids:ids}:s);
            this.dialog.close();this.editScope(updated);break;
          }
          case "key":{
            const event={v:1,event_id:id(),preset:"library.summary"};
            const first=await api("terminal.event",event);
            const second=await api("terminal.event",event);
            if(first.status!=="done"||!second.replayed||JSON.stringify(first.result)!==JSON.stringify(second.result))
              throw Error("未核实按键回执，请稍后再试");
            const x=first.result;
            if(this.$("#keyResult"))this.$("#keyResult").textContent=`重放校验通过 · ${x.accounts} 个账号，${x.notebooks} 本笔记，${x.documents} 份原文，${x.collections} 个集合`;
            break;
          }
          case "accounts":this.move("panelLedger");break;
          case "queue":this.move("panelTasks");break;
          case "work":this.goto("work");break;
          case "edit-prompt":this.openPrompt(this.template);break;
          case "new-prompt":this.openPrompt(null);break;
          case "prompt-item":this.openPrompt(this.state.prompts[ix]);break;
          case "prompt-save":await this.savePrompt();break;
          case "prompt-preview":{
            const view=await api("prompt.draft",{template:this.$("#pBody").value,topic:this.$("#pTopic").value});
            if(this.$("#promptPeek"))this.$("#promptPeek").textContent=view.text;
            break;
          }
          case "use-prompt":
            this.template=this.state.prompts[ix];this.invalidate();this.goto("work");this.$("#question").focus();break;
          case "plan":await this.preview();break;
          case "cancel-plan":this.resetDraft();this.drawSelection();break;
          case "run-plan":await this.execute();break;
          case "quote":{
            const item=this.run.items[ix],ref=item.references[Number(d.ref)];
            await this.viewDoc(item.entry,ref.start,ref.end);break;
          }
          case "lookup":
            this.open("按编号核对",`<label>32 位运行编号<input id="lookupId" maxlength="32" autofocus></label>`,
              btn("find-run","查询研究记录","search","primary")+(this.state.capabilities.desktop?btn("find-studio","查询生成队列","history"):""));break;
          case "find-run":{
            const key=this.$("#lookupId").value.trim();
            await this.showRun(key);this.dialog.close();break;
          }
          case "find-studio":await this.studioStatus(this.$("#lookupId").value.trim());break;
          case "run":await this.showRun(d.rid);break;
          case "brief":await this.showBrief();break;
          case "copy-brief":{
            const input=this.$("#brief");input.focus();input.select();
            try{await navigator.clipboard.writeText(input.value);this.note("已复制完整汇编。");}
            catch{this.note("已选中汇编，请按 Ctrl+C 复制。");}
            break;
          }
          case "follow":{
            const r=this.run,item=r.items[0];
            this.setRef=null;
            this.editScope([{entry:item.entry,source_ids:item.source_ids}]);
            this.follow=r.id;
            this.template=this.state.prompts.find(p=>p.name===r.prompt.name&&p.version===r.prompt.version)||this.template;
            this.$("#question").value="";this.draw();
            this.$("#question").focus();this.note("续聊会核对原会话，并锁定上一轮实际使用的来源。");break;
          }
          case "end-follow":this.resetDraft();this.drawSelection();break;
          case "studio":await this.studio();break;
          case "studio-preview":await this.reviewStudio();break;
          case "studio-submit":await this.sendStudio();break;
          case "studio-status":await this.studioStatus(d.rid);break;
          default:throw Error("操作未注册，请刷新工作区");
        }
      }finally{delete b.dataset.sending;}
    }
  }
  const toggle=document.querySelector("#appearance");
  if(toggle){
    let theme=matchMedia("(prefers-color-scheme:dark)").matches?"obsidian":"atelier";
    try{theme=localStorage.getItem("fleet_theme")||theme;}catch{}
    const apply=()=>{
      document.documentElement.dataset.theme=theme;
      toggle.textContent=theme==="obsidian"?"浅色外观":"深色外观";
    };
    apply();
    toggle.addEventListener("click",()=>{
      theme=theme==="obsidian"?"atelier":"obsidian";
      try{localStorage.setItem("fleet_theme",theme);}catch{}
      apply();
    });
  }
  customElements.define("fleet-research",FleetResearch);
})();
