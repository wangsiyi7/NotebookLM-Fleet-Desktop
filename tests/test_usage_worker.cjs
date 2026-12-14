const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const code = fs.readFileSync(path.join(__dirname,"../browser_extension/usage-worker.js"),"utf8");

const sample = {ok:true,five_used:0,weekly_used:43,five_reset:"Resets at 0:39",weekly_reset:"Resets 12月15日 at 14:39"};
const row = {email:"worker@example.org",authuser:2,ok:true};
const control = {port:8766,base:"http://127.0.0.1:8766",usage_enabled:true,desktop_mode:true,
  token:"test-only-in-memory",usage_request:"request-1",interval_minutes:15};
const batch = {base:control.base, desktop_mode:true, results:[row]};
const home = "https://notebook.google.com/?authuser=2&hl=en";

// No browser, network or clock delays. Drain promise callbacks (including
// callbacks from the VM realm) before each deterministic jump in virtual time.
function harness(overrides={}) {
  const start=1800000000000;
  let now=start, timerId=0, nextTab=70;
  const timers=new Map();
  const schedule=(fn,ms)=>{const id=++timerId;timers.set(id,{fn,at:now+ms});return id;};
  async function run(work) {
    let settled=false, output, error;
    Promise.resolve(work).then(x=>{settled=true;output=x;},e=>{settled=true;error=e;});
    for(let i=0;i<300;i++) {
      await new Promise(resolve=>setImmediate(resolve));
      if(settled){if(error)throw error;return output;}
      assert(timers.size,"采样未结束且丢失定时器");
      const [id,next]=[...timers].sort((a,b)=>a[1].at-b[1].at || a[0]-b[0])[0];
      timers.delete(id);
      now=next.at;next.fn();
    }
    assert.fail("超出虚拟时钟推进上限");
  }
  const state={instanceId:"profile-1",enabled:true,port:8766,...overrides.local};
  const session={...overrides.session};
  const events={created:[],removed:[],gets:[],messages:[],posts:[],progress:[],config:[],scans:0};
  const foreign={id:51,url:"https://notebook.google.com/notebook/untouched",active:false,status:"complete"};
  const tabs=new Map([[foreign.id,foreign]]);
  const listeners=new Set();
  const ctx={tabs,events,session,state,run,now:()=>now-start,schedule,
    select:id=>listeners.forEach(fn=>fn({tabId:id})),
    cleanup(){
      assert.equal(listeners.size,0);
      assert.deepEqual(tabs.get(foreign.id),foreign);
      assert(!events.removed.includes(foreign.id));
      assert(events.removed.every(id=>events.created.some(item=>item.id===id)));
      assert.equal(new Set(events.removed).size,events.removed.length);
    }};
  const storage = source => ({
    async get(keys){
      return Object.fromEntries((Array.isArray(keys)?keys:[keys]).map(k=>[k,source[k]]));
    },
    async set(changes){
      if(overrides.set)await overrides.set(changes,ctx);
      Object.assign(source,structuredClone(changes));
      if(changes.usageProgress)events.progress.push(structuredClone(changes.usageProgress));
    }
  });
  const chrome={
    tabs:{
      onActivated:{addListener:fn=>listeners.add(fn),removeListener:fn=>listeners.delete(fn)},
      async create(args){
        if(overrides.createError)throw Error("create failed");
        const id=++nextTab;
        const tab={...args,id,status:"complete"};
        events.created.push(structuredClone(tab));
        tabs.set(id,tab);
        return {...tab};
      },
      async get(id){
        events.gets.push(id);
        if(!tabs.has(id))throw Error("already closed");
        const tab={...tabs.get(id)};
        return overrides.get?overrides.get(tab,ctx):tab;
      },
      async sendMessage(id,msg,options){
        events.messages.push({id,msg:structuredClone(msg),options:structuredClone(options)});
        return overrides.message?overrides.message(id,ctx):{...sample};
      },
      async remove(id){
        events.removed.push(id);
        tabs.delete(id);
      }
    },
    storage:{local:storage(state),session:storage(session)}
  };
  const FleetDiscovery={
    async candidateConfig(port){
      events.config.push(port);
      return overrides.config?overrides.config(ctx):{...control};
    },
    async connect(){
      if(overrides.offline)throw Error("offline");
      return {...control};
    },
    identifyBrowser:()=>"edge",
    async sync(){return structuredClone(batch);},
    async scan(){events.scans++;return {accounts:[{...row}]};}
  };
  const fetch=async(url,opts)=>{
    events.posts.push({url,opts:structuredClone(opts)});
    if(overrides.sendError)throw Error("private details");
    return {ok:!overrides.http,status:overrides.http||200};
  };
  const env={chrome,FleetDiscovery,fetch,URL,navigator:{locks:overrides.locks},Date:{now:()=>now},setTimeout:schedule,
    clearTimeout:id=>timers.delete(id),AbortSignal:{timeout:ms=>({ms})}};
  ctx.api=vm.runInNewContext(code+"\nFleetUsage",env);
  return ctx;
}

