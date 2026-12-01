import test from 'node:test';
import assert from 'node:assert/strict';
import {selectTodayLeader} from '../src/todayLeader.js';
import {focusFixture} from './focusFixture.js';
const day='2026-10-12',status={focusSnapshot:'OK',buyHandoff:'OK',airtable:'OK'};
const buy={trade_date:'2026-10-09',source_run_id:'formal-1',items:[{code:'600001'},{code:'600002'}]};
test('rank only the current snapshot, excluding invalid or uncovered stocks',()=>{
 const snapshot=focusFixture(day,{'600001':45,'600002':39});
 snapshot.stocks.sh600001.core_gate='QUOTE_CONFLICT';
 const r=selectTodayLeader({tradeDate:day,status,portfolio:{positions:[]},buy,snapshot});
 assert.equal(r.leader.code,'600002');assert.equal(r.coveredCount,1);assert.equal(r.poolCount,2);assert.equal(r.slot,4);
});
test('deduplicate holdings and formal candidates; use exact minute nodes',()=>{
 const snapshot=focusFixture(day,{'600001':45,'600002':39});
 snapshot.stocks.sh600001.components.minute.data.points.splice(1,2);
 const r=selectTodayLeader({tradeDate:day,status,buy,snapshot,portfolio:{positions:[{code:'600001',verified:true,shares:100}]}});
 assert.equal(r.poolCount,2);assert.equal(r.leader.code,'600001');assert.equal(r.leader.inHolding,true);
 assert.equal(r.leader.inHandoff,true);assert.deepEqual(r.leader.scans.map(p=>p.slot),[1,4]);
});
test('do not reuse stale snapshot or unverified holding, or unmatched formal result',()=>{
 const snapshot=focusFixture(day,{'600001':45});
 const args={tradeDate:day,status,snapshot,buy:{...buy,source_run_id:'other'},portfolio:{positions:[{code:'600001',verified:false,shares:100}]}};
 assert.equal(selectTodayLeader(args).leader,null);
 assert.equal(selectTodayLeader({...args,buy,snapshot:{...snapshot,trade_date:'2026-10-09'}}).leader,null);
});
