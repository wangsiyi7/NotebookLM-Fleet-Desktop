const fs=require("node:fs");
const vm=require("node:vm");
const assert=require("node:assert/strict");
const {test}=require("node:test");
const path=require("node:path");
const quotaCode=fs.readFileSync(path.join(__dirname,"../web/static/js/13-quota-source.js"),"utf8");

function setupSource(backend) {
  const calls=[];
  const state={
    settings:{quota_reference_port:"8765",quota_reference_account_ids:"12,21"},
    accounts:[
      {id:12,enabled:1,email:"alpha@example.com",nlm_auth_status:"unauthenticated"},
      {id:21,enabled:1,email:"beta@example.com",nlm_auth_status:"unauthenticated"},
      {id:31,enabled:1,email:"other@example.com",nlm_auth_status:"unauthenticated"}
    ]
  };
  const scope = {
    STATE:state, location:{port:"8766",hostname:"127.0.0.1"}, document:{getElementById:()=>null},
    AbortSignal, fetch:async(url,options)=>{
      calls.push([url,options]);
      assert.equal(options.method,"GET");
      assert.equal(options.credentials,"omit");
      assert.equal(options.redirect,"error");
      assert.equal(options.referrerPolicy,"no-referrer");
      assert.equal(options.body,undefined);
      const parsed=new URL(url);
      assert.equal(parsed.hostname,"127.0.0.1");
      assert(["/api/health","/api/accounts"].includes(parsed.pathname));
      if(backend.error)throw Error("offline");
      return {ok:true,json:async()=>parsed.pathname==="/api/health"
        ? {service:backend.service||"notebooklm-fleet",status:"ok"} : {accounts:await backend.rows}};
    }
  };
  const view=vm.runInNewContext(quotaCode+"\nFleetQuotaSource",scope);
  return {calls,state,view};
}

function record(email, five, week, extra={}) {
  return {email,enabled:true,nlm_auth_status:"ok",quota_status:"ready",
    five_hour_remaining_pct:five,weekly_remaining_pct:week,quota_captured_at:"2026-10-01 14:20:07",
    ...extra};
}

test("只读额度按完整邮箱与已选 ID 匹配，空值和零余量分别处理，桌面状态保持不变",async()=>{
  const {view,calls,state}=setupSource({rows:[
    record("beta@example.com",0,null), record("ALPHA@EXAMPLE.COM",96.5,77),
    record("other@example.com",82,71),record("missing@example.com",31,20)
  ]});
  const before=JSON.stringify(state);
  await view.refresh();
  assert.equal(view.summary().count,2);
  assert.equal(view.summary().five,48.25);
  assert.equal(view.summary().week,77);
  assert.equal(view.get(state.accounts[0]).five_hour_remaining_pct,96.5);
  assert.equal(view.get(state.accounts[1]).weekly_remaining_pct,null);
  assert.equal(view.get(state.accounts[2]),undefined);
  assert.equal(view.get(state.accounts[0]).nlm_auth_status,undefined);
  assert.equal(JSON.stringify(state),before);
  assert.deepEqual(calls.map(([url])=>url),["http://127.0.0.1:8765/api/health","http://127.0.0.1:8765/api/accounts?quota_view=true"]);
});

test("未授权、重复邮箱、离线或未知服务不能留下旧额度",async()=>{
  const backend={rows:[record("alpha@example.com",44,52)]};
  const {view,calls}=setupSource(backend);
  await view.refresh();assert.equal(view.active,true);
  backend.rows=[record("alpha@example.com",1,2),record("alpha@example.com",90,91),
                record("beta@example.com",88,77,{nlm_auth_status:"unauthenticated"})];
  await view.refresh();assert.equal(view.active,false);
  backend.rows=[record("beta@example.com",-2,103)];
  await view.refresh();assert.equal(view.active,false);
  backend.rows=[record("alpha@example.com",44,52)];
  await view.refresh();assert.equal(view.active,true);
  backend.error=true;await view.refresh();assert.equal(view.active,false);
  backend.error=false;backend.service="unrelated";await view.refresh();
  assert.equal(view.active,false);
  assert(calls.at(-1)[0].endsWith("/health"));
});

test("停用、自身端口与非回环目标不发请求，过时异步响应不会覆盖新选择",async()=>{
  let release;
  const {state,view,calls}=setupSource({rows:new Promise(resolve=>{release=resolve;})});
  for(const value of ["","8766","8776","86","8765@wrong.org","http://example.com/"]){
    state.settings.quota_reference_port=value;
    await view.refresh();
  }
  assert.equal(calls.length,0);
  state.settings.quota_reference_port="8765";
  const pending=view.refresh();
  state.settings.quota_reference_port="";
  await view.refresh();
  release([record("alpha@example.com",87,91)]);
  await pending;
  assert.equal(view.active,false);
});

test("过期账号展示有时间的真实历史值，不进入有效均值，恢复后切回最新值",async()=>{
  const old = {quota_captured_at:"2026-09-29 10:00:00",five_hour_remaining_pct:12,weekly_remaining_pct:24};
  const backend={rows:[record("alpha@example.com",81,92),record("beta@example.com",null,null,{
    nlm_auth_status:"expired",quota_status:"error",last_successful_quota:old})]};
  const {view,state}=setupSource(backend);
  await view.refresh();
  assert.equal(view.summary().count,1);
  assert.equal(view.summary().historical,1);
  assert.equal(view.summary().five,81);
  assert.equal(view.get(state.accounts[1]).weekly_remaining_pct,24);
  assert.equal(view.get(state.accounts[1]).historical,true);
  assert.equal(view.get(state.accounts[1]).five_hour_resets_at,null);
  backend.rows[1]=record("beta@example.com",40,75);
  await view.refresh();
  assert.equal(view.summary().count,2);
  assert.equal(view.summary().historical,0);
  assert.equal(view.summary().week,83.5);
  assert.equal(state.accounts[1].nlm_auth_status,"unauthenticated");
});


test("桌面已独立登录时优先使用当前实测额，其他账号继续显示原服务快照",async()=>{
  const {view,state}=setupSource({rows:[record("alpha@example.com",1,1),record("beta@example.com",65,53)]});
  const current = state.accounts[0];
  Object.assign(current, {nlm_auth_status:"ok",quota_status:"ready",five_hour_remaining_pct:87,
    weekly_remaining_pct:76,quota_captured_at:new Date().toISOString()});
  await view.refresh();
  assert.equal(view.get(current).desktop,true);
  assert.equal(view.get(current).five_hour_remaining_pct,87);
  assert.equal(view.summary().five,76);
  assert.equal(view.summary().desktop,1);
  assert.equal(state.accounts[1].nlm_auth_status,"unauthenticated");
});