test("只允许 HTTPS Notebook 首页以及一致的路径和查询槽位",()=>{
  const {matchesHome}=harness().api;
  for(const url of [home,"https://notebooklm.google.com/","https://notebook.google.com/u/2",
                    "https://notebooklm.google.com/u/2/?authuser=2"]){
    assert.equal(matchesHome(url,2),true,url);
  }
  for(const url of ["not a URL","http://notebook.google.com/","https://notebook.google.com.evil.example/",
                    "https://notebook.google.com:444/","https://name@notebook.google.com/",
                    "https://notebook.google.com/notebook/abc","https://accounts.google.com/",
                    "https://notebook.google.com/u/1/?authuser=2","https://notebook.google.com/u/2/?authuser=3",
                    "https://notebook.google.com/?authuser=20"]){
    assert.equal(matchesHome(url,2),false,url);
  }
});

test("只保留明确的两组百分比和时间，错误信息限定为公开状态码",()=>{
  const {safeValue}=harness().api;
  assert.deepEqual({...safeValue({...sample,body:"private",email:"private@example.org",url:"private"})},sample);
  assert.deepEqual({...safeValue({ok:true,five_used:100,weekly_used:0})},
    {ok:true,five_used:100,weekly_used:0,five_reset:"",weekly_reset:""});
  for(const change of [{weekly_used:NaN},{five_used:Infinity},{weekly_used:"20"},{five_used:101},{weekly_used:-1},
                       {five_used:null},{weekly_used:undefined},{five_reset:42},{five_reset:"<div>"},
                       {weekly_reset:"x".repeat(65)},{weekly_reset:"bad@example.org"},{weekly_reset:"one\ntwo"}]){
    assert.deepEqual({...safeValue({...sample,...change})},{ok:false,reason:"unsupported"});
  }
  for(const bad of [undefined,null,{ok:false,reason:"unknown",body:"private"}]){
    assert.deepEqual({...safeValue(bad)},{ok:false,reason:"scan_failed"});
  }
  assert.deepEqual({...safeValue({ok:false,reason:"identity_mismatch",email:row.email})},
    {ok:false,reason:"identity_mismatch"});
});

test("页面延迟加载且内容脚本首次未就绪时重试，仅向新标签的顶层文档发消息",async()=>{
  const h=harness({
    get:(tab,c)=>c.now()<1300?{...tab,status:"loading",url:"about:blank"}:tab,
    message:(id,c)=>{if(c.events.messages.length===1)throw Error("not ready");return sample;}
  });
  const actual=await h.run(h.api.checkPage(row));
  assert.deepEqual({...actual},sample);
  assert.equal(h.events.created.length,1);
  const [tab]=h.events.created;
  assert.equal(tab.url,home);
  assert.equal(tab.active,false);
  assert.equal(h.events.messages.length,2);
  for(const event of h.events.messages){
    assert.deepEqual(event,{id:tab.id,msg:{type:"fleet.usage.read",email:row.email,slot:2},options:{frameId:0}});
  }
  assert(h.now()>=1300 && h.now()<55000);
  assert.deepEqual(h.events.removed,[tab.id]);
  h.cleanup();
});

test("用户切换至临时标签时，即使已收到有效读数也不再关闭标签",async()=>{
  for(const mode of ["before","during","switchedAway"]){
    const h=harness({
      get:(tab)=>mode==="before"?{...tab,active:true}:tab,
      message:(id,c)=>new Promise(resolve=>c.schedule(()=>{
        c.select(id);
        if(mode==="switchedAway")c.select(51);
        resolve(sample);
      },1200))
    });
    assert.deepEqual({...await h.run(h.api.checkPage(row))},{ok:false,reason:"browser_closed"});
    assert.equal(h.events.removed.length,0);
    assert(h.tabs.has(h.events.created[0].id));
    h.cleanup();
  }
});

