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
  const report = render(out);
  assert.doesNotMatch(report,/NaN|undefined|Infinity|盘后复盘|成交额|有效批次|收益 %/);
  assert.equal(report.split('\n').filter(line => line.startsWith('|')).length, 8);
  assert.equal(report.split('\n').filter(line => line.startsWith('- ')).length, 3);
  assert.match(report, /新仓筛选 \| ⚪ 待观察/);
  assert.match(report, /买点榜 \| 🟢 有优势/);
  assert.match(report, /第 3、5 日收盘的平均收益均为正/);
  assert.match(report, /开盘至收盘平均下跌/);
  assert.equal(render(out), report);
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
  assert.match(render(out), /右侧交易环境待观察/);
  assert.match(render(out), /买点榜 \| ⚪ 待观察/);
  assert.doesNotMatch(render(out), /开盘至收盘平均|转正|NaN|null%/);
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

// Build only the aggregates consumed by render. The review fixtures above exercise real batches.
function sample({early=42.3, recent=27.6, today=38.8, follow=26.5, open=[-0.61,-0.41,-0.83]} = {}) {
  const market = dates.map(date => ({date, follow, advance:today}));
  const forward = {};
  for (const [i,n] of [1,3,5].entries()) {
    const count = WINDOW - n;
    forward[n] = {
      total:{keep:76, gain:28, trendDays:count, trendExDays:count, trendEx:[-0.004,-0.57,-0.26][i],
        priorityExDays:count, priorityEx:1, oneExDays:count, oneEx:1, one:0.55},
      fromOpen:{oneDays:count, one:open[i]}
    };
  }
  return {market, halves:[{advance:early}, {advance:recent, follow}], forward};
}

test('a daily rebound and relative wins do not mask weak prices after the open', () => {
  const out = sample();
  out.market.at(-1).follow = 51.5;
  const report = render(out);
  assert.match(report, /^\*\*A股趋势交易监测/);
  assert.match(report, /🔴 右侧交易环境偏弱/);
  assert.match(report, /市场温度 \| 🔴 偏冷/);
  assert.match(report, /市场变化 \| 🟡 局部修复/);
  assert.match(report, /板块持续性 \| 🔴 较弱/);
  assert.match(report, /趋势榜 \| 🔴 偏弱/);
  assert.match(report, /新仓筛选 \| 🟢 有优势/);
  assert.match(report, /买点榜 \| 🟡 相对有效/);
  assert.match(report, /76.0%.*28.0%/);
  assert.match(report, /开盘至收盘平均下跌 0.61%/);
  assert.match(report, /后续观察.*51.5%/);
  assert.doesNotMatch(report, /0.55%|-0.00/);
});

test('inclusive breadth and continuation thresholds, direction disagreements and flat returns', () => {
  for (const [recent,follow,open,expected] of [
    [45,45,[-1,-1,80],'偏弱'], [55,55,[1,1,-80],'偏强'],
    [50,50,[0,-0.004,0.004],'中性'], [55,45,[1,1,1],'分化'],
    [45,45,[1,1,1],'分化'], [55,55,[-1,-1,-1],'分化'], [45.1,45,[-1,-1,-1],'分化'],
    [55,54.9,[1,1,1],'分化'], [45,null,[1,1,1],'待观察']
  ]) assert.ok(render(sample({recent,follow,open})).includes('右侧交易环境' + expected));
  const strong = sample({recent:55,follow:55,open:[1,1,1]});
  assert.match(render(strong), /买点榜 \| 🟢 有优势/);
  for (const w of Object.values(strong.forward)) w.total.oneEx = -1;
  assert.match(render(strong), /右侧交易环境偏强/);
  assert.match(render(strong), /买点榜 \| 🔴 偏弱/);
});

test('market changes compare half windows and only flag a material daily reversal', () => {
  for (const [recent,today,label] of [[45,50,'局部修复'],[45,49.9,'降温'],[55,50,'单日回落'],
    [55,50.1,'回暖'],[54.9,20,'平稳'],[45.1,80,'平稳']]) {
    const report = render(sample({early:50,recent,today}));
    assert.ok(report.split('\n').find(line => line.startsWith('| 市场变化')).includes(label));
  }
});

test('require enough matched dates per metric and two horizons, never substitute another sample', () => {
  const out = sample({open:[-0.001,1,-1]});
  const {1:a,3:b,5:c} = out.forward;
  a.total.trendEx = 0.004;
  b.total.trendEx = 1;
  c.total.trendEx = -1;
  b.total.priorityExDays = 2;
  c.total.priorityExDays = 0;
  b.fromOpen.oneDays = 2;
  c.fromOpen.oneDays = 2;
  assert.match(render(out), /趋势榜 \| 🟡 持平或分化/);
  assert.match(render(out), /新仓筛选 \| ⚪ 待观察/);
  assert.match(render(out), /右侧交易环境待观察/);
  assert.match(render(out), /平均持平/);
  b.total.priorityExDays = 3;
  b.fromOpen.oneDays = 3;
  assert.match(render(out), /新仓筛选 \| 🟢 有优势/);
  assert.match(render(out), /右侧交易环境分化/);
  out.market.at(-1).follow = null;
  assert.match(render(out), /板块持续性 \| 🔴 较弱/);
  out.market.at(-2).follow = null;
  assert.match(render(out), /板块持续性 \| ⚪ 待观察/);
  assert.match(render(out), /右侧交易环境待观察/);
});

