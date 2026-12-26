'use strict';

// Read-only closing review. The caller supplies a pinned revision, exchange
// sessions and a JSON reader. No filesystem, network or publication side effects.
const WINDOW = 10;  // Even, shared by all three sections.
const HORIZONS = [1, 3, 5];
// #248 and #249 landed after the regular 2026-12-23 close.
const EXIT_REVISION = '2026-12-24';

function check(ok, message) {
  if (!ok) throw new Error(message);
}

function mean(values) {
  const valid = values.filter(Number.isFinite);
  return valid.length ? valid.reduce((s, n) => s + n, 0) / valid.length : null;
}

function median(values) {
  const a = values.filter(Number.isFinite).sort((a, b) => a - b);
  return a.length ? (a[(a.length - 1) >> 1] + a[a.length >> 1]) / 2 : null;
}

const diff = (a, b) => Number.isFinite(a) && Number.isFinite(b) ? a - b : null;
const rate = (a, b) => b ? 100 * a / b : null;
const avg = (rows, key) => mean(rows.map(r => r[key]));
const positive = a => rate(a.filter(x => x > 1e-8).length, a.filter(Number.isFinite).length);
const same = (a, b) => a.length === b.length && a.every(x => b.includes(x));

function snapshot(date, registry, handoff, buy, index) {
  check(registry.trade_date === date && registry.status === 'COMPLETE' &&
    handoff.trade_date === date, date + ' 趋势榜或交接未就绪');
  const industries = {};
  for (const [code, company] of Object.entries(index.companies)) {
    const id = company.sw_level3_code;
    if (id) (industries[id] ||= []).push(code);
  }
  const confirmed = new Set();
  for (const trend of registry.trends) {
    for (const a of trend.industry_assessments) {
      if (a.market_state === '趋势确认' && ['CORE', 'DIRECT'].includes(a.benefit_level))
        confirmed.add(a.industry_code);
    }
  }
  const priority = new Set(handoff.signals.flatMap(s => s.industry_codes));
  check(Object.keys(industries).length && [...confirmed].every(s => industries[s]) &&
    [...priority].every(s => confirmed.has(s)), date + ' 行业映射或交接不匹配');
  const pools = {}, choices = {};
  // Empty handoffs deliberately do not overwrite the previous formal buy file.
  if (!priority.size) check(handoff.signals.length === 0, date + ' 空行业交接异常');
  if (priority.size) {
    check(buy && buy.trade_date === date && buy.status === 'COMPLETE' &&
      buy.mode === 'FORMAL' && buy.production_eligible === true, date + ' 买点榜未正式发布');
    for (const {industry_code: s, selected_codes: codes} of buy.python_top5_by_industry) {
      check(priority.has(s) && !pools[s] && codes.length <= 5 && new Set(codes).size === codes.length &&
        codes.every(k => industries[s].includes(k)), date + ' 候选组不匹配 ' + s);
      pools[s] = codes;
    }
    check(Object.keys(pools).length === priority.size, date + ' 候选组缺失');
    for (const {industry_code: s, items} of buy.top1_by_industry) {
      if (!items.length) continue;
      const k = items[0].code;
      check(items.length === 1 && !choices[s] && pools[s]?.includes(k), date + ' TOP1 配对失败 ' + s);
      choices[s] = k;
    }
    check(same(Object.values(choices), buy.eligible.map(x => x.code)), date + ' TOP1 与正式入选不符');
  }
  return {date, previous: registry.previous_trade_date, industries, confirmed, priority, pools, choices};
}

function series(history, dates) {
  const byDate = new Map(history.map(bar => [bar.date, bar]));
  const bars = dates.map(d => byDate.get(d));
  const valid = b => b && b.open > 0 && b.high > 0 && b.low > 0 && b.close > 0 &&
    b.prev_close > 0 && b.volume > 0;
  let price = 1;
  return bars.map(b => {
    if (!b || !(b.prev_close > 0 && b.close > 0)) { price = 1; return null; }
    price *= b.close / b.prev_close;
    return {price, valid: !!valid(b), open: price * b.open / b.close,
      change: 100 * (b.close / b.prev_close - 1)};
  });
}

function quote(bars, i, j, fromOpen = false) {
  if (!bars[i]?.valid || !bars[j]?.valid || (fromOpen && !bars[i + 1]?.valid)) return null;
  for (let k = i + 1; k < j; k++) if (!bars[k]) return null;
  return 100 * (bars[j].price / (fromOpen ? bars[i + 1].open : bars[i].price) - 1);
}

