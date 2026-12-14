const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const code = fs.readFileSync(path.resolve(__dirname,"../browser_extension/usage-page.js"),"utf8");
const parser = vm.runInNewContext(code+"\nFleetUsagePage",{URL});
const parse = str => ({...parser.parseUsage(str)});

test("英文原生用量页的百分比与两种重置时间，不采集升级广告",()=>{
  const result = parse([
    "Gemini Notebook AI Usage & Limits",
    "Current Gemini Notebook AI usage", "0% used", "Resets at 0:39",
    "Weekly limit", "43% used", "Resets 12月15日 at 14:39",
    "Upgrade to AI Ultra: Get 20X more usage than the AI Pro Plan"
  ].join("\n"));
  assert.deepEqual(result,{ok:true,five_used:0,weekly_used:43,
    five_reset:"Resets at 0:39",weekly_reset:"Resets 12月15日 at 14:39"});
});

test("中文用量与英文剩余额度分别解析，允许缺少刷新时间",()=>{
  assert.deepEqual(parse("当前 Gemini Notebook AI 用量\n已使用 12.5％\n将于 13:28 重置\n每周限额\n已用 100%\n于 12月17日 16:20 重置"),
    {ok:true,five_used:12.5,weekly_used:100,five_reset:"将于 13:28 重置",weekly_reset:"于 12月17日 16:20 重置"});
  assert.deepEqual(parse("Current AI usage 99.6% remaining Weekly limit 0% left"),
    {ok:true,five_used:0.4,weekly_used:100,five_reset:"",weekly_reset:""});
  assert.deepEqual(parse("当前用量 剩余 10 % 每周上限 2% 已使用"),
    {ok:true,five_used:90,weekly_used:2,five_reset:"",weekly_reset:""});
});

test("任一窗口缺失、占比异常或歧义时，不返回猜测读数",()=>{
  for (const sample of [
    "Current Gemini Notebook AI usage 10% used",
    "Weekly limit 1% used Current AI usage 2% used",
    "Current AI usage 1% Weekly limit 7% used",
    "Current AI usage 101% used Weekly limit 1% used",
    "Current AI usage -9% used Weekly limit 1% used",
    "Current AI usage 1% used 7% used Weekly limit 1% used",
    "Current AI usage 3% used Weekly limit 1% used Weekly limit 3% used",
    "Current AI usage 1% used Weekly limit unavailable",
    "Current AI usage 1% used Weekly limit secret@example.org"
  ]){
    const result=parse(sample);
    assert.equal(result.ok,false,sample);
    assert.deepEqual(Object.keys(result),["ok","reason"]);
  }
});

test("来源只限 HTTPS 首页，显式槽位不得错配",()=>{
  const accepted=["https://notebook.google.com/?authuser=5","https://notebooklm.google.com/u/5/","https://notebook.google.com/"];
  for(const target of accepted)assert(parser.pageMatches(target,5),target);
  const rejected=["https://notebook.google.com/notebook/id","https://accounts.google.com/",
    "http://notebook.google.com/","https://notebook.google.com:444/","https://notebook.google.com.evil.example/",
    "https://notebook.google.com/?authuser=5&authuser=7","https://notebook.google.com/?authuser=15",
    "https://notebook.google.com/u/4/","https://name@notebook.google.com/","invalid"];
  for(const target of rejected)assert(!parser.pageMatches(target,5),target);
  for(const slot of [-1,16,"5",null])assert(!parser.pageMatches(accepted[2],slot));
});

test("仅可靠的账号按钮可确认邮箱，忽略协作者，拒绝错配",()=>{
  const en="Google Account: Demo User (Foo+test@example.org), Google membership";
  const zh="Google 账号：示例（demo@example.org）";
  assert.equal(parser.identity([en,"Collaboration other@example.org"],"foo+test@example.org"),"ok");
  assert.equal(parser.identity([zh],"demo@example.org"),"ok");
  assert.equal(parser.identity([en],"foo@example.org"),"identity_mismatch");
  assert.equal(parser.identity([en,zh],"demo@example.org"),"ambiguous");
  assert.equal(parser.identity(["Demo (demo@example.org)"],"demo@example.org"),"unavailable");
});

