/* 只读通道在本机 Node 沙箱内验证，禁止真实浏览器和网络请求。 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/static/js/14-channels.js"), "utf8");
const account = (id, fields={}) => ({
  id, enabled:true, authuser_slot:id-1, email:"person"+id+"@example.org",
  oauth_status_live:"not_configured", nlm_auth_status:"unauthenticated", ...fields
});
const escapeHtml = value => String(value).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;");
const response = (body, status=200) => ({ok:status>=200&&status<300,status,json:async()=>body});

function scene(accounts, respond) {
  const elements = new Map(), actions = [], calls = [];
  function node(name) {
    if(!elements.has(name)) elements.set(name,{
      textContent:"",innerHTML:"",value:"",isConnected:true,disabled:false,hidden:false,
      classList:{toggle(){},add(){}}, addEventListener(type,fn){this[type]=fn;},
      querySelector(selector){return node(selector.replace(/^#/,""));},
      querySelectorAll(){return [];}
    });
    return elements.get(name);
  }
  const quota = Object.freeze({tier:"ultra",five_hour_remaining_pct:100,weekly_remaining_pct:70,historical:true});
  const channels = vm.runInNewContext(source+"\nFleetChannels",{
    STATE:{accounts},URLSearchParams,AbortSignal,esc:escapeHtml,tierPill:tier=>tier,
    document:{getElementById:node,querySelectorAll:()=>[],activeElement:null},
    FleetQuotaSource:{active:true,get:()=>quota},
    oauthOfficial:id=>actions.push(["ch1",id]),openCh2LoginModal:id=>actions.push(["ch2",id]),
    showModal:()=>{},fetch:async (url,options)=>{
      const target=new URL(url,"http://127.0.0.1:8766/");
      calls.push({target,options});
      return respond(target,options);
    }
  });
  channels.bind();
  channels.paint();
  return {channels,node,actions,calls};
}

function checkRequest(call, route) {
  assert.equal(call.target.origin,"http://127.0.0.1:8766");
  assert.equal(call.target.pathname,"/api/official/"+route);
  assert.equal(call.options.method,"GET");
  assert.equal(call.options.body,undefined);
  assert.equal(call.options.credentials,"omit");
  assert.equal(call.options.redirect,"error");
  assert.equal(call.options.cache,"no-store");
  assert(call.options.signal);
}

test("只读参考额度不能授予任一桌面通道，已停用账号不会进入登录向导",async()=>{
  const rows=[
    account(1,{enabled:false,oauth_status_live:"ok",nlm_auth_status:"ok"}),
    account(3),account(2,{official_oauth_status:"ok",oauth_status_live:"expired"})
  ];
  const before=JSON.stringify(rows);
  const {channels,node,actions,calls}=scene(rows,()=>assert.fail("此时不应发起请求"));
  assert.match(channels.level(rows[1]),/历史/);
  assert.equal(node("stat-ch1").textContent,"0 / 2");
  assert.equal(node("stat-ch2").textContent,"0 / 2");
  assert.equal(node("checkChannels").disabled,true);
  await channels.checkAll();
  assert.equal(calls.length,0);
  channels.next("ch1");channels.next("ch2");
  assert.deepEqual(actions,[["ch1",2],["ch2",2]]);
  assert.equal(JSON.stringify(rows),before);
});

test("只读检测仅向当前实例分别发送精确通道的 GET，不触发生成或跨通道回退",async()=>{
  const rows=[
    account(3,{nlm_auth_status:"ok"}),
    account(8,{oauth_status_live:"ok"}),
    account(2,{nlm_auth_status:"ok",oauth_status_live:"ok"}),
    account(7),account(6,{enabled:false,oauth_status_live:"ok"})
  ];
  const {channels,calls,actions,node}=scene(rows,url=>response({channel_used:url.searchParams.get("channel"),notebooks:[]}));
  await channels.checkAll();
  for(const call of calls) checkRequest(call,"notebooks");
  assert.deepEqual(calls.map(({target})=>target.searchParams.get("account_id")+":"+target.searchParams.get("channel")).sort(),
    ["2:notebooklm_py","2:official_rest","3:notebooklm_py","8:official_rest"]);
  assert.equal(actions.length,0);
  assert.match(node("channelLog").textContent,/4 \/ 4/);
  assert.match(channels.badges(rows[0],"ch2"),/0 本/);
  assert.match(channels.badges(rows[1],"ch1"),/0 本/);
  assert.doesNotMatch(channels.badges(rows[1],"ch2"),/0 本/);
});

test("错误只显示脱敏原因，通道错配不算成功，重新授权只选中失效项",async()=>{
  const rows=[account(2,{oauth_status_live:"ok"}),account(4,{oauth_status_live:"ok"})];
  const {channels,node,actions,calls}=scene(rows,url=>url.searchParams.get("account_id")==="2"
    ?response({detail:"invalid_grant: private-test-description"},400)
    :response({channel_used:"notebooklm_py",notebooks:[{title:"not-expected"}]}));
  await channels.checkAll();
  assert.equal(calls.length,2);
  assert.match(node("channelLog").textContent,/0 \/ 2/);
  assert.match(channels.badges(rows[0],"ch1"),/失效/);
  assert.doesNotMatch(channels.badges(rows[0],"ch1"),/private-test-description|invalid_grant/);
  assert.match(channels.badges(rows[1],"ch1"),/不符合预期/);
  assert.doesNotMatch(channels.badges(rows[1],"ch1"),/not-expected/);
  channels.next("ch1");
  assert.deepEqual(actions,[["ch1",2]]);
});

test("同一账号请求去重，停止后只等待已出发的两项检测，换邮箱后不沿用结果",async()=>{
  const rows=[1,2,3,4].map(i=>account(i,{oauth_status_live:"ok"}));
  const pending=[];
  const {channels,node,calls}=scene(rows,()=>new Promise(resolve=>pending.push(resolve)));
  const run=channels.checkAll();
  await channels.checkAll();
  channels.openPanel(rows[0],"ch1");
  assert.equal(calls.length,2);
  assert.equal(node("checkChannels").disabled,true);
  node("stopChannels").onclick();
  pending.forEach(resolve=>resolve(response({channel_used:"official_rest",notebooks:[]})));
  await run;
  assert.equal(calls.length,2);
  assert.match(node("channelLog").textContent,/停止/);
  assert.match(channels.badges(rows[0],"ch1"),/0 本/);
  assert.doesNotMatch(channels.badges({...rows[0],email:"different@example.org"},"ch1"),/0 本/);
});

test("笔记本标题和来源均转义，查看来源沿用账户及资源标识，收起不再次发出请求",async()=>{
  const row=account(11,{oauth_status_live:"ok"});
  const {channels,node,calls}=scene([row],url=>response(url.pathname.endsWith("/sources")
    ? {channel_used:"official_rest",sources:[{displayName:"<raw-source>"}]}
    : {channel_used:"official_rest",notebooks:[{id:"local-identifier",resource_name:"notebooks/id+1",title:"<raw-title>"}]}));
  const out=node("sources");
  out.hidden=true;
  const button={dataset:{openBook:"0"},closest:()=>({querySelector:()=>out})};
  const results=node("channelResults");
  results.querySelectorAll=selector=>selector==="[data-open-book]"?[button]:[];
  channels.openPanel(row,"ch1");
  await new Promise(resolve=>setImmediate(resolve));
  checkRequest(calls[0],"notebooks");
  assert.match(results.innerHTML,/&lt;raw-title&gt;/);
  await button.onclick();
  checkRequest(calls[1],"sources");
  assert.equal(calls[1].target.searchParams.get("account_id"),"11");
  assert.equal(calls[1].target.searchParams.get("channel"),"official_rest");
  assert.equal(calls[1].target.searchParams.get("notebook_id"),"notebooks/id+1");
  assert.match(out.innerHTML,/&lt;raw-source&gt;/);
  await button.onclick();
  assert.equal(out.hidden,true);
  assert.equal(calls.length,2);
});