function breadth(day, bars, index, yesterday) {
  const all = Object.values(day.industries).flat().map(k => bars[k]);
  const changes = all.map(a => a[index]).filter(b => b?.valid).map(b => b.change);
  const above = n => mean(all.map(a => {
    const w = a.slice(index + 1 - n, index + 1);
    if (w.length !== n || !w.every(b => b?.valid)) return null;
    return w[n - 1].price > avg(w, 'price') + 1e-10 ? 100 : 0;
  }));
  const sectors = {};
  for (const [s, members] of Object.entries(day.industries)) {
    const r = median(members.map(k => bars[k][index]).filter(b => b?.valid).map(b => b.change));
    if (r != null) sectors[s] = r;
  }
  const rank = Object.keys(sectors).sort((a,b) => sectors[b] - sectors[a] || a.localeCompare(b));
  check(changes.length && rank.length, day.date + ' 行情样本为空');
  const leaders = rank.slice(0, Math.max(1, Math.round(rank.length / 5)));
  const comparable = yesterday ? yesterday.leaders.filter(s => sectors[s] != null) : [];
  return {date: day.date, size: changes.length, advance: positive(changes), median: median(changes),
    up5: changes.filter(r => r >= 5 - 1e-8).length, down5: changes.filter(r => r <= -5 + 1e-8).length,
    ma5: above(5), ma20: above(20), sectors, leaders, sectorUp: positive(Object.values(sectors)),
    sectorMedian: median(Object.values(sectors)), follow: positive(comparable.map(s => sectors[s])),
    overlap: rate(comparable.filter(s => leaders.includes(s)).length, comparable.length)};
}

// Each date is one observation. Compare only common, observable groups within it.
function batch(days, bars, offset, i, j, fromOpen = false) {
  const day = days[i];
  const returns = k => quote(bars[k], i + offset, j + offset, fromOpen);
  const industry = {};
  for (const [s, codes] of Object.entries(day.industries)) industry[s] = median(codes.map(returns));
  const confirmed = [...day.confirmed];
  const selected = confirmed.map(s => industry[s]);
  const trend = mean(selected);
  const other = mean(Object.keys(industry).filter(s => !day.confirmed.has(s)).map(s => industry[s]));
  const priority = mean([...day.priority].map(s => industry[s]));
  const unpicked = mean(confirmed.filter(s => !day.priority.has(s)).map(s => industry[s]));
  const groups = [];
  for (const [s, codes] of Object.entries(day.pools)) {
    if (!codes.length) continue;
    const first = day.choices[s];
    const pool = mean(codes.map(returns)), base = industry[s];
    const one = first ? returns(first) : null;
    const rest = first ? mean(codes.filter(k => k !== first).map(returns)) : null;
    groups.push({s, codes, first, pool, base, one, rest, poolEx: diff(pool, base),
      oneEx: diff(one, base), rankEx: diff(one, rest)});
  }
  const paired = groups.filter(g => g.oneEx != null);
  const kept = confirmed.filter(s => days.slice(i + 1, j + 1).every(d => d.confirmed.has(s)));
  return {date: day.date, end: days[j].date, groups, trend, other, trendEx: diff(trend, other),
    priority, unpicked, priorityEx: diff(priority, unpicked), trendN: confirmed.length, kept: kept.length,
    priced: selected.filter(Number.isFinite).length, gains: selected.filter(r => r > 1e-8).length,
    all5: avg(groups, 'pool'), all5Ex: avg(groups, 'poolEx'), pool: avg(paired, 'pool'),
    one: avg(paired, 'one'), oneEx: avg(paired, 'oneEx'), rankEx: avg(paired, 'rankEx'),
    eligible: Object.keys(day.choices).length, pricedTop: paired.length};
}

function summarize(rows) {
  const out = {count: rows.length};
  for (const k of ['trend','other','trendEx','priority','priorityEx','all5','all5Ex','pool','one','oneEx','rankEx']) {
    out[k] = avg(rows, k);
    out[k + 'Days'] = rows.filter(r => r[k] != null).length;
  }
  const sum = k => rows.reduce((v, r) => v + r[k], 0);
  return {...out, keep: rate(sum('kept'), sum('trendN')), gain: rate(sum('gains'), sum('priced')),
    missing: sum('trendN') - sum('priced') + sum('eligible') - sum('pricedTop')};
}

