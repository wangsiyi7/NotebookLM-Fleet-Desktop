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
  assert.equal(manifest.version,"2.0.0");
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
  assert.equal(n,6);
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
      return {ok:true,json:async()=>({protocol:2,service:address.port==="8775"?"notebooklm-fleet":"other",token:"x".repeat(24)})};
    }});
  assert.equal((await f.connect()).base,"http://127.0.0.1:8775");
  assert.deepEqual(ports,Array.from({length:11},(_,i)=>8765+i));
});
