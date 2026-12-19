import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {readReplay} from '../src/intradayReplay.js';

function frame(minute,price){
 const trade_date='2026-12-18',time=trade_date+'T09:'+minute+':10+08:00';
 const quote={symbol:'sh600001',source:'tencent',quote_at:time,received_at:time,
   price,prev_close:10,change_pct:price*10-100,quality:'LIVE'};
 return {trade_date,finished_at:time,stocks:{sh600001:{
   core_gate:'CORE_VALID',components:{tencent_quote:{data:quote}}
 }}};
}
function record(){
 return {mode:'RESEARCH_ONLY',round_id:'round',before:frame(37,10),after:frame(44,10.3)};
}
test('原始记录只在复盘组件内读取，不上传、不持久化、不接收持仓',()=>{
 const replay=readFileSync(new URL('../src/components/IntradayReplay.jsx',import.meta.url),'utf8');
 assert.match(replay,/readReplay\(JSON.parse\(await file.text\(\)\)\)/);
 assert.doesNotMatch(replay,/fetch\(|localStorage|sessionStorage|portfolio|riskPlan/);
 assert.match(replay,/preserveAspectRatio="xMidYMid meet"/);
});
test('复盘按同一标的匹配两次实际报价，排除后加标的',()=>{
 const x=record();
 x.after.stocks.sh600002=x.after.stocks.sh600001;
 const r=readReplay(x);
 assert.equal(r.rows.length,1);
 assert.equal(r.leader.symbol,'sh600001');
 assert.equal(r.rows[0].first.price,10);
 assert.equal(r.rows[0].last.price,10.3);
 assert.equal(r.pairedCount,1);
 assert.equal(r.rows[0].last.scan_at,x.after.finished_at);
});
test('未复核或初判失败可回看单端事实，不产生可比价格或名次',()=>{
 for(const mutate of [
  x=>delete x.after,
  x=>x.before.stocks.sh600001.core_gate='QUOTE_CONFLICT',
  x=>x.after.stocks.sh600001.components.tencent_quote.data.quality='STALE',
  x=>x.after.stocks.sh600001.components.tencent_quote.data.symbol='sh600002',
  x=>x.after.finished_at='2026-12-18T09:48:00+08:00'
 ]){
  const x=record();mutate(x);
  const r=readReplay(x);
  assert.equal(r.leader,null);
  assert.equal(r.pairedCount,0);
  assert.equal(r.rows[0].comparable,false);
 }
});
test('同一报价时间、换源、昨收变化不能作可比复核',()=>{
 for(const patch of [{source:'sina'},{prev_close:9.8},{quote_at:'2026-12-18T09:37:10+08:00'}]){
  const x=record();
  Object.assign(x.after.stocks.sh600001.components.tencent_quote.data,patch);
  if(patch.quote_at)x.after.finished_at=x.after.stocks.sh600001.components.tencent_quote.data.received_at=patch.quote_at;
  assert.equal(readReplay(x).pairedCount,0);
 }
});
test('拒绝跨日拼接和非本轮记录',()=>{
 const x=record();
 x.after.trade_date='2026-12-21';
 assert.throws(()=>readReplay(x),/INVALID_ROUND/);
 assert.throws(()=>readReplay(x.before),/INVALID_ROUND/);
});
test('趋势回测比较基准明确限于沪深主板等权样本',()=>{
 const source=readFileSync(new URL('../src/components/TrendValidation.jsx',import.meta.url),'utf8');
 assert.match(source,/平均超额收益 · 相对沪深主板等权基准/);
 assert.match(source,/<small>沪深主板等权基准<\/small>/);
 assert.doesNotMatch(source,/相对全市场等权基准|<small>全市场基准<\/small>/);
});
