/* 网页用量只展示在本机，不应变更任何授权和任务状态。 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const src = fs.readFileSync(path.join(__dirname, "../web/static/js/15-browser-usage.js"), "utf8");
const start = Date.UTC(2026, 8, 10, 3, 0, 0);
const iso = (offset = 0) => new Date(start + offset).toISOString();
const account = (id, extra = {}) => ({
  id, alias: "测试账号-" + id, authuser_slot: id - 1, enabled: 1,
  nlm_auth_status: "unauthenticated", official_oauth_status: "not_configured",
  oauth_status_live: "not_configured", ...extra
});
const sample = (id, extra = {}) => ({
  account_id: id, authuser: id - 1, browser_kind: "edge", ok: true,
  measured_at: iso(), last_attempt_at: iso(), five_used: 0, weekly_used: 43,
  five_reset: "Resets at 0:39", weekly_reset: "Resets 12月15日 at 14:39",
  history: [], ...extra
});

function setup(accounts, items) {
  let now = start, tick;
  const rendered=[];
  class Clock extends Date { static now() { return now; } }
  const state = {
    settings: {browser_usage_enabled: "true", browser_sync_minutes: "15"},
    accounts, dashboard: {kpis: {accounts_healthy: 0, avg_five_hour_remaining_pct: null}},
    tasks: [{id: 92, status: "waiting_quota", preferred_account_id: 1}]
  };
  const calls = [], elements = new Map(), changes = [];
  function node(name) {
    if (!elements.has(name)) elements.set(name, {
      classList: {toggle() {}, contains() { return false; }},
      textContent: "", hidden: false, querySelector: () => null
    });
    return elements.get(name);
  }
  let read = async () => ({items});
  const document = {getElementById: node, addEventListener() {}, hidden: false};
  const web = vm.runInNewContext(src + "\nFleetWebUsage", {
    document, Date: Clock, STATE: state, AbortSignal, setInterval(fn) {tick=fn;},
    esc: s => String(s).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;"),
    api: async (route, options) => {calls.push({route,options}); return read();},
    FleetSettings: {persist: async values => {
      changes.push({...values});
      for(const [k,v] of Object.entries(values)) state.settings[k] = String(v);
    }},
    FleetUI: {refreshQuotaView: () => web.refresh(),showWebSamples(){rendered.push({...web.summary()});}}
  });
  return {web, state, calls, node, changes, rendered, tick:()=>tick(), next: fn => {read = fn;}, advance: ms => {now += ms;}};
}

test("网页已用换算为剩余，正确处理 0%、100% 和小数，刷新时间保持原文含义", async () => {
  const accounts = [account(1),account(2),account(3)];
  const {web, calls} = setup(accounts, [
    sample(3,{five_used:12.25,weekly_used:82.75}),
    sample(1),sample(2,{five_used:100,weekly_used:0,browser_kind:"chrome"})
  ]);
  await web.refresh();
  assert.equal(calls.length,1);
  assert.equal(calls[0].route,"/api/system/browser-usage");
  assert.equal(calls[0].options.method || "GET","GET");
  assert.equal(calls[0].options.body,undefined);
  assert.equal(calls[0].options.cache,"no-store");
  const readings=accounts.map(a=>web.get(a));
  assert.deepEqual(readings.map(q=>q.five_hour_remaining_pct),[100,0,87.75]);
  assert.deepEqual(readings.map(q=>q.weekly_remaining_pct),[57,100,17.25]);
  assert.equal(web.summary().count,3);
  assert.equal(web.summary().five,(100+0+87.75)/3);
  assert.equal(web.summary().week,(57+100+17.25)/3);
  assert.match(web.statusLine(accounts[0]),/Edge/);
  assert.match(web.statusLine(accounts[1]),/Chrome/);
  assert.match(web.panel(),/0:39/);
  assert.match(web.panel(),/12月15日 14:39/);
});

test("失败和过期样本仅作历史，未知值不补零，不参与均值", async () => {
  const people = [1,2,3,4,5,6].map(x=>account(x));
  const {web} = setup(people, [
    sample(1,{five_used:90,weekly_used:60}),
    sample(2,{ok:false,reason:"signed_out",last_attempt_at:iso(),measured_at:iso(-120000)}),
    sample(3,{measured_at:iso(-32*60000)}),
    sample(4,{ok:false,reason:"timeout",measured_at:null,five_used:null,weekly_used:null}),
    sample(5,{weekly_used:101}),sample(6,{five_used:-1})
  ]);
  await web.refresh();
  assert.deepEqual({...web.summary()},{count:1,five:10,week:40});
  for(const a of people.slice(1,3)){
    assert.equal(web.get(a).historical,true);
    assert.equal(web.get(a).active,false);
    assert.match(web.history(a),/历史/);
    assert.doesNotMatch(web.statusLine(a),/已登录|已授权|网页已测/);
  }
  assert.match(web.statusLine(people[1]),/退出登录/);
  for(const a of people.slice(3)){
    assert.equal(web.get(a).active,false);
    assert.equal(web.get(a).five_hour_remaining_pct,null);
    assert.equal(web.get(a).weekly_remaining_pct,null);
    assert.equal(web.history(a),"");
  }
});

test("新鲜度随时钟和采样间隔变化，无有效样本时显示未知", async () => {
  const a=account(1);
  const {web,state,advance}=setup([a],[sample(1)]);
  await web.refresh();
  advance(31*60000);
  assert.equal(web.get(a).active,true);
  advance(1);
  assert.equal(web.get(a).historical,true);
  assert.deepEqual({...web.summary()},{count:0,five:null,week:null});
  state.settings.browser_sync_minutes="30";
  assert.equal(web.get(a).active,true);
  state.settings.browser_sync_minutes="5";
  assert.equal(web.get(a).active,false);
});

test("不同账号、槽位变动和停用必须立即排除旧读数", async () => {
  const a=account(1), b=account(2,{enabled:0});
  const {web,next}=setup([a,b],[sample(1),sample(2),sample(13)]);
  await web.refresh();
  assert.equal(web.summary().count,1);
  assert.equal(web.get(b),null);
  assert.equal(web.get(account(4)),null);
  a.authuser_slot=7;
  assert.equal(web.get(a),null);
  assert.equal(web.history(a),"");
  assert.equal(web.summary().count,0);
  next(async()=>({items:[sample(1,{authuser:7,five_used:37})]}));
  await web.refresh();
  assert.equal(web.get(a).five_hour_remaining_pct,63);
  a.enabled=0;
  assert.equal(web.summary().count,0);
});

test("读数和历史展示不改变桌面授权、调度任务与账号额度", async () => {
  const history=Array.from({length:30},(_,i)=>({five_used:i,weekly_used:2*i,measured_at:iso((i-30)*60000)}));
  const a=account(1,{alias:"<alias>",weekly_remaining_pct:8, five_hour_remaining_pct:3});
  const {web,state,changes}=setup([a],[sample(1,{history,five_reset:"<display>"})]);
  const before=JSON.stringify(state);
  await web.refresh();
  web.paint();
  const html=web.history(a);
  assert.equal((html.match(/<tr>/g)||[]).length,25);
  assert.match(html,/71\.0%/);
  assert.match(html,/42\.0%/);
  assert.match(html,/[仅只]用于监控/);
  assert.doesNotMatch(html,/已登录|已授权|<display>/);
  assert.doesNotMatch(web.panel(),/<alias>|<display>/);
  assert.equal(JSON.stringify(state),before);
  assert.equal(changes.length,0);
});

test("关闭时清空视图，延迟到达的前一轮响应不能覆盖重新开启的结果", async () => {
  const a=account(1);
  const {web,node,calls,changes,next,state}=setup([a],[sample(1)]);
  web.bind();
  await web.refresh();
  let resolveOld;
  next(()=>new Promise(resolve=>{resolveOld=resolve;}));
  const obsolete=web.refresh();
  const again=web.refresh();
  assert.equal(calls.length,2);
  await node("stopBrowserUsage").onclick();
  assert.equal(web.enabled(),false);
  assert.equal(web.get(a),null);
  assert.equal(web.history(a),"");
  assert.equal(web.summary().count,0);
  assert.equal(calls.length,2);
  assert.deepEqual(changes[0],{browser_usage_enabled:false,browser_usage_request:""});
  next(async()=>({items:[sample(1,{five_used:25})]}));
  assert.equal(node("requestBrowserUsage").textContent,"管理与测试");
  state.settings.browser_usage_enabled="true";
  await web.refresh();
  assert.equal(web.enabled(),true);
  assert.equal(web.get(a).five_hour_remaining_pct,75);
  resolveOld({items:[sample(1,{five_used:98})]});
  await Promise.all([obsolete,again]);
  assert.equal(web.get(a).five_hour_remaining_pct,75);
  assert.equal(calls.length,3);
  assert.equal(node("requestBrowserUsage").disabled,false);
});

test("读取失败或返回格式不符时移除旧样本，允许随后恢复", async () => {
  const a=account(1);
  const {web,next,node}=setup([a],[sample(1)]);
  await web.refresh();
  for(const read of [async()=>{throw Error("private-test-sentinel");},async()=>({items:{}})]){
    next(read);
    await web.refresh();
    assert.equal(web.get(a),null);
    assert.equal(web.summary().count,0);
    assert.doesNotMatch(node("usageHint").textContent,/private-test-sentinel/);
    next(async()=>({items:[sample(1)]}));
    await web.refresh();
    assert.equal(web.summary().count,1);
  }
});

test("采样进度排除停用账号、旧槽位、无效尝试时间及未来时间",async()=>{
  const accounts=[account(1),account(2,{enabled:0}),account(3,{authuser_slot:8}),account(4),account(5)];
  const {web,state,node}=setup(accounts,[
    sample(1),sample(2),sample(3),
    sample(4,{last_attempt_at:"bad",measured_at:null,ok:false}),
    sample(5,{last_attempt_at:iso(120000),measured_at:iso(120000)})
  ]);
  state.settings.browser_usage_request=String(start-5000);
  await web.refresh();
  assert.match(node("usageHint").textContent,/1\/4/);
  assert.match(node("ledgerQuotaSource").textContent,/1\s*\/\s*4/);
  assert.equal(web.summary().count,1);
  assert.equal(web.get(accounts[2]),null);
});

test("已用百分比缺失、不是数字或超出范围时不报告已测，未来时间不伪造新鲜度",async()=>{
  const a=account(1);
  const {web,next}=setup([a],[]);
  for(const invalid of [
    {five_used:null},{weekly_used:undefined},{weekly_used:"70"},{five_used:NaN},
    {weekly_used:Infinity},{five_used:-1},{weekly_used:101},
    {measured_at:"invalid-time"},{measured_at:iso(120000)}
  ]){
    next(async()=>({items:[sample(1,invalid)]}));
    await web.refresh();
    assert.equal(web.get(a).active,false);
    assert.equal(web.get(a).valid,false);
    assert.doesNotMatch(web.statusLine(a),/已测|已登录/);
    assert.equal(web.history(a),"");
    assert.deepEqual({...web.summary()},{count:0,five:null,week:null});
  }
});

test("无效历史值不生成 100% 幻象，缺失和异常历史条目不影响有效数据",async()=>{
  const a=account(1);
  const good={measured_at:iso(-3000),five_used:12.5,weekly_used:26.25};
  const {web}=setup([a],[sample(1,{history:[
    null,{},good,{...good,five_used:null},{...good,weekly_used:""},
    {...good,weekly_used:101},{...good,five_used:-1},
    {...good,measured_at:iso(120000)},{...good,measured_at:"invalid"}
  ]})]);
  await web.refresh();
  const html=web.history(a);
  assert.equal(web.get(a).history.length,1);
  assert.match(html,/87\.5%/);
  assert.match(html,/73\.8%/);
  assert.doesNotMatch(html,/100\.0%|NaN|Invalid Date/);
  assert.equal(web.summary().count,1);
});

test("后台轮询失败时仪表盘必须立即重绘为空，不继续显示上轮额度",async()=>{
  const a=account(1);
  const {web,node,next,tick,rendered}=setup([a],[sample(1,{five_used:14,weekly_used:23})]);
  node("panelDash").classList.contains=name=>name==="show";
  web.bind();
  await tick();
  assert.deepEqual(rendered.at(-1),{count:1,five:86,week:77});
  next(async()=>{throw Error("断开");});
  await tick();
  assert.match(node("usageHint").textContent,/无法读取/);
  assert.deepEqual({...web.summary()},{count:0,five:null,week:null});
  assert.deepEqual(rendered.at(-1),{count:0,five:null,week:null});
  assert.equal(web.history(a),"");
  assert.doesNotMatch(web.statusLine(a),/已测|登录/);
});