test("重定向到登录页时报告待登录，打开用户笔记本或其他页面时不读取也不关闭",async()=>{
  for(const [url,reason,close] of [
    ["https://accounts.google.com/ServiceLogin","signed_out",true],
    ["https://notebook.google.com/notebook/private","wrong_page",false],
    ["https://notebook.google.com/?authuser=3","wrong_page",false],
    ["https://example.org/","wrong_page",false]
  ]){
    const h=harness({get:tab=>({...tab,url})});
    assert.deepEqual({...await h.run(h.api.checkPage(row))},{ok:false,reason});
    assert.equal(h.events.messages.length,0);
    assert.deepEqual(h.events.removed,close?[h.events.created[0].id]:[]);
    h.cleanup();
  }
});

test("创建失败、外部关闭及页面加载超时均能释放监听器",async()=>{
  for(const mode of ["create","gone","loading","noResponse"]){
    const h=harness({
      createError:mode==="create",
      get:(tab,c)=>{
        if(mode==="gone"){c.tabs.delete(tab.id);throw Error("closed");}
        return mode==="loading"?{...tab,status:"loading"}:tab;
      },
      message:()=>new Promise(()=>{})
    });
    const failed=mode==="create"||mode==="gone";
    const value=await h.run(h.api.checkPage(row));
    assert.deepEqual({...value},{ok:false,reason:failed?"browser_closed":"timeout"},mode);
    if(mode==="loading")assert(h.now()>=55000&&h.now()<56000);
    if(mode==="noResponse")assert(h.now()>=18000&&h.now()<=55000);
    assert.equal(h.events.removed.length,failed?0:1);
    h.cleanup();
  }
});

test("上报请求仅携带白名单字段，未匹配槽位、页面内容和凭据不进入上报体或进度",async()=>{
  const h=harness({message:()=>({...sample,body:"private-content",url:"https://example.org",secret:"do-not-send"})});
  const extra=[{...row,ok:false},{...row,authuser:16},{...row,authuser:-1},{...row,authuser:"2"}];
  await h.run(h.api.maybe({...batch,results:[{...row,privateField:"private-content"},...extra]}));
  assert.equal(h.events.created.length,1);
  assert.equal(h.events.posts.length,1);
  const [{url,opts}]=h.events.posts;
  assert.equal(url,control.base+"/api/accounts/browser-usage");
  assert.equal(opts.method,"POST");
  assert.equal(opts.credentials,"omit");
  assert.equal(opts.redirect,"error");
  assert.equal(opts.cache,"no-store");
  assert.deepEqual(opts.headers,{"Content-Type":"application/json","X-Fleet-Heartbeat-Token":control.token});
  assert.deepEqual(JSON.parse(opts.body),{
    browser_kind:"edge",instance_id:h.state.instanceId,email:row.email,authuser:2,...sample
  });
  const progress=JSON.stringify(h.events.progress);
  for(const forbidden of [row.email,control.token,"private-content","do-not-send","https://example.org"]){
    assert(!progress.includes(forbidden));
  }
  assert.equal(h.session.usageProgress.running,false);
  assert.equal(h.session.usageProgress.ok,1);
  assert.equal(h.session.usageProgress.sent,1);
  assert.equal(h.session.usageHandled,control.usage_request);
  h.cleanup();
});

test("桌面服务中途切换或关闭采样时不把读数发送给另一份台账",async()=>{
  for(const replacement of [null,{...control,token:"different"},{...control,base:"http://127.0.0.1:8765"},
                            {...control,usage_enabled:false},{...control,desktop_mode:false}]){
    const h=harness({config:c=>c.events.config.length===1?{...control}:replacement});
    await h.run(h.api.maybe(batch));
    assert.equal(h.events.posts.length,0);
    assert.equal(h.session.usageProgress.reason,"disconnected");
    assert.equal(h.session.usageProgress.running,false);
    h.cleanup();
  }
});

