'use strict';
const { probe } = require('./wind.cjs');
const { preview, replay, summarize } = require('./replay.cjs');

async function test() {
  let count = 0;
  function ok(value) {
    if (!value) throw Error('Failed check ' + (count+1));
    count++;
  }
  async function rejects(fn, code) {
    try { await fn(); } catch (e) { ok(e.message === code); return; }
    throw Error('Expected rejection ' + code);
  }
  const slot = '2026-12-18T09:37:00+08:00';
  const t = s => new Date(Date.parse(slot) + s * 1000).toISOString();
  const original = { symbol: '600519.SH', slot, core: 'CORE_VALID', firstReadPass: true, quoteAt: t(80) };
  const q = { symbol: original.symbol, slot, price: 10, live: true, quoteAt: t(480),
    receivedAt: t(485), conditionsChanged: false };
  ok(preview(original,q,t(540)) === 'PRICE_CHECK_ONLY');
  ok(preview(original,q,t(541)) === 'UNVERIFIED');
  ok(preview(original,{...q,conditionsChanged:true},t(500)) === 'REASSESS');
  for (const change of [{quoteAt:t(80)}, {quoteAt:t(490)}, {slot:t(1)}, {symbol:'other'},
    {quoteAt:null}, {live:false}, {conditionsChanged:null}, {receivedAt:t(501)}])
    ok(preview(original,{...q,...change},t(500)) === 'UNVERIFIED');
  for (const change of [{core:'MINUTE_UNAVAILABLE'},{firstReadPass:false}])
    ok(preview({...original,...change},q,t(500)) === 'BLOCKED_ORIGINAL');

  const entry = { run_id:'x', blob:'b', verified:t(100) };
  const snapshot = { slot, run_id:'x', started_at:t(70), finished_at:t(98), stocks:{},
    live_core_valid_count:0 };
  const read = () => ({snapshot,blob:'b'});
  ok(replay([entry],read)[0].oldest_at_verified_s === null);
  snapshot.stocks.a = {core_gate:'CORE_VALID',components:{sina_quote:{data:{quality:'LIVE',quote_at:t(75)}}}};
  snapshot.live_core_valid_count = 1;
  const run = { scheduled_for:t(0), started_at:t(-40), completed_at:t(410), recorded_status:'completed' };
  const [row] = replay([entry],read,[run]);
  ok(row.start_offset_s === -40 && row.oldest_at_end_s === 335 && row.ideal_ready_age_s === 310);
  ok(summarize([row]).newest_at_end_s.over300 === 1);
  ok(replay([entry],read,[run,run])[0].status === 'missing_or_ambiguous');
  ok(replay([entry],read,[])[0].status === 'missing_or_ambiguous');
  await rejects(() => replay([{...entry,blob:'z'}],read), 'Unmatched publication or repeated slot');

  let calls = 0;
  const tool = { name:'dummy', annotations:{readOnlyHint:true},
    inputSchema:{properties:{question:{type:'string'}},required:['question']} };
  const send = async (url, options) => {
    const req = JSON.parse(options.body);
    if (options.redirect !== 'error' || !url.startsWith('https://mcp.windalice.com/'))
      throw Error('Unexpected transport');
    const headers = {get:k => k==='content-type' ? 'application/json' : 'mock-session'};
    if (req.method !== 'initialize' && options.headers['Mcp-Session-Id'] !== 'mock-session')
      throw Error('Missing session');
    if (req.method === 'notifications/initialized') return {ok:true, headers};
    if (req.method === 'tools/call') {
      calls++;
      if (!req.params.arguments.question.includes('600519.SH')) throw Error('Unexpected question');
      const data = JSON.stringify({id:req.id,jsonrpc:'2.0',result:{structuredContent:{sample:true}}});
      const frame = ': heartbeat\r\n\r\ndata: ' + data + '\r\n\r\n';
      const body = [frame.slice(0,24),frame.slice(24)].map(s => Uint8Array.from(s, c => c.charCodeAt(0)));
      return {ok:true,headers:{get:()=> 'text/event-stream'},body};
    }
    const result = req.method === 'initialize' ? {protocolVersion:'2025-06-18',capabilities:{tools:{}}}
      : req.params.cursor ? {tools:[tool]} : {tools:[],nextCursor:'page2'};
    return {ok:true,headers,json:async()=>({id:req.id,jsonrpc:'2.0',result})};
  };
  const pick = ['dummy','question'];
  ok((await probe('mock',null,send)).length === 1 && calls === 0);
  ok((await probe('mock',pick,send)).data.sample && calls === 1);
  tool.annotations.readOnlyHint = false;
  await rejects(() => probe('mock',pick,send),'REVIEW_TOOL_SCHEMA');
  await rejects(() => probe('mock',null,async()=>({ok:false,status:401})),'HTTP_401');
  await rejects(() => probe('',null,send),'TOKEN_REQUIRED');
  ok(calls === 1);
  return count;
}
module.exports = test;
if (require.main === module) test().then(n => console.log(n + ' checks passed')).catch(e => {
  console.error(e.message);
  process.exitCode = 1;
});
