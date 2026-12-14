const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const base = path.resolve(__dirname,"../browser_extension");
const source = name => fs.readFileSync(path.join(base,name),"utf-8");
const load = (extra = {}) => vm.runInNewContext(source("discovery.js") + "\nFleetDiscovery",
  {URL,AbortSignal,navigator:{userAgent:"Chrome/127"},...extra});
test("MV3 v2 keeps popup independent, no credential export",() => {
  const manifest = JSON.parse(source("manifest.json"));
  assert.equal(manifest.version,"2.1.0");
  assert(manifest.host_permissions.includes("*://*.google.com/*"));
  assert(!manifest.permissions.includes("cookies"));
  assert(!source("popup.js").includes("sendMessage"));
  assert(source("popup.js").includes("autosync"));
  assert(source("popup.html").includes("discovery.js"));
});
test("Workspace, ambiguous addresses, UA, skipped slots, slot-zero fallback",async () => {
  const fleet = load();
  assert.equal(fleet.activeEmail('WIZ_global_data = {"oPEP7c":"Name+work@Dept.School.edu.cn"}; "other@bar.com"'),"name+work@dept.school.edu.cn");
  assert.equal(fleet.activeEmail('"support@google.com" "test@school.edu"'),"test@school.edu");
  assert.equal(fleet.activeEmail('"a@school.edu" "b@school.edu"'),"");
  assert.equal(fleet.identifyBrowser("Win Chrome/98 Edg/127"),"edge");
  assert.equal(fleet.identifyBrowser("Chrome/98"),"chrome");
  const slots=["a@x.io","","b@y.io","b@y.io","c@z.io","a@x.io","later@y.io"];
  let n=0;
  const scan=await fleet.scan(16,null,async i=>{n++;return slots[i]});
  assert.equal(n,7);
  assert.deepEqual(Array.from(scan.accounts,x=>x.authuser),[0,2,4]);
  assert.equal((await fleet.scan(24,null,i=>"user"+i+"@company.com")).accounts.length,16);
});
test("only loopback 8765-8775, incompatible servers skipped",async () => {
  const ports=[];
  const f=load({chrome:{storage:{local:{get:async()=>({port:9999}),set:async()=>{}}}},
    fetch:async url=>{
      const address = new URL(url);
      assert.equal(address.hostname,"127.0.0.1");
      ports.push(+address.port);
      return {ok:true,json:async()=>({protocol:2,desktop_mode:false,service:address.port==="8775"?"notebooklm-fleet":"other",token:"x".repeat(24)})};
    }});
  assert.equal((await f.connect()).base,"http://127.0.0.1:8775");
  assert.deepEqual(ports,Array.from({length:11},(_,i)=>8765+i));
});

