import {focusSnapshotValid,focusQuote,focusNodePrices,focusBoard} from './model.js';

// Rank only current published, covered holdings and formal candidates; never mix earlier snapshots.
export function selectTodayLeader({snapshot,buy,portfolio,status,tradeDate}={}){
 const empty={leader:null,poolCount:0,coveredCount:0,slot:null};
 if(!/^\d{4}-\d{2}-\d{2}$/.test(String(tradeDate||'')))return empty;
 const pool=new Map();
 const join=(item,type)=>{
  const code=String(item?.code||'').trim();if(!/^\d{6}$/.test(code))return;
  const prev=pool.get(code)||{code,name:code,trendName:'',inHolding:false,inHandoff:false};
  if(type==='holding'){prev.inHolding=true;prev.name=item.name||prev.name}
  else {prev.inHandoff=true;prev.name=item.company_name||prev.name;prev.trendName=item.trend_name||prev.trendName}
  pool.set(code,prev);
 };
 if(status?.airtable==='OK')for(const p of (Array.isArray(portfolio?.positions)?portfolio.positions:[]))
  if(p?.verified===true&&Number.isInteger(p.shares)&&p.shares>0)join(p,'holding');
 if(status?.buyHandoff==='OK'&&buy?.trade_date===snapshot?.expected_baseline_date&&
    buy?.source_run_id===snapshot?.baseline?.data?.run_id&&snapshot?.baseline?.status==='ok')
  for(const p of (Array.isArray(buy?.items)?buy.items:[]))join(p,'handoff');
 if(status?.focusSnapshot!=='OK'||!focusSnapshotValid(snapshot,tradeDate))return {...empty,poolCount:pool.size};
 const slot=['09:37','10:37','13:17','14:27'].indexOf(snapshot.slot.slice(11,16))+1;
 const available=[];
 for(const stock of pool.values()){
  const last=focusQuote(snapshot,stock.code,tradeDate);
  if(!last)continue;
  const board=focusBoard(snapshot,stock.code,tradeDate);
  available.push({...stock,name:last.name||stock.name,trendName:stock.trendName||board?.name||'',
    last:{...last,slot},scans:focusNodePrices(snapshot,stock.code,tradeDate)});
 }
 available.sort((a,b)=>b.last.change_pct-a.last.change_pct||a.code.localeCompare(b.code));
 return {leader:available[0]||null,poolCount:pool.size,coveredCount:available.length,slot};
}
