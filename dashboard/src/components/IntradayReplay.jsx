import React, {useState} from 'react';
import {asArray, fixed, fmtTime, pct, seriesDirection} from '../model.js';
import {readReplay} from '../intradayReplay.js';
import SelectMenu from './SelectMenu.jsx';

const signed = (value,digits=1) => typeof value==='number' && Number.isFinite(value) ? (value>0?'+':'')+fixed(value,digits) : '—';

function MiniHoldingCandles({bars}) {
 const valid=asArray(bars).filter(b=>b&&typeof b.date==='string'&&['open','high','low','close'].every(k=>typeof b[k]==='number'&&Number.isFinite(b[k])&&b[k]>0)&&b.high>=Math.max(b.open,b.close)&&b.low<=Math.min(b.open,b.close)).slice(-5);
 if(!valid.length)return <span className="plot-unavailable">无完成日数据</span>;
 const rawMin=Math.min(...valid.map(b=>b.low)),rawMax=Math.max(...valid.map(b=>b.high));
 const pad=Math.max((rawMax-rawMin)*.12,Math.abs(rawMax)*.006,.001);
 const low=rawMin-pad,high=rawMax+pad,range=high-low;
 const y=value=>7+(high-value)/range*45;
 return <svg className="home-candle-svg" viewBox="0 0 102 54" preserveAspectRatio="xMidYMid meet" role="img" aria-label={'最近'+valid.length+'个完成交易日日 K，'+valid.map(b=>b.date+' 开盘'+fixed(b.open)+' 收盘'+fixed(b.close)).join('，')}>
  {[0,.5,1].map(t=><line key={t} x1="0" x2="100" y1={7+t*45} y2={7+t*45} stroke="currentColor" strokeOpacity=".09" strokeDasharray="3 4"/>)}
  {valid.map((b,i)=>{const x=16+i*17,rise=b.close>=b.open,color=rise?'#C75852':'#1C805B',top=Math.min(y(b.open),y(b.close)),height=Math.max(1.7,Math.abs(y(b.open)-y(b.close)));return <g key={b.date}>
   <line x1={x} x2={x} y1={y(b.high)} y2={y(b.low)} stroke={color} strokeWidth="1.5"/>
   <rect x={x-5} y={top} width="10" height={height} rx=".8" fill={color}/>
   <title>{b.date+' · 开 '+fixed(b.open)+' / 高 '+fixed(b.high)+' / 低 '+fixed(b.low)+' / 收 '+fixed(b.close)}</title>
  </g>})}
 </svg>;
}

