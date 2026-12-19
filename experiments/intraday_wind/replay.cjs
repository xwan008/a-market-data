// Offline timing study. No network, portfolio or publication access.
'use strict';

function ms(iso) {
  if (!/(Z|[+-]\d\d:\d\d)$/.test(iso) || !Number.isFinite(Date.parse(iso)))
    throw Error('Missing or ambiguous timestamp');
  return Date.parse(iso);
}

function replay(entries, read, runs = null) {
  const seen = new Set();
  return entries.map(entry => {
    const { snapshot: s, blob } = read(entry);
    const slot = ms(s.slot), verified = ms(entry.verified);
    if (blob !== entry.blob || s.run_id !== entry.run_id || seen.has(slot))
      throw Error('Unmatched publication or repeated slot');
    seen.add(slot);
    const start = ms(s.started_at), finish = ms(s.finished_at);
    if (!(slot <= start && start <= finish && finish <= verified))
      throw Error('Unexpected collection order');
    const core = Object.values(s.stocks).filter(row => row.core_gate === 'CORE_VALID');
    if (core.length !== s.live_core_valid_count) throw Error('Core count mismatch');
    const times = core.map(({ components }) => {
      const live = [components.tencent_quote, components.sina_quote]
        .find(q => q?.data?.quality === 'LIVE');
      const stamp = ms(live?.data?.quote_at);
      if (stamp > verified) throw Error('Quote after readback');
      return stamp;
    });
    const age = end => times.length ? (end - Math.min(...times)) / 1000 : null;
    const row = {
      slot: s.slot.slice(0, 16), core: core.length,
      collect_s: (finish - start) / 1000, slot_to_verified_s: (verified - slot) / 1000,
      oldest_at_verified_s: age(verified)
    };
    if (runs !== null) {
      const matches = runs.filter(r => ms(r.scheduled_for) === slot);
      row.status = matches.length === 1 ? matches[0].recorded_status : 'missing_or_ambiguous';
      if (row.status === 'completed') {
        const began = ms(matches[0].started_at), end = ms(matches[0].completed_at);
        if (end < Math.max(began, verified)) throw Error('Check task pairing');
        row.start_offset_s = (began - slot) / 1000;
        row.verified_to_end_s = (end - verified) / 1000;
        row.oldest_at_end_s = age(end);
        row.newest_at_end_s = times.length ? (end - Math.max(...times)) / 1000 : null;
        // Sensitivity only: assume zero-cost fresh data when both sides are ready.
        row.ideal_ready_age_s = times.length ? (end - Math.max(began, verified)) / 1000 : null;
      }
    }
    return row;
  });
}

function summarize(rows) {
  const out = {};
  for (const key of new Set(rows.flatMap(Object.keys).filter(k => k.endsWith('_s')))) {
    const xs = rows.map(row => row[key]).filter(Number.isFinite).sort((a,b) => a-b);
    const n = xs.length;
    if (n) out[key] = { n, median: (xs[(n-1)>>1]+xs[n>>1])/2,
      min: xs[0], max: xs[n-1], over300: xs.filter(x => x > 300).length };
  }
  return out;
}

// Experimental only. Inputs must be normalized upstream; never generate an action.
// changes are explicit observations against the original conditions, not inferred here.
function preview(original, check, asOf) {
  if (original.firstReadPass !== true || original.core !== 'CORE_VALID') return 'BLOCKED_ORIGINAL';
  if (!check || !original.symbol || check.symbol !== original.symbol ||
      !original.slot || original.slot !== check.slot || check.live !== true ||
      !Number.isFinite(check.price) || check.price <= 0) return 'UNVERIFIED';
  const day = t => new Date(t + 8 * 3600000).toISOString().slice(0, 10);
  let now, quote, received, previous, slot;
  try {
    [now, quote, received, previous, slot] =
      [asOf, check.quoteAt, check.receivedAt, original.quoteAt, original.slot].map(ms);
  } catch { return 'UNVERIFIED'; }
  if (day(slot) !== day(now) || day(quote) !== day(slot) || day(previous) !== day(slot) ||
      quote <= previous || quote > received || received > now || now - quote > 60000)
    return 'UNVERIFIED';
  if (check.conditionsChanged === true) return 'REASSESS';
  return check.conditionsChanged === false ? 'PRICE_CHECK_ONLY' : 'UNVERIFIED';
}

module.exports = { replay, summarize, preview };
if (require.main === module) {
  const { execFileSync } = require('node:child_process');
  const git = (...args) => execFileSync('git', args, {
    cwd: __dirname, encoding: 'utf8', maxBuffer: 16 * 1024 * 1024
  });
  const runs = process.argv.includes('--runs') ? JSON.parse(require('node:fs').readFileSync(0,'utf8')) : null;
  const rows = replay(require('./window.json'), ({ commit }) => {
    if (!/^[0-9a-f]{40}$/.test(commit)) throw Error('Bad commit id');
    const path = commit + ':research/intraday_focus_snapshot.json';
    return { blob: git('rev-parse', path).trim(), snapshot: JSON.parse(git('show', path)) };
  }, runs);
  console.table(rows);
  console.table(summarize(rows));
}