// The first market refresh of the NEXT session retains the previous evening's
// final board (including same-day corrections). Match by content, not by title alone.
async function review({dates, head, refreshes, read, turnover = {}, revisions = {}}) {
  check(WINDOW % 2 === 0 && WINDOW > Math.max(...HORIZONS) && dates.length === WINDOW && dates.every((d, i) => !i || d > dates[i-1]), '交易日窗口错误');
  const end = dates[WINDOW - 1];
  const health = await read('data/health.json', head);
  check(health.trade_date === end && health.market_status === 'closed', '收盘行情未就绪 ' + end);
  const refs = {};
  for (const c of refreshes) {
    if (c.message.split('\n')[0] !== 'data: update daily market dataset') continue;
    const d = new Date(Date.parse(c.created_at) + 8 * 3600000).toISOString().slice(0,10);
    if (!refs[d] || c.created_at < refs[d].created_at) refs[d] = c;
  }
  const days = [], shards = new Set();
  for (const [i, date] of dates.entries()) {
    const ref = i === WINDOW - 1 ? head : revisions[date] || refs[dates[i+1]]?.sha;
    check(ref, date + ' 未定位前一晚的榜单存档');
    const get = path => read(path, ref);
    const [registry, handoff, index] = await Promise.all([
      get('research/trend_registry.json'), get('research/trend_handoff.json'),
      get('data/research/company_industry_index.json')]);
    const buy = handoff.signals.length ? await get('research/trend_buy_formal_result.json') : null;
    const day = snapshot(date, registry, handoff, buy, index);
    check(!i || day.previous === dates[i-1], date + ' 非连续交易日');
    days.push({...day, ref});
    for (const k of Object.values(day.industries).flat())
      shards.add(k.slice(0, health.history.history_shard_key_length));
  }

  const bars = {};
  let sessions;
  const pending = [...shards].sort();
  async function worker() {
    while (pending.length) {
      const prefix = pending.shift();
      const part = await read('data/history_shards/' + prefix + '.json', head);
      check(part.shard === prefix && part.generated_at === health.generated_at, '行情版本不符 ' + prefix);
      if (!sessions) {
        const all = Object.values(part.stocks).map(r => r.history).sort((a,b) => b.length - a.length);
        sessions = all[0].slice(-(WINDOW + 19)).map(b => b.date);
        check(sessions.length === WINDOW + 19 && dates.every((d,i) => sessions[i + 19] === d),
          '行情与交易日历不符');
      }
      for (const [k, row] of Object.entries(part.stocks)) bars[k] = series(row.history, sessions);
    }
  }
  await Promise.all(Array.from({length: 4}, worker));
  const market = [], forward = {}, offset = sessions.length - WINDOW;
  for (const [i, day] of days.entries()) {
    for (const k of Object.values(day.industries).flat()) check(bars[k], day.date + ' 缺少行情 ' + k);
    const amount = turnover[day.date];
    market.push({...breadth(day, bars, i + offset, market[i-1]),
      amount: Number.isFinite(amount) && amount > 0 ? amount : null});
  }
  for (const n of HORIZONS) {
    const samples = days.slice(0, -n).map((_, i) => batch(days, bars, offset, i, i+n));
    const open = days.slice(0, -n).map((_, i) => batch(days, bars, offset, i, i+n, true));
    forward[n] = {samples, open, total: summarize(samples), fromOpen: summarize(open),
      before: summarize(samples.filter(x => x.date < EXIT_REVISION)),
      after: summarize(samples.filter(x => x.date >= EXIT_REVISION))};
  }
  // Pending positions have different ages. Never average them into a fixed horizon.
  const floating = days.map((d,i) => i === WINDOW - 1 ? {date:d.date, age:0} :
    {...batch(days, bars, offset, i, WINDOW - 1), age:WINDOW - 1 - i});
  const half = WINDOW / 2;
  const halves = [0, half].map(start => {
    const span = market.slice(start, start+half), inside = span.slice(1);
    const within = forward[1].samples.slice(start, start + half - 1);
    const intraday = forward[1].open.slice(start, start + half - 1);
    const summary = {};
    for (const k of ['advance','median','ma5','ma20','sectorUp','sectorMedian','up5','down5'])
      summary[k] = avg(span,k);
    return {...summary, amount: span.every(x => x.amount != null) ? avg(span,'amount') : null,
      follow: avg(inside,'follow'), overlap: avg(inside,'overlap'), signals: summarize(within),
      intraday: avg(intraday,'one'), intradayDays: intraday.filter(x => x.one != null).length};
  });
  return {head, days, market, forward, floating, halves};
}

