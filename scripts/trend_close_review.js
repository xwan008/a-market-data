'use strict';

// Read-only closing review. The caller supplies a pinned revision, exchange
// sessions and a JSON reader. No filesystem, network or publication side effects.
const WINDOW = 10;  // Even, shared by all three sections.
const HORIZONS = [1, 3, 5];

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
    forward[n] = {samples, open, total: summarize(samples), fromOpen: summarize(open)};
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

// Judgments use only the published aggregates. null means insufficient observations.
const MIN_DAYS = 3;
const band = x => !Number.isFinite(x) ? null : x >= 5 ? 1 : x <= -5 ? -1 : 0;
const pct = x => x.toFixed(1) + '%';

function direction(values) {
  const valid = values.filter(Number.isFinite);
  if (valid.length < 2) return null;
  if (valid.filter(x => x > 0).length >= 2) return 1;
  if (valid.filter(x => x < 0).length >= 2) return -1;
  return 0;
}

function openSummary(moves, open) {
  if (open === null) return 'TOP1 开盘后样本不足';
  if (open === 0) return '从次日开盘算，TOP1 各期限涨跌无一致方向';
  const periods = HORIZONS.filter((_, i) => Math.sign(moves[i]) === open);
  return '从次日开盘算，TOP1 至第 ' + periods.join('、') + ' 日收盘的平均收益均为' + (open > 0 ? '正' : '负');
}

function marketChange(previous, recent, today) {
  const change = band(diff(recent, previous)), daily = band(diff(today, recent));
  if (change === null) return null;
  if (change < 0 && daily > 0) return '🟡 局部修复 | 近五日降温，今日上涨占比高于均值';
  if (change > 0 && daily < 0) return '🟡 单日回落 | 近五日回暖，今日上涨占比低于均值';
  if (change < 0) return '🔴 降温 | 近五日上涨占比下降';
  if (change > 0) return '🟢 回暖 | 近五日上涨占比提高';
  return '🟡 平稳 | 前后五日上涨占比接近';
}

// Relative outperformance can still mean a loss. It never upgrades the environment.
function environment(heat, follow, open) {
  if ([heat, follow, open].includes(null)) return '⚪ 右侧交易环境待观察';
  if (heat !== follow || follow !== open) return '🟡 右侧交易环境分化';
  if (open > 0) return '🟢 右侧交易环境偏强';
  if (open < 0) return '🔴 右侧交易环境偏弱';
  return '🟡 右侧交易环境中性';
}

function relative(d, base) {
  if (d === null) return null;
  if (d > 0) return '🟢 有优势 | 多数期限跑赢' + base;
  if (d < 0) return '🔴 偏弱 | 多数期限跑输' + base;
  return '🟡 持平或分化 | 相对' + base + '无一致方向';
}

// Compare adjacent sessions at report precision. Never skip an empty batch.
function dailyPair(before, after, digits = 2) {
  if (![before, after].every(Number.isFinite)) return null;
  const a = Number(before.toFixed(digits)), b = Number(after.toFixed(digits));
  return {before:a, after:b, direction:Math.sign(b - a)};
}

function boardMove(pair, isTrend) {
  if (!pair) return '暂不可比';
  const {before, after} = pair;
  if (after === 0) return isTrend ? '与其余行业持平' : '持平';
  if (before * after <= 0) {
    if (isTrend) return after > 0 ? '转为跑赢其余行业' : '转为跑输其余行业';
    return after > 0 ? '转涨' : '转跌';
  }
  const gap = isTrend ? (after > 0 ? '领先幅度' : '落后幅度') : (after > 0 ? '涨幅' : '跌幅');
  return gap + (after === before ? '不变' : Math.abs(after) > Math.abs(before) ? '扩大' : '收窄');
}

function dailyReview(market, {samples, open}) {
  const prev = market.at(-2), today = market.at(-1);
  const breadth = dailyPair(prev.advance, today.advance, 1);
  const median = dailyPair(prev.median, today.median);
  const follow = dailyPair(prev.follow, today.follow, 1);
  const trend = dailyPair(samples?.at(-2)?.trendEx, samples?.at(-1)?.trendEx);
  const top = dailyPair(open?.at(-2)?.one, open?.at(-1)?.one);
  const boards = '相比上一批，趋势榜次日表现' + boardMove(trend, true) + '，TOP1 次日盘中' + boardMove(top, false);

  const movement = (pair, up, down) => !pair ? '暂不可比'
    : pair.direction > 0 ? up : pair.direction < 0 ? down : '不变';
  const price = median?.direction && median.before * median.after <= 0
    ? (median.after > 0 ? '转正' : median.after < 0 ? '转负' : '回到零')
    : movement(median, '上升', '下降');
  const split = breadth && follow && breadth.direction * follow.direction < 0;
  const view = '主板上涨面' + movement(breadth, '扩大', '收窄') + '、涨跌幅中位数' + price +
    (split ? '，但' : '，') + '领先行业续涨率' + movement(follow, '上升', '下降');
  return ['**今日变化**　' + boards + '。', '', '**研判**　' + view + '。'];
}

