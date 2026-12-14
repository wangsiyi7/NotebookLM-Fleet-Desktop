"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const model=require("../fleet_core/web/model.js");
const rows=[
  {entry:"a1",book:"book",title:"研究资料",account:"a",label:"甲",kind:"notebook",blocked:"登录"},
  {entry:"b2",book:"book",title:"研究资料",account:"b",label:"乙",kind:"notebook",blocked:""},
  {entry:"c",book:"doc",title:"Local 文档",account:"local",label:"本机",kind:"local",blocked:""}
];
test("共享本只渲染一次，保留各账号访问关系，不自动换号",()=>{
  const list=model.group(rows);
  assert.equal(list.length,2);
  assert.deepEqual(list[0].rows.map(r=>r.entry),["a1","b2"]);
  assert.equal(model.group(rows,"研究","ready")[0].rows[0].entry,"b2");
  assert.equal(model.group(rows,"甲")[0].rows.length,2);
  assert.equal(model.group(rows,"local","local")[0].local,true);
  assert.equal(model.group(rows,"文档","b").length,0);
});
test("选取来源后不允许将空数组扩展为全部，拒绝重复、失效或超量目标",()=>{
  const sel=(entry,source_ids=null)=>({entry,source_ids});
  assert.equal(model.reason([sel("a1")],rows),"");
  assert.match(model.reason([sel("a1",[])],rows),/来源/);
  assert.match(model.reason([sel("a1"),sel("b2")],rows),/账号/);
  assert.match(model.reason([sel("lost")],rows),/移除/);
  assert.match(model.reason(Array.from({length:13},()=>sel("c")),rows),/12/);
});
test("标题和引用按文本显示，事件编号适合持久去重",()=>{
  const escaped=model.esc("对照 <tag> & ' \"");
  assert.equal(escaped,"对照 &lt;tag&gt; &amp; &#39; &quot;");
  assert.equal(model.label("uncertain"),"待核实");
  assert.equal(model.label("constructor"),"未确认");
  const keys=Array.from({length:20},()=>model.id());
  assert.equal(new Set(keys).size,keys.length);
  assert.ok(keys.every(k=>/^[0-9a-f]{32}$/.test(k)));
});
