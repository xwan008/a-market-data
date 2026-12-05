// Research only, no production imports. node phase3_ready_tplus1.cjs
const fs=require('node:fs');
const files=["phase1_legacy_combined.json","phase1_legacy_bank_ready_and_stage_results.json","phase1_legacy_stage_1012_1013_results.json"];
function evaluate(raw){
 const legacy=raw[0].rows.filter(r=>r.status==="READY"),current=raw[1].rows.filter(r=>r.top1&&r.status==="READY"),early=new Map(raw[2].rows.map(r=>[r.date+":"+r.code,r])),rs=[...legacy,...current].sort((a,b)=>a.date.localeCompare(b.date)||a.code.localeCompare(b.code));if(rs.length!==16||rs.some(r=>!r.originalZone||!r.originalInvalidation||!r.future?.length))throw Error("READY inputs incomplete");
 const budget=30000,commission=.0003,minCommission=5,sellTax=.0005,transfer=.00001,slip=.0005;
 const roundUp=x=>Math.ceil((x-1e-9)*100)/100,roundDown=x=>Math.floor((x+1e-9)*100)/100;
 const buyFee=x=>Math.max(minCommission,x*commission)+x*transfer,sellFee=x=>Math.max(minCommission,x*commission)+x*(transfer+sellTax);
 const flat=d=>Math.abs(d.high-d.low)<1e-8,avg=a=>a.length?a.reduce((s,x)=>s+x,0)/a.length:null;
 function setup(r,scaleMode){
  const strict=Math.abs(r.c-r.price)<=.005+1e-9,scale=scaleMode==="normalized"?r.price/r.c:1,official=r.originalZone,stop=r.originalInvalidation,c=r.c*scale,atr=r.atr*scale,ma20=r.ma20*scale;
  const future=r.future.map(d=>({...d,open:d.open*scale,high:d.high*scale,low:d.low*scale,close:d.close*scale}));
  const verified=early.get(r.date+":"+r.code)?.technicalContext?.attention_resistance;
  const overhead=verified?.status==="VERIFIED"&&Number.isFinite(verified.price)&&verified.price>stop?verified.price:null;
  const explicitCap=Math.min(official[1],stop/.94,ma20*1.08,overhead===null?Infinity:(overhead+1.5*stop)/2.5);
  const bands={A:official,B:[c*.98,c*1.0143],C:[c-.93*atr,c+.60*atr]};
  bands.Bg=[Math.max(bands.B[0],official[0]),Math.min(bands.B[1],explicitCap)];bands.D=[Math.max(bands.C[0],official[0]),Math.min(bands.C[1],explicitCap)];
  return {strict,scale,stop,future,bands,overhead,explicitCap,ma20,c};
 }
 function simulate(r,x,band,holdDays,stopMode,slippage=slip){
  let d=x.future[0],lo=band[0],hi=band[1];if(!(hi>=lo))return {state:"EMPTY_BAND"};
  const touch=d.low<=hi&&d.high>=lo;
  const openEligible=d.open>=lo&&d.open<=hi&&d.open>x.stop;
  if(!openEligible)return {state:touch?"TOUCH_ONLY":"NO_TOUCH",touch,open:d.open};
  if(flat(d))return {state:"OPEN_LIQUIDITY_UNVERIFIED",touch,open:d.open};
  let fill=roundUp(d.open*(1+slippage));if(fill>hi||fill<lo||fill<=x.stop)return {state:"SLIPPAGE_OR_RISK_CANCEL",touch,open:d.open,fill};
  let qty=Math.floor(budget/(fill*100))*100;while(qty>0&&qty*fill+buyFee(qty*fill)>budget)qty-=100;if(qty<=0)return {state:"LOT_BUDGET_CANCEL",touch};
  const cost=qty*fill+buyFee(qty*fill);let exitSignal=null,exitReason=null,exitIndex=null,blockedOpens=0,entryDayLowBreach=d.low<=x.stop,entryDayCloseBreach=d.close<=x.stop;
  for(let i=0;i<x.future.length;i++){
   let b=x.future[i];
   if(exitSignal!==null&&i>exitSignal){if(flat(b)){blockedOpens++;continue}exitIndex=i;break}
   if(exitSignal===null){let breach=stopMode==="dailyLowNextOpen"?b.low<=x.stop:b.close<=x.stop;
    if(breach){exitSignal=i;exitReason=stopMode==="dailyLowNextOpen"?"LOW_BREACH_NEXT_OPEN":"CLOSE_BREACH_NEXT_OPEN"}else if(i+1>=holdDays){exitSignal=i;exitReason="TIME_NEXT_OPEN"}
   }
  }
  const held=x.future.slice(0,exitIndex===null?x.future.length:exitIndex),exit=exitIndex===null?null:roundDown(x.future[exitIndex].open*(1-slippage)),exitProceeds=exit===null?null:qty*exit-sellFee(qty*exit);
  const mark=p=>qty*p-sellFee(qty*p),returns=[0,...held.map(b=>mark(b.close)/cost-1),...(exit===null?[]:[exitProceeds/cost-1])];let peak=1,dd=0;for(let v of returns){let e=1+v;peak=Math.max(peak,e);dd=Math.min(dd,e/peak-1)}
  let minP=Math.min(fill,...held.map(b=>b.low),...(exit===null?[]:[exit])),maxP=Math.max(fill,...held.map(b=>b.high),...(exit===null?[]:[exit]));
  return {state:exit===null?"FILLED_RIGHT_CENSORED":"FILLED_CLOSED",touch,fill,qty,cost,initialRiskPct:(fill-x.stop)/fill,entryDayLowBreach,entryDayCloseBreach,exitReason,exitSignalDate:exitSignal===null?null:x.future[exitSignal].date,exitDate:exitIndex===null?null:x.future[exitIndex].date,exit,blockedOpens,netReturn:exit===null?null:exitProceeds/cost-1,netR:exit===null?null:(exitProceeds-cost)/(qty*(fill-x.stop)),mae:minP/fill-1,mfe:maxP/fill-1,perTradeMarkDrawdown:dd,markedReturn:returns.at(-1)};
 }
 const rows=rs.map(r=>{let modes={};for(const scaleMode of ["strict","normalized"]){let x=setup(r,scaleMode);if(scaleMode==="strict"&&!x.strict){modes[scaleMode]={state:"PRICE_BASIS_UNCERTAIN",priceDifference:r.c/r.price-1};continue}
  const rawCoverage=Object.fromEntries(Object.entries(x.bands).map(([k,b])=>[k,{lo:b[0],hi:b[1],valid:b[0]<=b[1],touch:b[0]<=b[1]&&x.future[0].low<=b[1]&&x.future[0].high>=b[0]}]));
  let plans={};for(const p of ["A","Bg","D"]){plans[p]={};for(const h of [3,5,10])for(const s of ["closeNextOpen","dailyLowNextOpen"]){plans[p][`${h}_${s}`]=simulate(r,x,x.bands[p],h,s)}plans[p]["5_closeNextOpen_10bps"]=simulate(r,x,x.bands[p],5,"closeNextOpen",.001)}
  modes[scaleMode]={state:"EVALUATED",priceDifference:r.c/r.price-1,scale:x.scale,stop:x.stop,overhead:x.overhead,explicitCap:x.explicitCap,firstBar:x.future[0],rawCoverage,plans}
 }return {date:r.date,code:r.code,industry:r.industry,legacy:!!r.legacy,price:r.price,historyClose:r.c,originalZone:r.originalZone,originalInvalidation:r.originalInvalidation,sourceFile:r.sourceFile??"phase1_legacy_bank_ready_and_stage_results.json",modes}});
 function summarize(rows,scaleMode){let evals=rows.filter(r=>r.modes[scaleMode].state==="EVALUATED"),coverage=Object.fromEntries(["A","B","C","Bg","D"].map(p=>[p,{valid:evals.filter(r=>r.modes[scaleMode].rawCoverage[p].valid).length,touch:evals.filter(r=>r.modes[scaleMode].rawCoverage[p].touch).length}]));
  let plans={};for(const p of ["A","Bg","D"]){plans[p]={};for(const k of Object.keys(evals[0]?.modes[scaleMode].plans[p]??{})){let xs=evals.map(r=>r.modes[scaleMode].plans[p][k]),filled=xs.filter(x=>x.state.startsWith("FILLED")),closed=filled.filter(x=>x.netReturn!==null),censored=filled.length-closed.length;plans[p][k]={n:evals.length,filled:filled.length,closed:closed.length,censored,unfilled:xs.length-filled.length,states:Object.fromEntries([...new Set(xs.map(x=>x.state))].map(st=>[st,xs.filter(x=>x.state===st).length])),entryDayLowBreach:filled.filter(x=>x.entryDayLowBreach).length,entryDayCloseBreach:filled.filter(x=>x.entryDayCloseBreach).length,meanNet:avg(closed.map(x=>x.netReturn)),meanNetR:avg(closed.map(x=>x.netR)),winRate:closed.length?closed.filter(x=>x.netReturn>0).length/closed.length:null,meanMAE:avg(closed.map(x=>x.mae)),meanMFE:avg(closed.map(x=>x.mfe)),worstPerTradeDrawdown:closed.length?Math.min(...closed.map(x=>x.perTradeMarkDrawdown)):null}}}return {signalCount:rows.length,evaluated:evals.length,priceUncertain:rows.length-evals.length,coverage,plans}
 }
 return {assumptions:{budget,commission,minCommission,sellTax,transfer,slip,lot:100,priceBasis:"strict close within half tick; normalized constant scaling sensitivity only",execution:"Only READY plans; next-open within band and above stop, slippage must stay inside band; one-price bar skipped, conditional fill proxy not verified transaction. B,C raw are coverage only; Bg and D intersect actual authorized zone & caps. D is conservative ATR intersection, not complete novel entry system. Sell on next available opening after close breach or low-breach sensitivity, T+1 respected; time exits next opening after 3/5/10 held closes; right-censored if unavailable. Costs hypothetical, not broker-specific. Per-trade drawdown not portfolio MDD."},rows,summary:Object.fromEntries(["strict","normalized"].map(m=>[m,{all:summarize(rows,m),legacy:summarize(rows.filter(r=>r.legacy),m),current:summarize(rows.filter(r=>!r.legacy),m)}]))};
}
console.log(JSON.stringify(evaluate(files.map(f=>JSON.parse(fs.readFileSync(__dirname+'/'+f,'utf8')))),null,2));