const num = v => Number.isFinite(v) ? (v >= 0.005 ? '+' : '') + v.toFixed(2) : '—';
const percent = v => Number.isFinite(v) ? v.toFixed(1) + '%' : '—';
const pair = (a,b) => num(a) + ' / ' + num(b);
const md = row => '| ' + row.join(' | ') + ' |';

// The only editorial text is a short interpretation supplied by the caller.
function render({days, market, forward, floating, halves}, conclusion) {
  check(conclusion && conclusion.length <= 60 && !/[\r\n]/.test(conclusion), '结论限一行 60 字');
  const today = market[WINDOW - 1], day = days[WINDOW - 1];
  const series = [...halves, today], windows = HORIZONS.map(n => forward[n]);
  const row = (name, f) => md([name, ...series.map(f)]);
  const signal = (name, f) => md([name, ...windows.map(w => f(w.total, w))]);
  const lines = [
    '**A股盘后复盘｜' + today.date + ' · 近 ' + WINDOW + ' 个交易日**',
    '', '**' + conclusion + '**', '',
    md(['市场','前 ' + WINDOW/2 + ' 日','后 ' + WINDOW/2 + ' 日','今日']), '|---|---:|---:|---:|',
    row('主板上涨 / 日中位', x => percent(x.advance) + ' / ' + num(x.median) + '%'),
    row('站上 5 / 20 日线', x => percent(x.ma5) + ' / ' + percent(x.ma20)),
    row('行业上涨 / 领先组续涨', x => percent(x.sectorUp) + ' / ' + percent(x.follow)),
    row('沪深成交（亿）', x => x.amount == null ? '—' : Math.round(x.amount)),
    '', md(['收益 % / 超额百分点', ...HORIZONS.map(n => n + ' 日')]), '|---|---:|---:|---:|',
    signal('趋势榜 / 对其余行业', t => pair(t.trend,t.trendEx)),
    signal('持续确认 / 上涨', t => percent(t.keep) + ' / ' + percent(t.gain)),
    signal('新仓 / 对其余确认', t => pair(t.priority,t.priorityEx)),
    signal('TOP5 / 对行业', t => pair(t.all5,t.all5Ex)),
    signal('TOP1 / 对行业', t => pair(t.one,t.oneEx)),
    signal('TOP1 对其余候选', t => num(t.rankEx)),
    signal('TOP1 次日开盘起', (_,w) => num(w.fromOpen.one)),
    signal('有效批次（趋势 / TOP1）', t => t.trendDays + ' / ' + t.oneDays)
  ];
  if (days[0].date < EXIT_REVISION && today.date >= EXIT_REVISION) {
    const compare = part => num(part.trendEx) + '（' + part.trendExDays + '）';
    lines.push(signal('退出修订前 → 后超额（批）', (_,w) => compare(w.before) + ' → ' + compare(w.after)));
  }
  const latest = floating.slice(0,-1).reverse().find(r => r.age < HORIZONS[HORIZONS.length - 1] && r.one != null);
  const open = latest && forward[1].open.find(r => r.date === latest.date);
  lines.push('', '今日确认 ' + day.confirmed.size + '、新仓 ' + day.priority.size +
    '、TOP1 ' + Object.keys(day.choices).length + '。' +
    (latest ? latest.date.slice(5) + ' 批 TOP1 截至今日 ' + num(latest.one) + '%（' + latest.age + ' 日）' +
      (latest.age === 1 && open.one != null ? '，开盘后 ' + num(open.one) + '%' : '') + '。' : ''));
  const notes = [];
  if (days[0].date < EXIT_REVISION && today.date >= EXIT_REVISION)
    notes.push(EXIT_REVISION.slice(5) + ' 起按新规信号分组，混合窗口不评价修复成效');
  if (series.some(x => x.amount == null)) notes.push('成交额有缺口');
  if (windows.some(w => w.total.missing || w.fromOpen.missing)) notes.push('部分报价不可用，已按项剔除');
  if (windows.some(w => w.total.trendExDays < w.total.trendDays ||
      w.total.priorityExDays < w.total.priorityDays || w.total.rankExDays < w.total.oneDays))
    notes.push('缺对照的批次只计绝对表现');
  lines.push('信号收盘起算，开盘另列，未扣费。' + (notes.length ? notes.join('。') + '。' : ''));
  return lines.join('\n');
}

module.exports = {WINDOW, EXIT_REVISION, review, render, snapshot, series, quote, batch, summarize};
