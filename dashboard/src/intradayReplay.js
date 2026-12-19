// Offline projection only. Never join a round to today's watchlist or positions.
function readQuote(frame,symbol,day) {
  const stock=frame?.stocks?.[symbol];
  if(frame?.trade_date!==day || stock?.core_gate!=='CORE_VALID')return null;
  const q=['tencent_quote','sina_quote'].map(k=>stock.components?.[k]?.data).find(x=>x?.quality==='LIVE');
  if(!q || q.symbol!==symbol || typeof q.source!=='string' || !q.source ||
     !Number.isFinite(q.price) || q.price<=0 || !Number.isFinite(q.change_pct) ||
     !Number.isFinite(q.prev_close) || q.prev_close<=0)return null;
  const stamp=t=>typeof t==='string'&&t.startsWith(day+'T')&&t.endsWith('+08:00')?Date.parse(t):NaN;
  const at=stamp(q.quote_at),received=stamp(q.received_at),end=stamp(frame.finished_at);
  if(!(at<=received && received<=end && end-at<=60000))return null;
  return {price:q.price,source:q.source,scan_at:q.quote_at,change:q.change_pct,prev:q.prev_close};
}

export function readReplay(record) {
  const {mode,round_id,before,after}=record??{};
  const day=before?.trade_date;
  if(mode!=='RESEARCH_ONLY'||typeof round_id!=='string'||!round_id||
     !/^\d{4}-\d{2}-\d{2}$/.test(day)||!before.stocks ||
     (after && after.trade_date!==day))throw Error('INVALID_ROUND');
  const rows=Object.keys(before.stocks).filter(s=>/^(sh|sz)\d{6}$/.test(s)).map(symbol=>{
    const first=readQuote(before,symbol,day),last=readQuote(after,symbol,day);
    const comparable=Boolean(first && last && first.source===last.source &&
      Math.abs(first.prev-last.prev)<=.005 && Date.parse(first.scan_at)<Date.parse(last.scan_at));
    const stock=before.stocks[symbol];
    const daily=stock?.components?.daily?.data;
    const bars=first && daily?.adjustment==='qfq' && Array.isArray(daily.bars)
      ?daily.bars.filter(b=>typeof b?.date==='string'&&b.date<day).slice(-5):[];
    const board=after?.related_boards?.[symbol];
    const proxy=last && ['ok','PROXY_ONLY'].includes(board?.status) && board.data?.quality==='LIVE'
      && typeof board.data.name==='string' && Number.isFinite(board.data.change_pct_candidate)
      ?{name:board.data.name,change:board.data.change_pct_candidate}:null;
    return {symbol,first,last,comparable,bars,proxy};
  });
  if(!rows.length)throw Error('EMPTY_ROUND');
  const paired=rows.filter(row=>row.comparable).sort((a,b)=>b.last.change-a.last.change||a.symbol.localeCompare(b.symbol));
  return {day,rows,leader:paired[0]??null,pairedCount:paired.length};
}