test("停止、离线预览与请求失败时不虚报成功且不记录上游错误文本",async()=>{
  const off=harness({offline:true});
  await off.run(off.api.manual());
  assert.equal(off.events.scans,1);
  assert.equal(off.events.posts.length,0);
  assert.equal(off.session.usageProgress.preview,true);
  assert.equal(off.session.usageProgress.sent,0);
  off.cleanup();
  const paused=harness({local:{enabled:false}});
  await paused.run(paused.api.maybe(batch));
  assert.equal(paused.events.created.length,0);
  assert.equal(paused.events.posts.length,0);
  paused.cleanup();
  for(const mode of [{http:503},{sendError:true}]){
    const h=harness(mode);
    await h.run(h.api.maybe(batch));
    assert.equal(h.session.usageProgress.running,false);
    assert.equal(h.session.usageProgress.sent,0);
    assert.equal(h.session.usageProgress.reason,mode.http?"HTTP 503":"send_failed");
    assert(!JSON.stringify(h.events.progress).includes("private details"));
    assert.equal(h.session.usageLastRun,undefined);
    h.cleanup();
  }
});

test("同一采样尚未结束时不会并发创建第二个临时标签，已完成的手动请求不重放",async()=>{
  const h=harness({message:(id,c)=>new Promise(resolve=>c.schedule(()=>resolve(sample),1300))});
  const first=h.api.maybe(batch);
  await new Promise(resolve=>setImmediate(resolve));
  await h.api.maybe(batch);
  await h.api.manual();
  assert.equal(h.events.created.length,1);
  await h.run(first);
  await h.run(h.api.pulse());
  assert.equal(h.events.created.length,1);
  assert.equal(h.events.posts.length,1);
  h.cleanup();
});

test("未获取浏览器互斥锁时不能打开标签或发送读数",async()=>{
  const lockNames=[];
  const h=harness({locks:{async request(name,opts,fn){
    lockNames.push([name,opts.ifAvailable]);
    return fn(null);
  }}});
  await h.run(h.api.maybe(batch));
  assert.deepEqual(lockNames,[["fleet-usage-read",true]]);
  assert.equal(h.events.created.length,0);
  assert.equal(h.events.posts.length,0);
  h.cleanup();
});

test("八个账号中单个账号失效，其他账号仍独立采样，失败行不携带额度",async()=>{
  const many=Array.from({length:8},(_,authuser)=>({
    authuser,email:"operator-"+authuser+"@example.org",ok:true
  }));
  const h=harness({
    message:(id,c)=>{
      const latest=c.events.messages.at(-1);
      if(latest.msg.slot===5)return {ok:false,reason:"signed_out",private:"not published",five_used:12};
      return {...sample,weekly_used:latest.msg.slot*10};
    }
  });
  await h.run(h.api.maybe({...batch,results:many}));
  assert.equal(h.events.created.length,8);
  assert.equal(h.events.removed.length,8);
  const posted=h.events.posts.map(({opts})=>JSON.parse(opts.body));
  assert.equal(posted.length,8);
  for(const [slot,request] of posted.entries()){
    assert.equal(request.email,many[slot].email);
    assert.equal(request.authuser,slot);
    assert.equal(request.ok,slot!==5);
    if(slot===5){
      assert.deepEqual(request,{email:many[slot].email,authuser:slot,browser_kind:"edge",
        instance_id:h.state.instanceId,ok:false,reason:"signed_out"});
    }else{
      assert.equal(request.weekly_used,slot*10);
    }
  }
  const status=h.session.usageProgress;
  assert.equal(status.ok,7);
  assert.equal(status.sent,8);
  assert.equal(status.done,8);
  assert.equal(status.running,false);
  assert.equal(status.slots[5].reason,"signed_out");
  assert(!JSON.stringify(status).includes("operator-"));
  h.cleanup();
});

test("采样中途停止后不再启动后续账号，已有的临时标签能安全收回",async()=>{
  const h=harness({message:(id,c)=>{
    c.session.usageStop=true;
    return sample;
  }});
  await h.run(h.api.maybe({...batch,results:[row,{ok:true,authuser:3,email:"next@example.org"}]}));
  assert.equal(h.events.created.length,1);
  assert.equal(h.events.removed.length,1);
  assert.equal(h.session.usageProgress.running,false);
  assert.equal(h.session.usageProgress.reason,"paused");
  assert(!h.events.posts.some(post=>post.opts.body.includes("next@example.org")));
  h.cleanup();
});