function pairHarness(servers, initial={}) {
  const storage = {...initial}, writes = [], requests = [];
  const chrome = {
    storage:{local:{
      get:async keys=>Object.fromEntries((Array.isArray(keys)?keys:[keys]).map(k=>[k,storage[k]])),
      set:async values=>Object.assign(storage,values)
    }},
    alarms:{get:async()=>({periodInMinutes:15})}
  };
  const fetch = async (url, options={})=>{
    const parsed=new URL(url);
    assert.equal(parsed.hostname,"127.0.0.1");
    assert.equal(options.credentials,"omit");
    assert.equal(options.redirect,"error");
    const port=Number(parsed.port);
    assert(port>=8765 && port<=8775);
    requests.push([port, parsed.pathname]);
    const spec=servers[port];
    if(!spec) throw Error("closed");
    if(parsed.pathname==="/api/system/info") {
      if(spec.infoError) throw Error("unavailable");
      return {ok:true,json:async()=>({desktop_mode:spec.desktop,port:spec.port??port})};
    }
    if(parsed.pathname==="/api/accounts/sync-discovered-batch") {
      writes.push([port, options.headers["X-Fleet-Heartbeat-Token"], JSON.parse(options.body).accounts.length]);
      return {ok:true,json:async()=>({synced_count:0,created_count:0,results:[]})};
    }
    assert.equal(parsed.pathname,"/api/accounts/heartbeat-config");
    if (spec.slow) await new Promise(resolve=>setTimeout(resolve,spec.slow));
    return {ok:true,json:async()=>({protocol:2,service:spec.service||"notebooklm-fleet",token:"t".repeat(24)+port,
      interval_minutes:15,max_slots:1,auto_register:true,base:"https://wrong.invalid/",...spec.extra})};
  };
  return {fleet:load({chrome,fetch,crypto:{randomUUID:()=>"isolated-test"},setTimeout}),storage,writes,requests};
}
test("cached web service cannot capture a desktop scan, even when it responds first",async()=>{
  const {fleet,storage,requests}=pairHarness({8765:{desktop:false},8766:{desktop:true,slow:20}}, {port:8765});
  const cfg=await fleet.connect();
  assert.equal(cfg.base,"http://127.0.0.1:8766");
  assert.equal(cfg.desktop_mode,true);
  assert.equal(storage.port,8766);
  assert.equal(storage.desktopOnly,true);
  assert(!("token" in storage));
  assert(requests.some(([port,path])=>port===8766 && path==="/api/system/info"));
});
test("a paired desktop can move ports but a daemon alone cannot inherit its data",async()=>{
  const servers={8765:{desktop:false},8766:{desktop:true}};
  const {fleet,storage,writes}=pairHarness(servers,{port:8765});
  await fleet.connect();
  delete servers[8766];
  await assert.rejects(fleet.connect(),/未找到已配对/);
  assert.equal(storage.port,8766);
  servers[8772]={desktop:true};
  assert.equal((await fleet.connect()).port,8772);
  assert.deepEqual(writes,[]);
});
test("web-only installations keep working and unverified services are skipped", async()=>{
  const {fleet,storage}=pairHarness({8765:{desktop:true,service:"other"},8766:{desktop:true,port:9999},
    8767:{desktop:true,infoError:true},8775:{desktop:false}}, {port:9999});
  assert.equal((await fleet.connect()).base,"http://127.0.0.1:8775");
  assert.equal(storage.port,8775);
  assert(!storage.desktopOnly);
});
test("a cached default never overrides a verified desktop and incompatible versions cannot opt in",async()=>{
  const {fleet,requests}=pairHarness({8765:{desktop:false,extra:{desktop_mode:false}},8766:{desktop:true,extra:{protocol:1}},
    8775:{desktop:true,extra:{desktop_mode:true,port:8775}}},{port:8765,desktopOnly:false});
  assert.equal((await fleet.connect()).port,8775);
  assert(!requests.some(([,path])=>path==="/api/system/info"));
});

test("仅重试短时异常和中间空槽，失效槽位不使用旧身份补齐",async()=>{
  const f=load(),hits=new Map();
  const scan=await f.scan(16,null,async i=>{
    const count=1+(hits.get(i)||0);hits.set(i,count);
    if(i===1&&count===1)throw Error("interrupted");
    if(i===2&&count===1)return "";
    return ["a@example.org","b@example.org","c@example.org","d@example.org","a@example.org"][i];
  });
  assert.deepEqual(Array.from(scan.accounts,x=>x.authuser),[0,1,2,3]);
  assert.equal(scan.failures,0);
  assert.equal(hits.get(1),2);
  assert.equal(hits.get(2),2);
  const missing=await f.scan(8,null,i=>["a@example.org","","b@example.org","a@example.org"][i]);
  assert.deepEqual(Array.from(missing.accounts,x=>x.authuser),[0,2]);
  const failed=await f.scan(2,null,i=>{if(i===0)throw Error("offline");return "b@example.org";});
  assert.equal(failed.failures,1);
  assert.equal(failed.accounts.length,1);
});
