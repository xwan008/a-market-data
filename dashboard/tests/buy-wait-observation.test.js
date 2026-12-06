import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {buyWaitObservation} from '../src/model.js';
const fixture=JSON.parse(readFileSync(new URL('./fixtures/buy-wait-20261203.json',import.meta.url),'utf8'));

const {buy,sha,snapshots,expected}=fixture;
const get=(s,item=buy.items[0],hash=sha,b=buy,day=s.trade_date)=>buyWaitObservation(b,item,s,day,hash);
const last=snapshots.at(-1);
test('archived 4 slots, 16 actual stock snapshots',()=>{
 for(const s of snapshots)for(const i of buy.items){
  const p=get(s,i),e=expected.find(x=>x.slot===s.slot&&x.code===i.code);
  assert.equal(p.matched,true);assert.equal(p.quote.price,e.price);assert.equal(p.scenarios.length,e.scenarios.length);
  for(const [n,a] of p.scenarios.entries()){const x=e.scenarios[n];assert.deepEqual(a.zone,[x.lo,x.hi]);assert.equal(a.position,x.position);}
 }
});
test('last slot observed minute events, not orders',()=>{
 const sc=(code,index)=>get(last,buy.items.find(i=>i.code===code)).scenarios[index];
 assert.equal(sc('002409',0).touch,'MINUTE_IN');
 assert.equal(sc('601869',1).touch,'MINUTE_IN');
 assert.equal(sc('002916',0).touch,'MINUTE_CROSS');
 assert.equal(sc('600584',0).touch,'MINUTE_CROSS');
 assert.ok(buy.items.every(i=>i.status==='WAIT'&&i.entry_zone===null));
});
test('reject mismatched day, SHA, scope, formal blob, run and non-formal snapshot',()=>{
 assert.equal(get(last,buy.items[0],'0'.repeat(40)).quote,null);
 assert.equal(get(last,buy.items[0],sha,buy,'2026-12-04').quote,null);
 for(const [key,value] of [['scope_status','NO_ELIGIBLE_TREND'],['run_id','other'],['formal_result_blob_sha','other'],['symbols',[]]])assert.equal(get({...last,baseline:{...last.baseline,data:{...last.baseline.data,[key]:value}}}).quote,null);
 assert.equal(get({...last,mode:'SHADOW'}).quote,null);
 assert.equal(get({...last,schema_version:2}).quote,null);
 assert.equal(get(last,buy.items[0],sha,{...buy,status:'INCOMPLETE'}).quote,null);
 assert.equal(get(last,buy.items[0],sha,{...buy,items:{}}).quote,null);
});
test('future-minute evidence is rejected, valid price position stays available',()=>{
 const s=JSON.parse(JSON.stringify(last)),sym='sz002409';
 s.stocks[sym].components.minute.data.received_at='2026-12-03T15:01:00+08:00';
 const p=get(s);assert.ok(p.quote);assert.ok(!['MINUTE_IN','MINUTE_CROSS'].includes(p.scenarios[0].touch));
});
test('risk subset is presentation only and malformed subsets are ignored',()=>{
 const b=JSON.parse(JSON.stringify(buy)),s=b.items[0].watch_reference.research_scenarios[0];
 s.hypothetical_risk_feasible_zone=[93.867,94.807];
 let p=get(last,b.items[0],sha,b);
 assert.deepEqual(p.scenarios[0].riskWindow,[93.867,94.807]);
 assert.equal(b.items[0].status,'WAIT');assert.equal(b.items[0].entry_zone,null);
 s.hypothetical_risk_feasible_zone=[90,100];p=get(last,b.items[0],sha,b);assert.equal(p.scenarios[0].riskWindow,null);
});
test('NO_SETUP and invalid verified modes cannot invent price',()=>{
 const b=JSON.parse(JSON.stringify(buy));b.items[0].watch_reference.research_scenarios=[{verification:'NO_SETUP',mode:'NO_SETUP',not_buy_order:true},{verification:'VERIFIED',mode:'NO_SETUP',anchor_price:90,not_buy_order:true}];assert.deepEqual(get(last,b.items[0],sha,b).scenarios,[]);
});