function render({market, forward, halves}) {
  const [early, recent] = halves, today = market.at(-1);
  const heat = band(diff(recent.advance, 50));
  const pairs = market.slice(WINDOW / 2 + 1).filter(d => Number.isFinite(d.follow));
  const follow = pairs.length >= MIN_DAYS ? band(diff(recent.follow, 50)) : null;
  const values = (key, basis = 'total') => HORIZONS.map(n => {
    const t = forward[n][basis];
    return t[key + 'Days'] >= MIN_DAYS && Number.isFinite(t[key]) ? Number(t[key].toFixed(2)) : null;
  });
  const trend = direction(values('trendEx')), priority = direction(values('priorityEx'));
  const moves = values('one', 'fromOpen'), open = direction(moves), pick = direction(values('oneEx'));

  const verdict = environment(heat, follow, open);
  const absolute = openSummary(moves, open);
  const summary = follow === null ? '领先行业续涨样本不足。' + absolute
    : heat * follow < 0 ? '市场温度与板块持续性背离。' + absolute
    : pick > 0 && open < 0 ? '按信号日收盘算，TOP1 多数期限跑赢行业。' + absolute : absolute;

  const row = (name, text) => '| ' + name + ' | ' + (text || '⚪ 待观察 | 有效样本不足') + ' |';
  const lines = [
    '**A股趋势交易监测｜' + today.date + ' · 近 ' + WINDOW + ' 个交易日**',
    '', '**' + verdict + '**', '', ...dailyReview(market, forward[1]), '',
    '**滚动表现**　' + summary + '。', '',
    '| 监测维度 | 状态 | 核心判断 |', '|---|---|---|',
    row('市场温度', heat === null ? null : heat < 0 ? '🔴 偏冷 | 近期主板上涨面较窄'
      : heat > 0 ? '🟢 偏热 | 近期主板上涨面较广' : '🟡 中性 | 近期约半数主板个股上涨'),
    row('市场变化', marketChange(early.advance, recent.advance, today.advance)),
    row('板块持续性', follow === null ? null : follow < 0 ? '🔴 较弱 | 领先行业次日续涨较少'
      : follow > 0 ? '🟢 较强 | 领先行业次日续涨较多' : '🟡 中性 | 约半数领先行业次日续涨'),
    row('趋势榜', relative(trend, '其余行业')),
    row('新仓筛选', relative(priority, '其余确认行业')),
    row('买点榜', open === null ? null : pick > 0 && open <= 0 ? '🟡 相对有效 | TOP1 多数期限跑赢同行业'
      : relative(pick, '同行业')),
    '', '**核心依据**', ''
  ];
  const {total, fromOpen} = forward[1];
  if ([early.advance, recent.advance].every(Number.isFinite)) {
    const before = pct(early.advance), after = pct(recent.advance);
    const change = recent.advance > early.advance ? '升至' : '降至';
    lines.push('- 主板日均上涨占比' + (before === after ? '前后五日均为 ' + before
      : '从前五日的 ' + before + ' ' + change + '近五日的 ' + after) + '。');
  }
  if (total.trendDays >= MIN_DAYS && [total.keep, total.gain].every(Number.isFinite))
    lines.push('- 趋势榜次日持续确认率为 ' + pct(total.keep) + '，行业上涨率为 ' + pct(total.gain) + '。');
  const move = moves[0];
  if (move !== null) {
    const change = move === 0 ? '持平' : (move > 0 ? '上涨 ' : '下跌 ') + Math.abs(move).toFixed(2) + '%';
    lines.push('- TOP1 次日开盘至收盘平均' + change + '（' + fromOpen.oneDays + ' 批，未扣费）。');
  }
  const watch = Number.isFinite(today.follow) ? '今日领先行业续涨率为 ' + pct(today.follow) +
    (today.follow >= 50 ? '，关注能否保持在半数以上。' : '，关注能否回到半数以上。') : '关注领先行业续涨数据能否补齐。';
  lines.push('', '**后续观察**　' + watch + (open < 0 ? '同时关注 TOP1 开盘后平均收益能否转正。' : ''));
  return lines.join('\n');
}

module.exports = {WINDOW, review, render, snapshot, series, quote, batch, summarize};