// Deterministic tests for the isolated content script. The controls expose
// rendered text and accessibility labels only, as the live extension does.
function pageHarness({shownEmail="demo@example.org", hiddenSettings=false, body, changeIdentity=false, covered=false, chinese=false, lostIdentity=false}={}) {
  const clicks=[];
  let stage="settings", onMessage, controlsRead=0;
  const w={};w.top=w;
  const runtime={id:"fleet",onMessage:{addListener(fn){onMessage=fn;}}};
  const node=(label,action,hidden=false,innerText="")=>({
    isConnected:true,innerText, matches:()=>false, closest:()=>null,
    getAttribute:key=>key==="aria-label"?label:null,
    getClientRects:()=>hidden?[]:[{width:50,height:25}],
    click:()=>{clicks.push(label);stage=action;}
  });
  const upgrade=node("Upgrade","unexpected");
  const settings=node(chinese?"设置":"Settings","menu",hiddenSettings);
  const usage=node(chinese?"显示用量和使用限制对话框":"Show usage dialog","reading");
  const dialog=node("","",false,body||"Current Gemini Notebook AI usage 0% used Resets at 0:39 Weekly limit 43% used Resets 12月15日 at 14:39");
  dialog.querySelector=sel=>sel.includes("#dialog-title")?{innerText:chinese?"Gemini Notebook 的 AI 用量和使用限制":"Gemini Notebook AI Usage & Limits"}:null;
  let pending=[];
  let stamp=0;
  const account=node("","unexpected");
  account.getAttribute=()=> "Google Account: Test ("+(stage==="reading"&&changeIdentity?"other@example.org":shownEmail)+")";
  account.closest=selector=>covered && stage!=="settings" && selector.includes("aria-hidden");
  const document={
    hidden:true,
    querySelectorAll(selector) {
      controlsRead++;
      if(selector.includes("a[aria-label]")){
        return lostIdentity&&stage==="reading"?[]:[account];
      }
      if(selector.includes('[role="dialog"]'))return stage==="reading"?[dialog]:[];
      if(selector.includes("menuitem"))return stage==="menu"?[usage,upgrade]:[];
      if(selector.includes("button[title]"))return [upgrade,settings];
      return [];
    }
  };
  vm.runInNewContext(code,{window:w,chrome:{runtime},document,URL,location:{href:"https://notebook.google.com/?authuser=3"},
    Date:{now:()=>stamp},getComputedStyle:()=>({visibility:"visible",opacity:"1",display:"block"}),
    setTimeout:(fn,ms)=>{pending.push(()=>{stamp+=ms;fn();});}});
  const msg={type:"fleet.usage.read",slot:3,email:"demo@example.org"};
  const request=(sender={id:"fleet"},payload=msg)=>new Promise(resolve=>{
    const asyncReply=onMessage(payload,sender,resolve);
    if(!asyncReply)resolve(null);
  });
  async function complete(){
    for(let i=0;i<90 && pending.length;i++){
      pending.shift()();await Promise.resolve();
    }
  }
  return {clicks,request,complete,msg,controlsRead:()=>controlsRead};
}

test("未收到扩展后台指令时不检查页面，错误发送者和槽位不能触发操作",async()=>{
  const h=pageHarness();
  assert.equal(h.controlsRead(),0);
  assert.equal(await h.request({id:"untrusted"}),null);
  assert.equal(await h.request({id:"fleet",tab:{id:4}}),null);
  assert.equal(await h.request({id:"fleet"},{...h.msg,type:"other"}),null);
  assert.equal((await h.request({id:"fleet"},{...h.msg,slot:1})).reason,"wrong_page");
  assert.equal(h.controlsRead(),0);
  assert.deepEqual(h.clicks,[]);
});

test("后台标签只点击设置和用量按钮，同一读取合并，拒绝并发换号",async()=>{
  const h=pageHarness();
  const first=h.request(),again=h.request();
  assert.equal((await h.request({id:"fleet"},{...h.msg,email:"other@example.org"})).reason,"ambiguous");
  await h.complete();
  const reading=await first;
  assert.deepEqual({...reading},{ok:true,five_used:0,weekly_used:43,
    five_reset:"Resets at 0:39",weekly_reset:"Resets 12月15日 at 14:39"});
  assert.deepEqual({...await again},{...reading});
  assert.deepEqual(h.clicks,["Settings","Show usage dialog"]);
});

test("弹窗邮箱变化、按钮无布局或读数缺失时不返回错误额度",async()=>{
  const bad=pageHarness({shownEmail:"other@example.org"});
  assert.equal((await bad.request()).reason,"identity_mismatch");
  assert.deepEqual(bad.clicks,[]);
  const hidden=pageHarness({hiddenSettings:true}),p=hidden.request();
  await hidden.complete();
  assert.equal((await p).reason,"timeout");
  assert.deepEqual(hidden.clicks,[]);
  const changed=pageHarness({changeIdentity:true}),q=changed.request();
  await changed.complete();assert.equal((await q).reason,"identity_mismatch");
  const missing=pageHarness({body:"Current AI usage 3% used Weekly limit"}),z=missing.request();
  await missing.complete();assert.equal((await z).ok,false);
});

test("中文菜单和弹窗遮盖下能核对原账号，身份按钮消失时不发送读数",async()=>{
  const h=pageHarness({covered:true,chinese:true,body:"当前 Gemini Notebook 的 AI 使用量 已使用 10% 每周限额 已使用 5%"});
  const p=h.request();await h.complete();
  assert.deepEqual({...await p},{ok:true,five_used:10,weekly_used:5,five_reset:"",weekly_reset:""});
  assert.deepEqual(h.clicks,["设置","显示用量和使用限制对话框"]);
  const lost=pageHarness({lostIdentity:true}),unverified=lost.request();
  await lost.complete();
  assert.equal((await unverified).ok,false);
});