test('empty lists over the entire window still yield a market reading without inventing trades', async () => {
  const out = await review({...opts, read:(path, ref) => {
    if (path.includes('formal')) assert.fail('read stale buy file');
    const data = read(path,ref);
    if (path.includes('registry')) data.trends = [];
    if (path.includes('handoff')) data.signals = [];
    return data;
  }});
  const report = render(out);
  assert.match(report, /市场温度 \| 🟢 偏热/);
  for (const name of ['趋势榜','新仓筛选','买点榜']) assert.ok(report.includes(name + ' | ⚪ 待观察'));
  assert.match(report, /右侧交易环境待观察/);
  assert.doesNotMatch(report, /持续确认率|开盘至收盘平均|NaN|null%|undefined/);
});

test('Dec 29 divergence fits two sentences without extra figures or a rating change', () => {
  const out = sample({early:40.3, recent:34.1, today:56.55, follow:26.5, open:[-0.29,1.62,-2.52]});
  Object.assign(out.market.at(-2), {advance:38.76, median:-0.38, follow:51.52});
  Object.assign(out.market.at(-1), {median:0.33, follow:33.33});
  const baseline = render(out);
  out.forward[1].samples = [{trendEx:0.92}, {trendEx:-0.10}];
  out.forward[1].open = [{one:0.50}, {one:6.97}];
  const report = render(out);
  const daily = report.split('\n').filter(line => /^\*\*(今日变化|研判)\*\*/.test(line));
  assert.deepEqual(daily, [
    '**今日变化**　相比上一批，趋势榜次日表现转为跑输其余行业，TOP1 次日盘中涨幅扩大。',
    '**研判**　主板上涨面扩大、涨跌幅中位数转正，但领先行业续涨率下降。'
  ]);
  assert.doesNotMatch(daily.join('').replace('TOP1',''), /\d|%/);
  assert.match(report, /右侧交易环境偏弱[\s\S]*今日变化[\s\S]*研判[\s\S]*滚动表现/);
  assert.equal(report.slice(report.indexOf('**滚动表现')), baseline.slice(baseline.indexOf('**滚动表现')));
});

test('daily boards use consecutive next-day closes and opens, ignoring the new evening list', async () => {
  const out = await review({...opts, read:(path, ref) => {
    if (path.includes('handoff') && ref === head) return {...hand(9), signals:[]};
    const data = read(path, ref);
    if (data.stocks) {
      // TOP1 rises from the prior close on both days, but only today from the open.
      data.stocks['000001'].history.at(-1).open = 99;
      data.stocks['000003'].history.at(-1).close = 99;
    }
    return data;
  }});
  assert.match(render(out), /相比上一批，趋势榜次日表现转为跑赢其余行业，TOP1 次日盘中转涨/);
  assert.match(render(out), /主板上涨面收窄、涨跌幅中位数转负，领先行业续涨率下降/);
});

test('empty batches on either side never fall back to earlier signals or change the other metric', async () => {
  for (const missing of ['7','8']) {
    const out = await review({...opts, read:(path, ref) => {
      if (path.includes('handoff') && ref === missing) return {...hand(Number(ref)), signals:[]};
      return read(path, ref);
    }});
    assert.match(render(out), /相比上一批，趋势榜次日表现落后幅度不变，TOP1 次日盘中暂不可比/);
    out.forward[1].samples.at(-1).trendEx = null;
    out.market.at(-2).follow = null;
    assert.match(render(out), /相比上一批，趋势榜次日表现暂不可比/);
    assert.match(render(out), /领先行业续涨率暂不可比/);
  }
});

test('narrower losses stay losses, tiny differences stay flat and sign flips are explicit', () => {
  const out = sample();
  const day = out.forward[1];
  day.samples = [{trendEx:-2}, {trendEx:-1}];
  day.open = [{one:-3}, {one:-0.5}];
  Object.assign(out.market.at(-2), {advance:38.81, median:0.004, follow:26.49});
  out.market.at(-1).median = -0.004;
  assert.match(render(out), /落后幅度收窄，TOP1 次日盘中跌幅收窄/);
  assert.match(render(out), /主板上涨面不变、涨跌幅中位数不变，领先行业续涨率不变/);
  day.samples[1].trendEx = -0.004;
  day.open[1].one = 0.004;
  assert.match(render(out), /与其余行业持平，TOP1 次日盘中持平/);
  day.open = [{one:1}, {one:-1}];
  assert.match(render(out), /TOP1 次日盘中转跌/);
});
