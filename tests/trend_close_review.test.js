'use strict';
// node --test tests/trend_close_review.test.js
const test = require('node:test');
const assert = require('node:assert/strict');
const {WINDOW, review, render, snapshot, series, quote} = require('../scripts/trend_close_review.js');

const approx = (x, y) => assert.ok(Math.abs(x - y) < 1e-8, x + ' != ' + y);
const dates = [14,15,16,17,18,21,22,23,24,25].map(d => '2026-12-' + d);
const historyDates = Array.from({length:19}, (_,i) => '2026-11-' + (i+10)).concat(dates);
const head = 'pinned';
const refreshes = dates.slice(1).map((d,i) => ({
  created_at:d+'T09:00:00Z', message:'data: update daily market dataset', sha:String(i)
}));
const company = sw_level3_code => ({sw_level3_code});
const index = {companies: {'000001':company('A'), '000002':company('A'), '000003':company('B')}};
const reg = i => ({status:'COMPLETE', trade_date:dates[i], previous_trade_date:dates[i-1],
  trends:[{industry_assessments:[{industry_code:'A', market_state:'趋势确认',benefit_level:'CORE'}]}]});
const hand = i => ({trade_date:dates[i], signals:[{industry_codes:['A']}]});
const buy = i => ({trade_date:dates[i], status:'COMPLETE',mode:'FORMAL',production_eligible:true,
  python_top5_by_industry:[{industry_code:'A',selected_codes:['000001','000002']}],
  top1_by_industry:[{industry_code:'A',items:[{code:'000001'}]}], eligible:[{code:'000001'}]});
const bars = growth => historyDates.map(date => ({date,prev_close:100,open:102,close:100+growth,
  high:120,low:80,volume:1}));
function read(path, ref) {
  const i = ref === head ? dates.length-1 : Number(ref);
  switch (path) {
    case 'data/health.json': return {trade_date:dates.at(-1),market_status:'closed',
      generated_at:'x',history:{history_shard_key_length:4}};
    case 'research/trend_registry.json': return reg(i);
    case 'research/trend_handoff.json': return hand(i);
    case 'research/trend_buy_formal_result.json': return buy(i);
    case 'data/research/company_industry_index.json': return index;
    case 'data/history_shards/0000.json': return {generated_at:'x',shard:'0000',
      stocks:{'000001':{history:bars(1)},'000002':{history:bars(-1)},'000003':{history:bars(2)}}};
    default: throw new Error(path);
  }
}
const opts = {dates, head, refreshes, read};
test('one pinned session per date, separate horizons, overlapping signals with a shared window', async () => {
  const out = await review(opts);
  assert.equal(out.days.length, WINDOW);
  assert.deepEqual([1,3,5].map(n => out.forward[n].total.count), [9,7,5]);
  assert.equal(out.floating.at(-1).age,0);
  assert.equal(out.floating.at(-1).one,undefined);
  assert.equal(out.floating.at(-2).age,1);
  assert.equal(out.halves[0].intradayDays,4);
  assert.equal(out.halves[1].intradayDays,4);
  assert.equal(out.market[0].follow,null);
  assert.equal(out.halves[0].amount,null);
  assert.equal(out.forward[1].total.keep,100);
  assert.equal(out.forward[1].total.priorityEx,null);
  approx(out.forward[1].total.trendEx,-2);
  approx(out.forward[1].total.all5,0);
  approx(out.forward[1].total.oneEx,1);
  approx(out.forward[1].total.rankEx,2);
  approx(out.forward[1].fromOpen.one,100*(101/102-1));
  approx(out.forward[3].total.one,100*(1.01**3-1));
  const report = render(out,'测试');
  assert.ok(!/NaN|undefined|Infinity/.test(report));
  assert.ok(report.split('\n').length <= 26);
  assert.throws(() => render(out,'多段\n说明'));
});
test('advancing one session drops the oldest signal across all horizons', async () => {
  const next = '2026-12-28';
  const shifted = [...dates.slice(1), next];
  const shiftedRead = (path, ref) => {
    const data = read(path, ref);
    const i = ref === head ? WINDOW - 1 : Number(ref);
    if (data.trade_date) data.trade_date = shifted[i];
    if (path.includes('registry')) data.previous_trade_date = dates[i];
    if (data.stocks) {
      for (const stock of Object.values(data.stocks)) {
        stock.history.push({...stock.history.at(-1), date:next});
      }
    }
    return data;
  };
  const out = await review({head, dates:shifted, read:shiftedRead,
    refreshes:refreshes.map((r,i) => ({...r,created_at:shifted[i+1]+'T09:00:00Z'}))});
  assert.deepEqual(out.market.map(x => x.date), shifted);
  for (const n of [1,3,5]) {
    const w = out.forward[n];
    assert.deepEqual(w.samples.map(r => r.date), shifted.slice(0,-n));
    assert.deepEqual(w.open.map(r => r.end), shifted.slice(n));
    assert.equal(w.total.trendDays, WINDOW-n);
    assert.equal(w.total.oneDays, WINDOW-n);
  }
});
test('empty handoff ignores stale lists, missing TOP1 keeps genuine candidates', async () => {
  const out = await review({...opts, read:(path, ref) => {
    if (ref === head && path.includes('handoff')) return {...hand(9), signals:[]};
    if (ref === head && path.includes('formal')) assert.fail('read stale buy file');
    if (path.includes('formal')) return {...read(path,ref),top1_by_industry:[],eligible:[]};
    return read(path,ref);
  }});
  assert.equal(out.forward[1].total.all5Days,9);
  assert.equal(out.forward[1].total.oneDays,0);
  assert.equal(out.forward[1].total.rankEx,null);
  assert.deepEqual(out.days.at(-1).choices,{});
});
test('never substitute a stale board, foreign stock, unclosed session or missing snapshot', async () => {
  assert.throws(() => snapshot(dates[1],reg(1),hand(1),buy(0),index), /买点榜/);
  const bad = buy(1);
  bad.python_top5_by_industry[0].selected_codes.push('000003');
  assert.throws(() => snapshot(dates[1],reg(1),hand(1),bad,index), /候选组/);
  await assert.rejects(review({...opts,refreshes:refreshes.slice(1)}),/存档/);
  await assert.rejects(review({...opts,read:() => ({...read('data/health.json',head),market_status:'open'})}),/收盘行情/);
  await assert.rejects(review({...opts,dates:dates.slice(1)}),/窗口/);
});
test('compounding uses daily adjusted reference, missing days and invalid exits do not produce zeroes', () => {
  const src = bars(1).slice(-3);
  src[2] = {...src[2],prev_close:50,close:51};
  const ds = src.map(x => x.date);
  approx(quote(series(src,ds),0,2),100*(1.01*1.02-1));
  assert.equal(quote(series([src[0],src[2]],ds),0,2),null);
  src[2].volume = 0;
  assert.equal(quote(series(src,ds),0,2),null);
});