function ReplayPlot({rows,field,label,unit='%',scale=1,bounds=null,compact=false}){
 const id=React.useId().replace(/:/g,'');
 const [hovered,setHovered]=useState(null);
 const data=asArray(rows).filter(row=>typeof row?.[field]==='number'&&Number.isFinite(row[field])&&!Number.isNaN(Date.parse(row.scan_at)))
  .map(row=>({at:Date.parse(row.scan_at),value:row[field]*scale,scan_at:row.scan_at,row})).sort((a,b)=>a.at-b.at);
 const direction=seriesDirection(data,'value');
 if(!data.length)return <span className="plot-unavailable">无可比报价</span>;
 const w=compact?154:460,h=compact?60:208;
 const left=compact?6:49,right=compact?6:17,top=compact?9:25,bottom=compact?9:39;
 const values=data.map(x=>x.value);
 let low=bounds?bounds[0]:Math.min(...values),high=bounds?bounds[1]:Math.max(...values);
 if(!bounds){const spread=high-low;const pad=Math.max(spread*.20,Math.max(Math.abs(high),Math.abs(low),1)*.018);low-=pad;high+=pad}
 if(high<=low){low-=1;high+=1}
 const xMin=data[0].at,xMax=data.at(-1).at;
 const xp=item=>xMax===xMin?(left+w-right)/2:left+(item.at-xMin)/(xMax-xMin)*(w-left-right);
 const yp=item=>top+(high-item.value)/(high-low)*(h-top-bottom);
 const pts=data.map(x=>[xp(x),yp(x)]);
 const contiguous=(i)=>i>0&&data[i].row.slot===data[i-1].row.slot+1;
 const path=pts.map((p,i)=>(contiguous(i)?'L':'M')+p[0].toFixed(2)+' '+p[1].toFixed(2)).join(' ');
 const area=path+' L'+pts.at(-1)[0].toFixed(2)+' '+(h-bottom)+' L'+pts[0][0].toFixed(2)+' '+(h-bottom)+' Z';
 const display=value=>fixed(value,unit==='元'?2:1)+unit;
 const net=data.length>1?data.at(-1).value-data[0].value:null;
 const directionText=net==null?'仅一次':net>0?'上涨':net<0?'下跌':'持平';
 const toneColor=direction==='rise'?'#C75852':direction==='fall'?'#1C805B':'#8490A5';
 const hoveredIndex=hovered&&data[hovered.idx]?.scan_at===hovered.at&&data[hovered.idx]?.value===hovered.value?hovered.idx:null;
 const hItem=hoveredIndex!=null?data[hoveredIndex]:null;
 return <div className={compact?'plot plot-compact plot-'+direction:'plot plot-large plot-'+direction}>
  {!compact&&<div className="plot-head"><strong>{label}</strong><span className={'plot-head-change plot-head-'+direction}>{directionText}{net!=null?' '+(net>0?'+':'')+display(net):''}<small> · {data.length} 个真实数据点</small></span></div>}
  <div className="plot-canvas" onMouseLeave={()=>setHovered(null)}>
   <svg viewBox={'0 0 '+w+' '+h} preserveAspectRatio="xMidYMid meet" role="img" aria-label={label+'：'+data.map(d=>fmtTime(d.scan_at)+' '+display(d.value)).join('，')}>
    <defs><linearGradient id={id} x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stopColor={toneColor} stopOpacity=".22"/><stop offset="100%" stopColor={toneColor} stopOpacity="0"/></linearGradient></defs>
    {!compact&&[0,.5,1].map((t,i)=><g key={i}><line x1={left} y1={top+t*(h-top-bottom)} x2={w-right} y2={top+t*(h-top-bottom)} className="plot-grid"/><text x={left-8} y={top+t*(h-top-bottom)+4} textAnchor="end" className="plot-axis">{display(high-t*(high-low))}</text></g>)}
    {data.length>=2&&data.slice(1).every((_,i)=>contiguous(i+1))&&<path d={area} fill={'url(#'+id+')'}/>}
    {data.length>=2&&<path className={'plot-line plot-line-'+direction} d={path} fill="none" strokeWidth={compact?2.3:2.5} strokeLinecap="round" strokeLinejoin="round"/>}
    {data.map((d,i)=>{
     const latest=i===data.length-1;
     return <g key={d.scan_at} onMouseEnter={()=>setHovered({idx:i,at:d.scan_at,value:d.value})}>
      {hoveredIndex===i&&!compact&&<line x1={pts[i][0]} y1={top} x2={pts[i][0]} y2={h-bottom} className="plot-cursor"/>}
      {latest&&<circle cx={pts[i][0]} cy={pts[i][1]} r={5.25} className="plot-latest-ring"/>}
      <circle cx={pts[i][0]} cy={pts[i][1]} r={latest?3.15:(compact?2.4:3)} className={'plot-point plot-point-'+direction+(latest?' plot-point-current':'')}/>
      <circle cx={pts[i][0]} cy={pts[i][1]} r={compact?10:12} fill="transparent" stroke="none" onClick={compact?undefined:e=>{e.stopPropagation();setHovered(hoveredIndex===i?null:{idx:i,at:d.scan_at,value:d.value})}}/>
      <title>{fmtTime(d.scan_at)+' · '+display(d.value)+(latest?' · 复核':'')}</title>
      {!compact&&<text x={pts[i][0]+(i===0?2:latest?-2:0)} y={Math.max(top+12,pts[i][1]-12)} className={'plot-point-label '+(latest?'plot-point-label-last':'')} textAnchor={i===0?'start':latest?'end':'middle'}>{display(d.value)}</text>}
      {!compact&&<text x={pts[i][0]} y={h-13} className="plot-axis plot-time" textAnchor="middle">{new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(d.at))}</text>}
     </g>;
    })}
   </svg>
   {compact?<span className={'plot-compact-value plot-head-'+direction}>{display(data.at(-1).value)}</span>:hItem&&<div className="plot-tooltip" role="status"><span className="plot-tooltip-time">{fmtTime(hItem.scan_at)}</span><strong>{display(hItem.value)}</strong><span className={direction==='rise'?'plot-positive':direction==='fall'?'plot-negative':''}>{hoveredIndex===0?'初判基准': '相对初判 '+signed(hItem.value-data[0].value,unit==='元'?2:1)+unit}</span></div>}
  </div>
 </div>;
}

