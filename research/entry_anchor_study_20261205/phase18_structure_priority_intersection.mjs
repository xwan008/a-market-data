// Research replay only; no production changes.
import { readFileSync } from 'node:fs';
const read = name => JSON.parse(readFileSync(new URL(name, import.meta.url), 'utf8'));
function run(batches, input){
 const [p7,p8,p13,pred,p17]=input;
 const key=r=>r.date+"/"+r.code;
 const map=a=>new Map(a.map(x=>[x.key||key(x),x]));
 const history=map(batches.flatMap(x=>x.rows)), old=map(p7.rows), quality=map(p13.rows), model=map(pred.runs.find(x=>x.label==="old69").results);
 if(history.size!==134||p8.rows.length!==134||old.size!==134||quality.size!==134||model.size!==63)throw Error("scope");
 const pos=x=>typeof x==="number"&&Number.isFinite(x)&&x>0;
 const intersect=(a,b)=>a&&b&&Math.max(a[0],b[0])<=Math.min(a[1],b[1])?[Math.max(a[0],b[0]),Math.min(a[1],b[1])]:null;
 const score=(z,r,mode="pullback",anchor=null)=>{
  if(!z)return null;
  const [lo,hi]=z,[o,h,l,c]=r.ohlc,A=r.atr;
  const actual=mode==="pullback"?[l,o]:[o,h], overlap=intersect(z,actual), touch=!!overlap, w=hi-lo, d=actual[1]-actual[0], overlapWidth=touch?overlap[1]-overlap[0]:0;
  return {z,touch,day:!!intersect(z,[l,h]),recovery:touch&&c>=hi&&c>o,below:touch&&c<lo,anchorHold:touch&&pos(anchor)?c>=anchor:null,closeDown:touch&&c<o,widthATR:w/A,overlapWidth:overlapWidth/A,precision:w===0?Number(touch):overlapWidth/w,coverage:d>0?overlapWidth/d:null,iou:w>0&&d>0?overlapWidth/(w+d-overlapWidth):null};
 };
 const methods=["fixed75","fixed50","nearestCenter","priorityCenter","nearestL","priorityL","priorityNoDenseL","legalPriorityL","priorityFixedIntersection","ADmid75","priorityADIntersection"];
 const rows=[];
 for(const r of p8.rows){
  const id=key(r),h=history.get(id),v=old.get(id),q=quality.get(id),forecast=model.get(id);
  if(!h||!v||!q||JSON.stringify(r.ohlc)!==JSON.stringify(v.ohlc)||r.c!==v.c||r.atr!==v.atr)throw Error("mismatch "+id);
  const bars=h.bars, D=bars.at(-1),P=bars.at(-2),C=r.c,A=r.atr;
  if(bars.length!==21||D[0]!==r.date||Math.abs(D[4]-C)>1e-5||Math.abs(D[3]-r.features.day.l)>1e-5||bars.some((b,i)=>b[0]>r.date||(i>0&&b[0]<=bars[i-1][0])||!b.slice(1,5).every(pos)||!pos(b[5])||b[2]<Math.max(b[1],b[4])||b[3]>Math.min(b[1],b[4])))throw Error("bad bars "+id);
  const prior5=Math.max(...bars.slice(-6,-1).map(b=>b[2]));
  if(Math.abs(prior5-r.features.prior5High)>1e-5)throw Error("prior5 mismatch "+id);
  const eligible=p=>pos(p)&&p<C&&(C-p)/C<=.08+1e-12;
  const pool=[];
  const add=(kind,p,detail)=>{if(eligible(p))pool.push({kind,p,detail});};
  if(C>=prior5*1.002&&P[4]<=prior5)add("breakout_retest",prior5,"prior five completed session highs, cleared by 0.2% at D close");
  const strongLow=D[4]>D[1]&&D[4]>P[4]&&r.features.loc>=.7&&r.features.v1>=1.2&&D[3]>=Math.min(...bars.slice(-3,-1).map(b=>b[3]));
  if(strongLow)add("strong_day_low",D[3],"same D bullish close, loc>=.7, vol>=1.2, low >= prior two-day minimum");
  const gap=D[3]>P[2];
  if(gap)add("unfilled_gap_upper",D[3],"D low > previous high, gap upper equals D low");
  // Research proxy only: approximate daily notional grouped by typical price.
  const step=.5*A, bins=new Map();
  for(const b of bars.slice(-20)){
   const p=(b[2]+b[3]+b[4])/3, i=Math.floor(p/step);
   const x=bins.get(i)||{i,n:0,mass:0};
   x.n++;x.mass+=p*b[5];bins.set(i,x);
  }
  const eligibleBins=[...bins.values()].map(x=>({...x,lo:x.i*step,hi:(x.i+1)*step})).filter(x=>x.n>=2&&eligible(x.hi)).sort((a,b)=>b.mass-a.mass||b.hi-a.hi);
  const dense=eligibleBins[0];if(dense)add("dense_daily_proxy",dense.hi,{...dense,note:"daily typical price times volume, not true intraday turnover profile"});
  const ma=n=>bars.slice(-n).reduce((s,b)=>s+b[4],0)/n;
  add("ma5",ma(5),"completed 5-session SMA");add("ma10",ma(10),"completed 10-session SMA");
  // Current legal-source subset: not a new model confirmation; prior5 only fresh break, D low, recent3 low, MA20.
  const legal=[];
  const legalAdd=(kind,p)=>{if(eligible(p))legal.push({kind,p});};
  if(C>=prior5*1.002&&P[4]<=prior5)legalAdd("breakout_retest",prior5);
  legalAdd("current_day_low",D[3]);legalAdd("recent3_low",Math.min(...bars.slice(-3).map(b=>b[3])));legalAdd("ma20",ma(20));
  const priority=pool[0]||null,nearest=pool.slice().sort((a,b)=>b.p-a.p)[0]||null,noDense=pool.find(x=>x.kind!=="dense_daily_proxy")||null,legalPriority=legal[0]||null;
  const center=p=>p?[Math.min(p.p+.25*A,C)-.5*A,Math.min(p.p+.25*A,C)]:null;
  const lower=p=>p?[p.p,Math.min(C,p.p+.5*A)]:null;
  const fixed=[C-.75*A,C],half=[C-.5*A,C], AD=forecast?[forecast.bands.ADmid75.lo,forecast.bands.ADmid75.hi]:null;
  const variants={fixed75:score(fixed,r),fixed50:score(half,r),nearestCenter:score(center(nearest),r,"pullback",nearest?.p),priorityCenter:score(center(priority),r,"pullback",priority?.p),nearestL:score(lower(nearest),r,"pullback",nearest?.p),priorityL:score(lower(priority),r,"pullback",priority?.p),priorityNoDenseL:score(lower(noDense),r,"pullback",noDense?.p),legalPriorityL:score(lower(legalPriority),r,"pullback",legalPriority?.p),priorityFixedIntersection:score(intersect(lower(priority),fixed),r,"pullback",priority?.p),ADmid75:score(AD,r),priorityADIntersection:score(intersect(lower(priority),AD),r,"pullback",priority?.p)};
  const byFamily=Object.fromEntries(pool.map(p=>[p.kind,score(lower(p),r,"pullback",p.p)]));
  const published=(v.published||[]).map(p=>{
   const z=[p.lo,p.hi], base=score(z,r,p.mode,p.p);
   const cap=p.mode==="breakout"?p17.breaks.find(b=>b.d===r.date&&b.code===r.code&&JSON.stringify(b.original)===JSON.stringify(z))?.cap:null;
   // Low-open forecast only intersects pullback; a separate symmetric upward ATR observation envelope is diagnostic for breakout.
   const prediction=p.mode==="pullback"?fixed:[C,C+.75*A];
   const observe=intersect(z,prediction);
   const risk=cap?intersect(cap,prediction):null;
   return {mode:p.mode,p:p.p,source:p.source,riskStatus:p.riskStatus,base,observe:score(observe,r,p.mode,p.p),riskWindow:cap||null,riskIntersection:score(risk,r,p.mode,p.p),riskMissing:!cap,originalStop:p.stop,overhead:p.overhead};
  });
  rows.push({key:id,date:r.date,code:r.code,industry:r.industry,cohort:q.cohort,normal:q.normal,top1:r.top1,priced:q.priced,c:C,atr:A,ohlc:r.ohlc,gap:gap?{previousHigh:P[2],upper:D[3]}:null,strongLow,pool,legal,priority,nearest,legalPriority,variants,byFamily,published});
 }
 const stats=(a,get)=>{
  const v=a.map(get).filter(Boolean),t=v.filter(x=>x.touch),mean=(k)=>{const x=v.map(y=>y[k]).filter(y=>typeof y==="number"&&Number.isFinite(y));return x.length?x.reduce((a,b)=>a+b,0)/x.length:null;};
  const hold=t.filter(x=>x.anchorHold!==null);
  return {n:a.length,available:v.length,touch:t.length,day:v.filter(x=>x.day).length,recovery:v.filter(x=>x.recovery).length,below:v.filter(x=>x.below).length,closeDown:v.filter(x=>x.closeDown).length,anchorHold:hold.filter(x=>x.anchorHold).length,anchorHoldDenominator:hold.length,widthATR:mean("widthATR"),precision:mean("precision"),coverage:mean("coverage"),iou:mean("iou")};
 };
 const groups={all:rows,legacy:rows.filter(r=>r.cohort==="legacy"),modern:rows.filter(r=>r.cohort!=="legacy"),modernNormal:rows.filter(r=>r.cohort!=="legacy"&&r.normal),pricedTop1:rows.filter(r=>r.priced),top1:rows.filter(r=>r.top1)};
 if(groups.legacy.length!==71||groups.modern.length!==63||groups.pricedTop1.length!==11||groups.top1.length!==13)throw Error("cohorts "+JSON.stringify(Object.fromEntries(Object.entries(groups).map(([k,v])=>[k,v.length]))));
 const summaries=Object.fromEntries(Object.entries(groups).map(([g,a])=>[g,Object.fromEntries(methods.map(m=>[m,stats(a,r=>r.variants[m])]))]));
 const family=["breakout_retest","strong_day_low","unfilled_gap_upper","dense_daily_proxy","ma5","ma10"];
 const familyStats=Object.fromEntries(Object.entries(groups).map(([g,a])=>[g,Object.fromEntries(family.map(k=>[k,{...stats(a,r=>r.byFamily[k]),chosen:a.filter(r=>r.priority?.kind===k).length}]))]));
 const pub=rows.flatMap(r=>r.published.map(x=>({key:r.key,...x})));
 const published=Object.fromEntries(["pullback","breakout"].map(mode=>{let a=pub.filter(x=>x.mode===mode);return [mode,Object.fromEntries(["base","observe","riskIntersection"].map(k=>[k,stats(a,r=>r[k])]))];}));
 const dateAudit=[...new Set(groups.modern.map(r=>r.date))].map(date=>{let a=groups.modern.filter(r=>r.date!==date);return {excluded:date,priority:stats(a,r=>r.variants.priorityL),nearest:stats(a,r=>r.variants.nearestL),intersection:stats(a,r=>r.variants.priorityADIntersection),AD:stats(a,r=>r.variants.ADmid75)};});
 return {scope:"all 134 historical observations; no new labels; D or earlier candles only; prior adjusted history snapshot as of 12/04, not independently proven initial D-night version; 71 legacy +63 modern; 13 actual TOP1 (11 priced) separately. All numerical rules research-only.",definitions:{eligibility:"candidate lower than C and within existing 8% observation distance; no changes to production admissibility",priority:"fresh prior5 retest -> strong D low -> true unfilled gap upper -> highest approximate 20-day notional bin with >=2 days -> MA5 -> MA10; no hindsight selection",density:"20 completed daily typical-price*volume; fixed bin width .5 ATR, zero-origin; eligible upper edge below C, >=2 days; not actual price-level turnover; arbitrary bin definition frozen for this diagnostic",center:"equal 0.5 ATR centered on anchor, shifted down if upper exceeds C",lower:"L=anchor, U=min(C,L+0.5ATR); width may vary, not stop or order",prediction:"fixed C-.75ATR to C and existing ADmid75 old69 only on modern63; intersections no fallback. No use of D+1 open in prediction.",quality:"D+1 [low,open] overlap, close>=upper and close>open recovery; close<lower downside; conditional anchorHold close>=anchor among touched. Breakout scored separately [open,high]. No chronological fill or real stop.",risk:"Only published WAIT breakout scenario with verified overhead and hypothetical failure price from phase17; intersect existing risk subset with separate symmetric [C,C+.75ATR] breakout forecast diagnostic. No risk window if missing S or T; READY preserved (archived overhead unavailable in phase7) and all pullbacks without stop not authorized."},summaries,familyStats,published,dateAudit,rows,pub};
}
const batches = Array.from({length:5},(_,i)=>read('phase18_structure_bars_batch'+i+'.json'));
const inputs = ["phase7_structure_d1_quality.json","phase8_shallow_structure_volume.json","phase13_low_open_evaluation.json","phase13_low_open_target_replay.json","phase17_legal_anchors_risk_windows.json"].map(read);
console.log(JSON.stringify(run(batches,inputs),null,2));