// Keep replay state in this component. Unmounting or clearing discards it.
export default function IntradayReplay(){
 const [round,setRound]=useState(null);
 const [symbol,setSymbol]=useState('');
 const [error,setError]=useState(false);
 const [loading,setLoading]=useState(false);
 async function open(event){
  const file=event.target.files?.[0];
  if(!file)return;
  event.target.value='';
  setRound(null); setError(false); setLoading(true);
  try{
   const data=readReplay(JSON.parse(await file.text()));
   setRound(data);
   setSymbol(data.leader?.symbol??data.rows[0].symbol);
  }catch{setError(true)}
  finally{setLoading(false)}
 }
 const row=round?.rows.find(x=>x.symbol===symbol);
 const quote=q=>q?fixed(q.price)+' 元 · '+q.scan_at.slice(11,19)+' · '+q.source:'无有效报价';
 return <section className="decision-feature intraday-simple" aria-label="盘中复盘">
  <div className="intraday-simple-header">
   <h2>盘中复盘</h2>
   <div className="intraday-simple-controls">
    {round&&<SelectMenu className="ui-select--intraday" label="选择复盘标的" value={symbol}
      onChange={setSymbol} options={round.rows.map(x=>({label:x.symbol,value:x.symbol}))}/>}
    <label className="text-link">打开本地记录<input type="file" accept=".json" disabled={loading} onChange={open}/></label>
    {round&&<button className="text-link" onClick={()=>{setRound(null);setSymbol('')}}>清除</button>}
   </div>
  </div>
  {error?<p role="alert">无法读取这份文件，请选择本轮原始 JSON 记录。</p>:!row?
   <p className="muted">可在此查看初判与复核的历史报价。文件仅在当前页面读取，不上传。</p>:
   <>
    <p>{round.day} · 历史记录 · 两次报价可比 {round.pairedCount}/{round.rows.length}
     {round.leader&&<span> · 复核时涨幅最高 {round.leader.symbol} {pct(round.leader.last.change)}</span>}</p>
    <div className="intraday-simple-charts">
     <div className="intraday-simple-chart">
      {row.comparable?<ReplayPlot rows={[{...row.first,slot:1},{...row.last,slot:2}]} field="price" label="初判与复核报价" unit="元"/>:
        <p>两次报价缺失或不可比，仅列出已核实的记录。</p>}
     </div>
     <div className="intraday-simple-chart">
      <h3>{row.symbol} · 北京时间</h3>
      <p>初判 {quote(row.first)}</p><p>复核 {quote(row.last)}</p>
      {row.proxy&&<p>复核时板块代理 · {row.proxy.name} {pct(row.proxy.change)}</p>}
      <small>初判前已完成日 K · 最多 5 日</small>
      <div className="home-holding-chart"><MiniHoldingCandles bars={row.bars}/></div>
     </div>
    </div>
   </>}
 </section>;
}
