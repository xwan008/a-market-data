import React, {useCallback, useEffect, useMemo, useState} from 'react';
import {
 Activity, ArrowDownRight, ArrowLeft, ArrowRight, ArrowUpRight, BarChart3, CalendarDays,
 Check, ChevronDown, ChevronRight, CircleAlert, Clock3, Command, Database,
 ExternalLink, Eye, EyeOff, GitBranch, Layers, LockKeyhole, LogOut, Menu,
 Search, ShieldCheck, ShieldAlert, SlidersHorizontal,
 Sparkles, Target, Wallet, X, Zap, PanelLeftClose, ListFilter, ChevronUp
} from 'lucide-react';
import IntradayReplay from './components/IntradayReplay.jsx';
import TrendValidation from './components/TrendValidation.jsx';
import SelectMenu from './components/SelectMenu.jsx';
import {asArray, fixed, fmtTime, formatSource, pct, safeText, shanghaiDay, summarizeTrades, rankedIndustryTrendRows, rankedBuyRows, statusTone, trendEvents, holdingPlan, attachRiskPlans} from './model.js';

const sections = [
 {id:'overview',icon:BarChart3,title:'市场总览',en:'Overview'},
 {id:'trends',icon:Layers,title:'板块趋势',en:'Trend Radar'},
 {id:'buy',icon:Target,title:'趋势买点',en:'Entry Signals'},
 {id:'portfolio',icon:Wallet,title:'我的持仓',en:'Portfolio'},
 {id:'validation',icon:BarChart3,title:'趋势验证',en:'Signal Validation'}
];
const tone = statusTone;
const stageLabel = s => ({T1:'T1 · 早期趋势',T2:'T2 · 产业阶段',T3:'T3 · 成熟阶段'}[s]||safeText(s));
function Badge({children,variant}) {
 return <span className={`badge badge-${variant||tone(children)}`}><span className="badge-dot" aria-hidden="true"/>{children}</span>;
}
function ResearchState({value}) {
 const state=value||'—';
 return <span className={`research-state state-${tone(state)}`}><span className="state-dot" aria-hidden="true"/>{state}</span>;
}
function MiniDot({active=false}) {return <span className={`mini-dot ${active?'mini-dot-active':''}`}/>}
function PanelHead({title,aside,children}) {return <div className="panel-head"><div><h3>{title}</h3>{children}</div>{aside}</div>}
function Empty({title,detail,icon:Icon=CircleAlert}) {return <div className="empty"><div className="empty-icon"><Icon size={23}/></div><strong>{title}</strong><p>{detail}</p></div>}
function Skeleton(){return <div className="skeleton-page"><div className="skeleton skeleton-title"/><div className="skeleton-grid">{[1,2,3].map(n=><div className="skeleton skeleton-card" key={n}/>)}</div><div className="skeleton skeleton-panel"/></div>}
function Header({section,openMenu,setOpenMenu,logout}) {
 const active=sections.find(x=>x.id===section)||sections[0];
 return <header className="topbar"><div className="top-left"><button className="icon-button mobile-menu" onClick={()=>setOpenMenu(!openMenu)} aria-label="打开导航"><Menu size={20}/></button><span className="breadcrumb-muted">识势</span><ChevronRight size={14} className="breadcrumb-chevron"/><strong>{active.title}</strong></div><div className="top-right"><div className="top-date"><CalendarDays size={15}/><span>{shanghaiDay()} · 北京时间</span></div><button type="button" className="icon-button logout" onClick={logout} title="退出登录" aria-label="退出登录"><LogOut size={18}/></button></div></header>;
}
function Sidebar({section,onSection,openMenu,setOpenMenu,status}){
 const navigate=id=>{onSection(id);setOpenMenu(false)};
 return <><div className={`sidebar-backdrop ${openMenu?'show':''}`} onClick={()=>setOpenMenu(false)}/><aside className={`sidebar ${openMenu?'open':''}`}><div className="brand"><button type="button" className="brand-home" onClick={()=>navigate('overview')} aria-label="返回市场总览"><div className="brand-identity"><img className="brand-wordmark" src="/wordmark.svg" alt="识势 w.x."/></div></button><button className="icon-button mobile-close" onClick={()=>setOpenMenu(false)}><X size={18}/></button></div><nav className="side-nav" aria-label="主导航">{sections.map(item=><button key={item.id} className={`nav-item ${section===item.id?'selected':''}`} aria-current={section===item.id?'page':undefined} onClick={()=>navigate(item.id)}><item.icon size={18}/><span>{item.title}</span>{section===item.id && <div className="nav-active-line"/>}</button>)}</nav><div className="sidebar-spacer"/><div className="side-status"><div className="side-status-head"><span className="live-indicator"/>系统状态 <span className="side-status-tag">只读</span></div><div className="side-status-row"><span>GitHub 研究数据</span><strong className={status?.registry==='OK'?'status-good':'status-dim'}>{formatSource(status?.registry)}</strong></div><div className="side-status-row"><span>Airtable 持仓</span><strong className={status?.airtable==='OK'?'status-good':'status-dim'}>{formatSource(status?.airtable)}</strong></div> </div></aside></>;
}
function Metric({label,value,meta,icon:Icon,accent='blue',hint}) {return <div className="metric-card"><div className="metric-top"><span>{label}</span><span className={`metric-icon metric-${accent}`}><Icon size={18}/></span></div><div className="metric-number">{value}</div><div className="metric-meta">{hint && <span className="metric-hint">{hint}</span>}{meta}</div></div>}
function TrendFocus({item,rank}) {return <div className="focus-row"><div className="focus-rank">{String(rank).padStart(2,'0')}</div><div className="focus-details"><strong>{item.trend_name}</strong><div><span>{safeText(item.trend_state)}</span><span className="tiny-sep">·</span><span>{safeText(item.industry_names?.[0])}</span></div></div><ResearchState value={item.market_state}/></div>}

function HistoryStrip({events}){
 const list=trendEvents({state_history:events},5),today=shanghaiDay();
 if(!list.length)return <p className="muted">尚无可核验的历史状态事件。</p>;
 return <div className="trend-history">
  <div className="trend-history-rail">{list.map((e,i)=>{const isToday=e.trade_date===today;return <div key={e.trade_date} className={'trend-history-event '+(isToday?'is-today':'')+(i===list.length-1?' is-latest':'')}>
   <span className="trend-history-date">{e.trade_date.slice(5)}{isToday&&<b>今日</b>}</span>
   <span className="trend-history-state">{e.market_state?<ResearchState value={e.market_state}/>:<span className="muted">历史观察</span>}</span>
   <span className="trend-history-kind">{i===list.length-1?'最新记录':e.event==='market_state_change'||e.event==='market_downgrade'?'状态迁移':'已记录'}</span>
   {e.reason&&<details className="trend-history-reason"><summary>本轮依据</summary><p>{e.reason}</p></details>}
  </div>})}</div>
  <p className="history-disclaimer">近 {list.length} 次已发布核验事件 · 未记录交易日不补值 · 历史研究判断不等于今日行情</p>
 </div>;
}
function TrendInspector({item,view='all'}) {
 if(!item) return <Empty title="选择一个板块" detail="查看产业状态、支持证据与反向证据"/>;
 const evidence=asArray(item.supporting_evidence).slice(-2).reverse();
 const contrary=asArray(item.contrary_evidence).slice(-2).reverse();
 return <div className="detail-content sector-detail-content">
  {item.industry_code&&<div className="invalidation"><span>三级行业独立研判 · {item.industry_code}</span><p>{safeText(item.industry_reason)}</p><p>实际受益：{safeText(item.industry_benefit_reason)}</p><p>独立 D1–D3：{safeText(item.d123_stage)} · {safeText(item.d123_decision)}{item.d123_decision_trade_date?' · 结论日 '+item.d123_decision_trade_date:''}</p><p>所属主题：{safeText(item.theme_name)} · 主题自身状态：{safeText(item.theme_market_state)}</p></div>}
  {(view==='all'||view==='summary')&&<>
   {view==='all'&&<div className="detail-hero"><h2>{item.trend_name}</h2><div className="detail-badges"><ResearchState value={item.market_state}/><Badge>{item.lifecycle_status}</Badge></div></div>}
   <div className="data-pair"><div><span>产业阶段</span><strong>{stageLabel(item.trend_state)}</strong></div><div><span>最近核验</span><strong>{safeText(item.last_verified_trade_date)}</strong></div></div>
   {item.trend_basis==='COMMODITY'&&item.commodity_anchor&&<div className="invalidation"><span>商品价格趋势依据 · 与观察/候选/确认同榜</span><p>{safeText(item.commodity_anchor.trend_reason)} · 报价参考 {safeText(item.commodity_anchor.trade_date)} · {safeText(item.commodity_anchor.price_basis)}</p>{String(item.commodity_anchor.source||'').startsWith('https://')&&<a href={item.commodity_anchor.source} target="_blank" rel="noopener noreferrer">查看原始来源 <ExternalLink size={12}/></a>}</div>}
  </>}
  {(view==='all'||view==='history')&&<div className="detail-section"><div className="small-heading"><GitBranch size={15}/> 状态演变</div><HistoryStrip events={item.state_history}/></div>}
  {(view==='all'||view==='evidence')&&<>
   <div className="detail-section"><div className="small-heading"><Check size={15}/> 支持证据</div>{evidence.length?evidence.map((e,i)=><div className="evidence" key={i}><span className="evidence-date">{e.trade_date}</span><p>{e.description}</p>{/^https?:\/\//.test(e.source||'')&&<a href={e.source} target="_blank" rel="noopener noreferrer">查看依据 <ExternalLink size={12}/></a>}</div>):<p className="muted">没有已发布证据</p>}</div>
   <div className="detail-section"><div className="small-heading"><ShieldAlert size={15}/> 反向证据</div>{contrary.length?contrary.map((e,i)=><div className="evidence" key={i}><span className="evidence-date">{e.trade_date}</span><p>{e.description}</p></div>):<p className="muted">暂无记录</p>}</div>
  </>}
 </div>;
}

function TrendTable({trends,onSelect,selected,sortMode,onSort}){
 const [query,setQuery]=useState(''),[state,setState]=useState('全部');
 const filtered=useMemo(()=>trends.filter(t=>[t.trend_name,t.industry_code].some(v=>String(v||'').includes(query))&&(state==='全部'||t.market_state===state)),[trends,query,state]);
 const options=[...new Set(trends.map(t=>t.market_state).filter(Boolean))];
 return <><div className="table-controls trend-controls"><div className="search"><Search size={16}/><input value={query} onChange={e=>setQuery(e.target.value)} placeholder="搜索板块名称…"/></div>
 <SelectMenu className="ui-select--compact" value={state} onChange={setState} label="按市场状态筛选" options={['全部',...options]}/>
 {onSort&&<SelectMenu className="ui-select--sort" value={sortMode} onChange={onSort} label="趋势排序方式" options={[{value:'state',label:'市场状态优先'},{value:'formal',label:'正式优先名次'}]}/>}</div>
 <div className="table-wrap"><table className="data-table trend-ranked-table"><thead><tr><th>正式名次</th><th>板块方向</th><th>市场状态</th><th>最近核验</th><th/></tr></thead><tbody>{filtered.map(t=>{
 return <tr key={t.industry_code?(t.theme_name+':'+t.industry_code):t.trend_name} className={selected?.trend_name===t.trend_name?'row-selected':''} onClick={()=>onSelect(t)}>
  <td><div className="rank-column"><span className={t.priorityRank!=null?'official-rank':'unranked'}>{t.priorityRank!=null?String(t.priorityRank).padStart(2,'0')+(t.prioritySubRank!=null?'.'+t.prioritySubRank:''):'—'}</span>{t.priorityRank!=null&&<span className="rank-priority-chip">优先</span>}</div></td>
  <td><strong>{t.trend_name}</strong><small className="trend-row-meta"><span>{safeText(t.trend_state)} · {t.industry_code||asArray(t.industry_names).slice(0,1).join(' / ')||'正式趋势池'}</span></small></td>
  <td><ResearchState value={t.market_state}/></td>
  <td>{safeText(t.last_verified_trade_date)}</td>
  <td className="arrow-col"><ChevronRight size={16}/></td>
 </tr>})}</tbody></table>{!filtered.length&&<Empty title="没有匹配板块" detail="调整搜索条件再试" icon={Search}/>}</div>
 <div className="table-footer">展示 {filtered.length} / {trends.length} 个{trends.some(x=>x.industry_code)?'三级行业':'板块'} <span>正式名次来自趋势 Handoff，行业后缀为主题内部次序</span></div></>;
}

function Overview({registry,trendHandoff,buy,portfolio,status,onSection}){
 const ranked=rankedIndustryTrendRows(registry,trendHandoff);
 const official=ranked.filter(x=>x.priorityRank!=null).slice(0,5);
 const positions=[...portfolio.positions.filter(p=>!p.verified),...portfolio.positions.filter(p=>p.verified)].slice(0,4);
 const formalItems=asArray(buy?.items);
 const top1Count=formalItems.length;
 return <div className="decision-home new-home">
  <div className="decision-heading"><div><h1>今日决策摘要</h1><p>查看持仓计划、趋势和候选，盘中结论见私有报告。</p></div>
   <div className="decision-date"><Clock3 size={14}/><span>趋势研究日 {registry?.trade_date||'—'}</span></div></div>
  <div className="overview-brief" aria-label="今日重点摘要">
   <div className="overview-kpis">
    <button className="overview-kpi" type="button" onClick={()=>onSection('portfolio')} aria-label="查看已核实持仓">
     <span className="overview-kpi-label">已核实持仓</span>
     <span className="overview-kpi-body"><strong>{status.airtable==='OK'?portfolio.positions.filter(x=>x.verified).length:'—'}</strong><span>只</span></span>
    </button>
    <button className="overview-kpi" type="button" onClick={()=>onSection('trends')} aria-label="查看正式优先板块">
     <span className="overview-kpi-label">正式优先板块</span>
     <span className="overview-kpi-body"><strong>{status.trendHandoff==='OK'?official.length:'—'}</strong><span>个</span></span>
    </button>
    <button className="overview-kpi" type="button" onClick={()=>onSection('buy')} aria-label="查看正式 TOP1">
     <span className="overview-kpi-label">正式 TOP1</span>
     <span className="overview-kpi-body"><strong>{status.buyHandoff==='OK'?top1Count:'—'}</strong><span>只</span></span>
    </button>
   </div>
   <div className="overview-brief-monitor">
    <span className="overview-brief-label"><Activity size={13}/>盘中观察</span>
    <span className="overview-brief-signals">初判冻结区间，定稿前再次取数复核</span>
   </div>
  </div>
   <div className="decision-grid">
   <section className="decision-panel decision-portfolio"><div className="decision-panel-top"><div><h2>我的持仓</h2><p>只展示登记股数、剩余均价和计划状态。</p></div><button className="text-link" onClick={()=>onSection('portfolio')}>全部持仓 <ArrowRight size={14}/></button></div>
    {status.airtable!=='OK'?<div className="decision-empty">Airtable 当前不可用；不能确认持仓。</div>:positions.length?
     <div className="decision-rows">{positions.map(p=>{
      const plan=holdingPlan(p);
      return <button className="decision-row home-holding" key={p.code} onClick={()=>onSection('portfolio')}>
       <div className="decision-row-main"><strong>{p.name}</strong><small>{p.code} · {p.verified?p.shares+' 股':'持仓待核验'}</small></div>
       <div className="home-mini-chart">均价 {p.verified?fixed(p.avgCost,3):'—'}</div>
       <div className="decision-row-meta"><span>{plan.label}</span><small>{plan.basis}</small></div><ChevronRight size={15}/>
      </button>
     })}</div>:<div className="decision-empty">暂无可核实的登记持仓。</div>}
   </section>
   <section className="decision-panel decision-market"><div className="decision-panel-top"><div><h2>正式趋势优先榜</h2><p>只展示 handoff 真实名次，不将其他趋势伪装为 TOP。</p></div><button className="text-link" onClick={()=>onSection('trends')}>全部趋势 <ArrowRight size={14}/></button></div>
    {status.trendHandoff!=='OK'?<div className="decision-empty">正式优先榜单尚不可用。</div>:official.length?<div className="decision-rows">
     {official.map(item=>{
       return <button className="decision-row home-sector" key={item.trend_name} onClick={()=>onSection('trends')}>
        <span className="decision-rank">{String(item.priorityRank).padStart(2,'0')}</span>
        <div className="decision-row-main"><strong>{item.trend_name}</strong><span className="home-sector-state"><ResearchState value={item.market_state}/><small>{item.trend_state}</small></span></div>
        <div className="home-mini-chart">{item.industry_code||'—'}</div>
        <div className="decision-row-meta home-sector-evidence"><small>{safeText(item.last_verified_trade_date)}</small></div><ChevronRight size={15}/>
       </button>
     })}</div>:<div className="decision-empty">本期没有正式排名的板块。</div>}
   </section>
  </div>

  <IntradayReplay/>
  <div className="decision-bottom"><span>复盘记录仅在本机查看，不参与当期研判。</span><button onClick={()=>onSection('trends')}>查看完整研究池 <ArrowRight size={14}/></button></div>
 </div>;
}

function Trends({registry,trendHandoff,selected,setSelected}){
 const [sortMode,setSortMode]=useState('state');
 const [detailView,setDetailView]=useState('summary');
 const rows=rankedIndustryTrendRows(registry,trendHandoff,sortMode);
 const officialCount=rows.filter(x=>x.priorityRank!=null).length;
 const focus=rows.find(i=>i.trend_name===selected?.trend_name)||rows[0];
 const confirmedCount=rows.filter(row=>row.market_state==='趋势确认').length;
 const detailTabs=[{id:'summary',label:'研判'},{id:'evidence',label:'证据'},{id:'history',label:'状态'},{id:'crossday',label:'跨日'}];
 return <><PageIntro title="板块趋势优先榜" desc="默认按市场状态排序，同状态内遵循正式名次。" date={registry?.trade_date}/>
  <div className="buy-summary trend-summary" aria-label="板块趋势发布概况">
   <div className="buy-stat-card buy-stat-ready"><div className="buy-stat-heading"><span className="buy-stat-icon"><Target size={15}/></span><span className="buy-stat-title">正式优先</span></div><div className="buy-stat-value"><strong>{officialCount}</strong><small>个</small></div><p>来自正式趋势榜单名次</p></div>
   <div className="buy-stat-card buy-stat-covered"><div className="buy-stat-heading"><span className="buy-stat-icon"><Layers size={15}/></span><span className="buy-stat-title">研究池方向</span></div><div className="buy-stat-value"><strong>{rows.length}</strong><small>个</small></div><p>仅含本轮研究方向</p></div>
   <div className="buy-stat-card trend-stat-confirmed"><div className="buy-stat-heading"><span className="buy-stat-icon"><Activity size={15}/></span><span className="buy-stat-title">趋势确认</span></div><div className="buy-stat-value"><strong>{confirmedCount}</strong><small>个</small></div><p>正式研究池内已确认方向</p></div>
  </div>
  <div className="two-pane trend-workspace"><section className="panel"><PanelHead title="板块排序" aside={<span className="count-chip">{rows.length} 个方向</span>}/>
   {rows.length?<TrendTable trends={rows} onSelect={setSelected} selected={focus} sortMode={sortMode} onSort={setSortMode}/>:<Empty title="暂无趋势数据" detail="等待正式趋势池发布"/>}
  </section>
  <section className="panel inspector inspector-tall sector-detail-pane" aria-label="板块详情">
   <div className="sector-detail-head"><div><strong>{focus?.trend_name||'选择板块'}</strong><span>{safeText(focus?.lifecycle_status)} · {focus?.last_verified_trade_date||'—'}</span></div><ResearchState value={focus?.market_state}/></div>
   <div className="sector-detail-tabs" role="group" aria-label="板块详情内容">
    {detailTabs.map(tab=><button key={tab.id} type="button" className={detailView===tab.id?'active':''} aria-pressed={detailView===tab.id} onClick={()=>setDetailView(tab.id)}>{tab.label}</button>)}
   </div>
   <div className="sector-detail-body" role="region" aria-label={detailTabs.find(tab=>tab.id===detailView)?.label+'详情'}>
    {(detailView==='summary'||detailView==='evidence'||detailView==='history')&&<TrendInspector item={focus} view={detailView}/>}
    {detailView==='crossday'&&<div className="sector-crossday-inset"><p className="muted">正式行业状态历史</p><HistoryStrip events={focus?.state_history}/></div>}

   </div>
  </section>
  </div>
 </>;
}
function PageIntro({title,desc,date}){return <div className="page-intro"><div><h1>{title}</h1><p>{desc}</p></div>{date&&<div className="asof"><Clock3 size={14}/><span>数据交易日 <strong>{date}</strong></span></div>}</div>}
function predictionZone(item){
 const p=item?.prediction,z=p?.prediction_zone;
 return p?.prediction_status==='AVAILABLE'&&Array.isArray(z)&&z.length===2&&z.every(x=>typeof x==='number'&&Number.isFinite(x)&&x>0)&&z[0]<=z[1]?z:null;
}
function predictionLabel(item){const z=predictionZone(item);return z?`${fixed(z[0],3)} – ${fixed(z[1],3)}`:'预测缺失';}
function BuyInspector({item}){
 if(!item)return <Empty title="选择一只候选股票" detail="查看已发布预测、选择依据与反证"/>;
 return <div className="detail-content buy-inspector buy-inspector--compact">
  <div className="detail-hero"><h2>{item.company_name}<span className="company-code">{item.code}</span></h2><div className="detail-badges"><Badge>TOP1</Badge><ResearchState value={item.market_state}/></div></div>
  <div className="buy-inspector-reference"><div><span>历史收盘参考价</span><strong>{fixed(item.current_price)}</strong></div><div><span>趋势阶段</span><strong>{safeText(item.trend_phase)}</strong></div></div>
  <div className={predictionZone(item)?'buy-inspector-zone':'buy-inspector-zone is-unavailable'}><span>下一交易日预测买入区间 · 仅供参考</span><strong>{predictionLabel(item)}</strong></div>
  <div className="buy-inspector-explanation"><strong>选择理由</strong><p>{safeText(item.selection_reason)}</p></div>
  <div className="buy-inspector-explanation"><strong>最强反证</strong><p>{safeText(item.strongest_counter)}</p><strong>证伪条件</strong><p>{safeText(item.falsifier)}</p></div>
  <div className="buy-inspector-caution"><CircleAlert size={14}/><span>预测不授权交易；盘中独立判断。{!predictionZone(item)?' 缺失原因：'+safeText(item.prediction?.reason):''}</span></div>
 </div>;
}
function Buy({buy,selected,setSelected,status,archivedBuy,hasEmptyTrendHandoff}){
 const items=rankedBuyRows(asArray(buy?.items));
 const [filter,setFilter]=useState('全部'),[query,setQuery]=useState(''),[group,setGroup]=useState('全部板块');
 const markets=[...new Set(items.map(i=>i.trend_name).filter(Boolean))];
 const shown=items.filter(i=>(filter==='全部'||(predictionZone(i)?'有预测':'缺预测')===filter)&&(group==='全部板块'||i.trend_name===group)&&`${i.company_name||''}${i.code||''}`.includes(query));
 const focus=shown.find(i=>i.code===selected?.code)||shown[0];
 return <>
  <PageIntro title="趋势买点观察" desc="正式 TOP1 与下一交易日预测区间；不构成交易指令。" date={buy?.trade_date}/>
   {!buy&&<div className="buy-inspector-caution" role="status"><CircleAlert size={14}/><span>{hasEmptyTrendHandoff?'最新趋势交接没有合格确认行业，本轮不发布股票买点榜。':'最新正式趋势交接与股票买点结果尚未匹配，不能将旧名单作为当期信号。'}{archivedBuy?.trade_date?' 最近一份历史买点榜日期：'+archivedBuy.trade_date+'（仅为历史记录）。':''}</span></div>}
  <div className="buy-summary" aria-label="趋势买点发布状态">
   <div className="buy-stat-card buy-stat-ready">
    <div className="buy-stat-heading"><span className="buy-stat-icon"><Check size={15}/></span><Badge>有预测</Badge></div>
    <div className="buy-stat-value"><strong>{items.filter(i=>!!predictionZone(i)).length}</strong><small>只</small></div>
    <p>已生成参考区间</p>
   </div>
   <div className="buy-stat-card buy-stat-wait">
    <div className="buy-stat-heading"><span className="buy-stat-icon"><Clock3 size={15}/></span><Badge>缺预测</Badge></div>
    <div className="buy-stat-value"><strong>{items.filter(i=>!predictionZone(i)).length}</strong><small>只</small></div>
    <p>保留有效研究对象</p>
   </div>
   <div className="buy-stat-card buy-stat-covered">
    <div className="buy-stat-heading"><span className="buy-stat-icon"><Layers size={15}/></span><span className="buy-stat-title">正式覆盖</span></div>
    <div className="buy-stat-value"><strong>{items.length}</strong><small>只</small></div>
    <p>已发布研究标的</p>
   </div>
  </div>
  <div className="two-pane buy-workspace">
   <section className="panel">
    <PanelHead title="正式候选列表" aside={<span className="count-chip">{shown.length} 只</span>}/>
    <div className="table-controls">
     <div className="search"><Search size={16}/><input placeholder="名称或股票代码" value={query} onChange={e=>setQuery(e.target.value)}/></div>
     <SelectMenu value={filter} onChange={setFilter} label="按预测可用性筛选" options={['全部','有预测','缺预测']} className="ui-select--compact"/>
    </div>
    <div className="buy-trend-filter">
     <div className="buy-trend-filter-title"><SlidersHorizontal size={16}/><strong>切换板块</strong><span>{group==='全部板块'?'查看全部趋势买点':'已按板块筛选'} · {shown.length} 只</span></div>
     <SelectMenu value={group} onChange={setGroup} label="选择趋势板块" options={['全部板块',...markets]} className="ui-select--group" leadingIcon={Layers}/>
    </div>
    {items.length?<div className="table-wrap">
     <table className="data-table"><thead><tr><th>股票 / 代码</th><th>来源板块</th><th>研究对象 / 选择依据</th><th>参考价</th><th>预测区间</th><th/></tr></thead>
      <tbody>{shown.map(item=><tr key={item.code} className={focus?.code===item.code?'row-selected':''} onClick={()=>setSelected(item)}>
       <td><strong>{item.company_name}</strong><small className="mono">{item.code}</small></td>
       <td className="soft-text">{item.trend_name}</td>
       <td className="buy-attention-cell"><strong>TOP1</strong><small>{safeText(item.selection_reason)}</small></td>
       <td className="mono">{fixed(item.current_price)}</td><td>{predictionLabel(item)}</td><td><ChevronRight size={16}/></td>
      </tr>)}</tbody>
     </table>
     {!shown.length&&<Empty title="筛选后无候选" detail="尝试切换预测状态或板块" icon={Search}/>}
    </div>:<Empty title="买点榜尚未发布" detail={`数据状态：${formatSource(status.buyHandoff)}`}/>}
    <div className="table-footer">保留正式发布顺序；每个行业的 TOP1 独立研究，预测仅供参考 <span>交易日 {buy?.trade_date||'—'}</span></div>
   </section>
   <section className="panel inspector inspector-tall buy-detail-pane" aria-label="趋势买点详情"><BuyInspector item={focus}/></section>
  </div>
 </>;
}

// Order by actionable evidence first, while keeping missing data distinct from safe observations.
const portfolioPriority = {unverified:0,missing:1,ready:2};
function PortfolioPlan({position,assessment}){
 const levels=assessment.levels||[];
 return <div className="portfolio-tab-content portfolio-plan-compact">
  <div className="portfolio-signal"><span>计划状态</span><strong>{assessment.label}</strong></div>
  {levels.length>0?<div className="portfolio-levels">{levels.map((line,i)=>{
   const action=line.action?(line.action==='减仓'?'计划减仓 '+line.quantity+' 股':'计划清仓剩余'):null;
   return <div className="portfolio-level-row" key={line.name+'-'+i}>
    <div><span>{line.name}</span><strong>{fixed(line.price,2)} <small>元</small></strong></div>
    <div><span>{action||'观察阈值'}</span><small>{assessment.basis}</small></div>
   </div>;
  })}</div>:<div className="portfolio-empty-rule"><ShieldAlert size={17}/><span>{position.planIssue||'尚无可用的结构化退出规则。'}</span></div>}
  {position.riskPlan&&<div className="portfolio-plan-meta">
   <span>生效 {position.riskPlan.effectiveDate||'—'}</span><span>判断依据 · {position.riskPlan.basis==='close'?'日线收盘':position.riskPlan.basis||'待核验'}</span>
  </div>}
 </div>;
}
function PortfolioEvidence({position,assessment}){
 return <div className="portfolio-tab-content">
  {assessment.detail&&<p className="portfolio-rule-description">{assessment.detail}</p>}
  {position.riskPlan?.notes&&<div className="portfolio-plan-note"><strong>计划备注</strong><p>{position.riskPlan.notes}</p></div>}
  {position.issues.length>0&&<div className="portfolio-evidence-issue"><strong>成交数据待核对</strong><p>{position.issues.join('；')}</p></div>}
  {position.planIssue&&<div className="portfolio-evidence-issue"><strong>风控计划状态</strong><p>{position.planIssue}</p></div>}
 </div>;
}
function PortfolioTrades({position}){
 const trades=position.trades||[];
 return <div className="portfolio-tab-content">
  <div className="portfolio-trade-summary"><span>已登记成交流水</span><strong>共 {position.recordCount} 条</strong></div>
  {trades.length?<div className="portfolio-trades">{trades.slice().reverse().map((trade,index)=><div className="portfolio-trade" key={String(trade.date)+'-'+index}>
   <div><strong>{trade.date||'日期待核对'}</strong><small className={trade.kind==='buy'?'portfolio-buy':trade.kind==='sell'?'portfolio-sell':''}>{trade.kind==='buy'?'买入':trade.kind==='sell'?'卖出':'类型待核对'}</small></div>
   <div><strong>{trade.quantity==null?'股数待核对':trade.quantity.toLocaleString('zh-CN')+' 股'}</strong><small>成交价 {fixed(trade.price,3)} 元</small></div>
  </div>)}</div>:<div className="portfolio-no-evidence">暂无可显示的已登记成交记录。</div>}
  <p className="portfolio-trades-foot">按登记交易日期倒序展示，不推断同日交易先后；成本与持仓股数仍由原有核算逻辑计算。</p>
 </div>;
}
function Portfolio({data,status}){
 const {positions,recordCount,invalidCount}=data;
 const ok=status.airtable==='OK';
 const [expandedCode,setExpandedCode]=useState(null);
 const [listFilter,setListFilter]=useState('all');
 const rows=useMemo(()=>positions.map(position=>({position,assessment:holdingPlan(position)}))
   .sort((a,b)=>portfolioPriority[a.assessment.state]-portfolioPriority[b.assessment.state]),[positions]);
 const attentionCount=rows.filter(row=>row.assessment.state==='missing').length;
 const unknownCount=rows.filter(row=>row.assessment.state==='unverified').length;
 const unverifiedCount=invalidCount+positions.filter(position=>!position.verified).length;
 const filtered=rows.filter(row=>listFilter==='all'||row.assessment.state===listFilter);
 const costs=positions.filter(p=>p.verified&&typeof p.costValue==='number'&&Number.isFinite(p.costValue)).map(p=>p.costValue);
 const changeFilter=value=>{setListFilter(value);setExpandedCode(null)};
 return <div className="portfolio-page">
  <div className="portfolio-title-row"><div><h1>我的持仓</h1><p>查看登记持仓、退出规则和交易记录。</p></div><div className="portfolio-title-asof"><ShieldCheck size={15}/> 私有成交记录 · 只读</div></div>
  {!ok?<section className="panel monitor-empty"><Empty title="Airtable 尚未接通网站" detail={status.airtable==='NOT_CONFIGURED'?'在 Vercel 设置 AIRTABLE_TOKEN、AIRTABLE_BASE_ID、AIRTABLE_TABLE_ID 后即可读取。':'当前状态：'+formatSource(status.airtable)+'；不会将读取失败解释为没有持仓。'} icon={Database}/></section>:<>
   <div className="portfolio-summary-strip" aria-label="持仓概况">
    <div className="portfolio-summary-primary"><span><Wallet size={14}/>已核实持仓</span><strong>{positions.filter(p=>p.verified).length}<small> 只</small></strong><p>登记净持仓大于零</p></div>
    <div className={attentionCount?'portfolio-summary-alert':''}><span><ShieldAlert size={14}/>计划待完善</span><strong>{attentionCount}<small> 只</small></strong><p>计划缺失或需核对</p></div>
    <div className="portfolio-summary-cost"><span><Database size={14}/>登记剩余成本估算</span><strong>{costs.length?'¥ '+costs.reduce((a,b)=>a+b,0).toLocaleString('zh-CN',{maximumFractionDigits:0}):'—'}</strong><p>非市值或盈亏</p></div>
   </div>
   <div className="portfolio-data-note"><LockKeyhole size={14}/><span>{recordCount} 条成交登记 · {unverifiedCount?unverifiedCount+' 条/只数据待核验 · ':''}盘中结论见私有报告 · 不展示未经核实的实时收益</span></div>
   {positions.length?<section className="portfolio-board" aria-label="持仓清单">
    <div className="portfolio-board-heading"><div><h2>持仓清单</h2><p>优先显示待核验持仓和计划；选择股票展开计划。</p></div><span>{rows.length} 只在持</span></div>
    <div className="portfolio-board-toolbar" role="group" aria-label="持仓筛选">
     <button type="button" className={listFilter==='all'?'is-active':''} aria-pressed={listFilter==='all'} onClick={()=>changeFilter('all')}>全部 <b>{rows.length}</b></button>
     <button type="button" className={listFilter==='missing'?'is-active':''} aria-pressed={listFilter==='missing'} onClick={()=>changeFilter('missing')}>计划待完善 <b>{attentionCount}</b></button>
     <button type="button" className={listFilter==='unverified'?'is-active':''} aria-pressed={listFilter==='unverified'} onClick={()=>changeFilter('unverified')}>持仓待核验 <b>{unknownCount}</b></button>
    </div>
    <div className="portfolio-grid-labels" aria-hidden="true"><span>股票</span><span>登记股数</span><span>剩余均价</span><span>触发依据</span><span>退出观察位</span><span>计划状态</span><span/></div>
    <div className="portfolio-grid-list">
     {filtered.map(({position:p,assessment})=>{
      const open=expandedCode===p.code;
      const level=assessment.levels[0];
      return <div className={'portfolio-grid-item'+(open?' is-open':'')} key={p.code}>
       <button type="button" className="portfolio-grid-row" aria-expanded={open} aria-controls={'holding-detail-'+p.code} onClick={()=>setExpandedCode(open?null:p.code)}>
        <span className="portfolio-stock-id"><strong>{p.name}</strong><small>{p.code}</small></span>
        <span className="portfolio-cell" data-label="登记股数"><strong>{p.shares==null?'待核验':p.shares.toLocaleString('zh-CN')}</strong><small>{p.shares==null?'':'股'}</small></span>
        <span className="portfolio-cell" data-label="剩余均价"><strong>{fixed(p.avgCost,3)}</strong><small>元</small></span>
        <span className="portfolio-cell" data-label="触发依据"><strong>{assessment.basis||'—'}</strong></span>
        <span className="portfolio-cell portfolio-exit-preview" data-label="退出观察位"><strong>{level?fixed(level.price,2)+' 元':'待完善'}</strong><small>{level?.name||'未录入可判定规则'}</small></span>
        <span className={'portfolio-status portfolio-status-'+(assessment.state==='ready'?'normal':'unknown')}>{assessment.label}</span>
        <span className="portfolio-row-toggle">{open?<ChevronUp size={17}/>:<ChevronDown size={17}/>}</span>
       </button>
       {open&&<div className="portfolio-inline-detail" id={'holding-detail-'+p.code}>
        <div className="portfolio-inline-head"><h3>退出计划</h3></div>
        <PortfolioPlan position={p} assessment={assessment}/>
        <div className="portfolio-secondary-accordions">
         <details><summary><ShieldAlert size={16}/> 规则依据与说明 <ChevronDown size={15}/></summary><PortfolioEvidence position={p} assessment={assessment}/></details>
         <details><summary><Clock3 size={16}/> 成交记录 · {p.recordCount} 笔 <ChevronDown size={15}/></summary><PortfolioTrades position={p}/></details>
        </div>
       </div>}
      </div>;
     })}
     {!filtered.length&&<div className="portfolio-list-empty">当前筛选下没有对应持仓。</div>}
    </div>
   </section>:<section className="panel"><Empty title="没有可核实的在持股票" detail={invalidCount?'仍有代码缺失的记录需要人工核验。':'已成功读取 Airtable，目前无可核实净持仓。'} icon={Wallet}/></section>}
  </>}
 </div>;
}

function Login({login,loading,error,setupError}) {
 const [password,setPassword]=useState('');
 const [showPassword,setShowPassword]=useState(false);
 return <div className="login-minimal">
  <aside className="login-minimal-visual" aria-label="识势">
   <div className="login-minimal-brand">
    <span className="login-minimal-brandmark"><img src="/wordmark.svg" alt="识势 w.x."/></span>
    <span>识势</span>
   </div>
   <div className="login-minimal-art" aria-hidden="true">
    <svg viewBox="0 0 900 760" preserveAspectRatio="xMidYMid slice" fill="none">
     <defs>
      <linearGradient id="login-minimal-line" x1="0" y1="1" x2="1" y2="0"><stop offset="0" stopColor="#8299C9" stopOpacity=".05"/><stop offset=".48" stopColor="#A8BAE0" stopOpacity=".54"/><stop offset="1" stopColor="#DDE6F8" stopOpacity=".95"/></linearGradient>
      <linearGradient id="login-minimal-fill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#92A9D6" stopOpacity=".19"/><stop offset="1" stopColor="#92A9D6" stopOpacity="0"/></linearGradient>
      <linearGradient id="login-minimal-arc" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#B5C7E8" stopOpacity=".34"/><stop offset="1" stopColor="#8198CA" stopOpacity="0"/></linearGradient>
     </defs>
     <g stroke="#A9BADB" strokeOpacity=".095" strokeWidth="1"><path d="M0 128 H900 M0 248 H900 M0 368 H900 M0 488 H900 M0 608 H900 M0 728 H900"/><path d="M96 0 V760 M216 0 V760 M336 0 V760 M456 0 V760 M576 0 V760 M696 0 V760 M816 0 V760"/></g>
     <g stroke="url(#login-minimal-arc)" strokeWidth="1.25" opacity=".85"><circle cx="762" cy="169" r="234"/><circle cx="762" cy="169" r="315"/><circle cx="762" cy="169" r="404"/><path d="M365 169 H900 M762 -36 V576"/></g>
     <rect x="340" y="195" width="592" height="370" rx="22" stroke="#B2C3E4" strokeOpacity=".16" strokeWidth="1.3"/>
     <path d="M360 238 H908 M360 342 H908 M360 446 H908 M450 210 V550 M580 210 V550 M710 210 V550 M840 210 V550" stroke="#B2C3E4" strokeOpacity=".095" strokeDasharray="3 7"/>
     <path d="M-30 638 C91 617 148 643 239 578 S354 609 448 493 S565 507 653 389 S767 380 940 215 L940 745 L-30 745 Z" fill="url(#login-minimal-fill)"/>
     <path d="M-30 638 C91 617 148 643 239 578 S354 609 448 493 S565 507 653 389 S767 380 940 215" stroke="url(#login-minimal-line)" strokeWidth="3.1" strokeLinecap="round"/>
     <path d="M-30 700 C108 678 186 702 282 659 S400 671 496 595 S653 631 751 520 S852 535 940 453" stroke="#829BCB" strokeOpacity=".19" strokeWidth="1.4"/>
     <path d="M-30 573 C110 545 187 585 268 508 S392 526 479 431 S629 433 719 312 S852 319 940 151" stroke="#A1B6DD" strokeOpacity=".15" strokeWidth="1.2"/>
     <g fill="#D6E0F4" stroke="#334764" strokeWidth="3"><circle cx="448" cy="493" r="5.5"/><circle cx="653" cy="389" r="5.5"/><circle cx="823" cy="331" r="5.5"/></g>
     <path d="M448 493 H562 M653 389 H758" stroke="#AABEE2" strokeOpacity=".32" strokeDasharray="3 5"/>
     <g stroke="#CAD6ED" strokeOpacity=".18"><path d="M340 217 V195 H362 M910 543 V565 H888"/></g>
    </svg>
   </div>
   <div className="login-minimal-tagline"><span className="login-minimal-rule"/><h2>辨趋势之真伪，<br/><strong>顺市场之大势。</strong></h2></div>
  </aside>
  <main className="login-minimal-panel">
   <div className="login-minimal-mobilebrand"><img src="/favicon.svg" alt="" aria-hidden="true"/><span>识势</span></div>
   <p className="login-minimal-mobiletagline">辨趋势之真伪，顺市场之大势。</p>
   <section className="login-minimal-content" aria-labelledby="login-title">
    <div className="login-minimal-card">
     <div className="login-minimal-cardbody">
      <div className="login-minimal-cardhead"><div><span className="login-minimal-heading-rule" aria-hidden="true"/><h1 id="login-title">欢迎回来</h1></div><span className="login-minimal-cardicon"><ShieldCheck size={21} strokeWidth={1.6} aria-hidden="true"/></span></div>
      <form className="login-minimal-form" onSubmit={e=>{e.preventDefault();login(password)}}>
       <label htmlFor="pass">访问密码</label>
       <div className="login-minimal-field">
        <LockKeyhole size={18} aria-hidden="true"/>
        <input id="pass" value={password} onChange={e=>setPassword(e.target.value)}
         placeholder="请输入访问密码" type={showPassword?'text':'password'} autoComplete="current-password"
         minLength={1} required/>
        <button type="button" className="login-minimal-toggle" onClick={()=>setShowPassword(p=>!p)}
         aria-label={showPassword?'隐藏密码':'显示密码'} aria-pressed={showPassword}>
         {showPassword?<EyeOff size={18}/>:<Eye size={18}/>}
        </button>
       </div>
       {error&&<p className="login-minimal-error" role="alert"><CircleAlert size={15}/>{error}</p>}
       <button type="submit" className="login-minimal-submit" disabled={loading||!!setupError}>
        <span>{loading?'正在验证…':'进入工作台'}</span><span className="login-minimal-submit-arrow"><ArrowRight size={18} aria-hidden="true"/></span>
       </button>
      </form>
      {setupError&&<div className="login-minimal-warning" role="alert">站点尚未配置密码或会话密钥，请先完成部署配置。</div>}
     </div>
    </div>
   </section>
  </main>
 </div>;
}

export default function App(){
 const [authenticated,setAuthenticated]=useState(null),[setupError,setSetupError]=useState(false),[loginError,setLoginError]=useState(''),[loadingLogin,setLoadingLogin]=useState(false),[payload,setPayload]=useState(null),[section,setSection]=useState('overview'),[menu,setMenu]=useState(false),[selectedTrend,setSelectedTrend]=useState(null),[selectedBuy,setSelectedBuy]=useState(null);
 const fetchData=useCallback(async()=>{try{const response=await fetch('/api/data',{cache:'no-store'});if(response.status===401){setAuthenticated(false);setPayload(null);return;}if(!response.ok)throw new Error(`数据接口 HTTP ${response.status}`);setPayload(await response.json());}catch(e){setPayload(old=>old?{...old,fetchError:e.message}:{datasets:{},status:{},fetchError:e.message});}},[]);
 useEffect(()=>{let live=true;fetch('/api/auth',{cache:'no-store'}).then(async r=>{const j=await r.json();if(live){setAuthenticated(Boolean(j.authenticated));setSetupError(j.error==='SITE_NOT_CONFIGURED');}}).catch(()=>{if(live)setAuthenticated(false)});return()=>{live=false}},[]);
 useEffect(()=>{if(authenticated)fetchData()},[authenticated,fetchData]);
 const login=async password=>{setLoadingLogin(true);setLoginError('');try{const r=await fetch('/api/auth',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password})});if(!r.ok){setLoginError(r.status===503?'服务器尚未配置访问密钥':'密码错误或服务不可用');return;}setAuthenticated(true)}catch{setLoginError('服务暂时无法连接')}finally{setLoadingLogin(false)}};
 const logout=async()=>{try{await fetch('/api/auth',{method:'DELETE'})}finally{setAuthenticated(false);setPayload(null);setSection('overview')}};
 const datasets=payload?.datasets||{}, status=payload?.status||{};
 const registryDay=datasets.registry?.trade_date;
 const trendHandoff=datasets.trendHandoff;
 const handoffSignals=trendHandoff?.signals;
 const activeHandoff=Boolean(registryDay&&trendHandoff?.trade_date===registryDay&&
   Array.isArray(handoffSignals)&&handoffSignals.length>0&&
   handoffSignals.every(x=>x.market_state==='趋势确认'));
 const activeBuy=activeHandoff&&datasets.buyHandoff?.schema_version==='trend_buy_handoff_v3'&&datasets.buyHandoff?.trade_date===registryDay?
   datasets.buyHandoff:null;
 const ledger=useMemo(()=>summarizeTrades(datasets.airtable),[datasets.airtable]);
 const portfolio=useMemo(()=>attachRiskPlans(ledger,datasets.riskPlans,status.riskPlans),[ledger,datasets.riskPlans,status.riskPlans]);
 if(authenticated===null)return <div className="boot-screen"><img className="brand-wordmark" src="/wordmark.svg" alt="识势 w.x."/><div className="spinner"/></div>;
 if(!authenticated)return <Login login={login} loading={loadingLogin} error={loginError} setupError={setupError}/>;
 return <div className="app-shell">
  <Sidebar section={section} onSection={setSection} openMenu={menu} setOpenMenu={setMenu} status={status}/>
  <div className="main-shell"><Header section={section} openMenu={menu} setOpenMenu={setMenu} logout={logout}/>
   <main className="main-content">
    {payload?.fetchError&&<div className="fetch-warning"><CircleAlert size={17}/>{payload.fetchError}，展示上次成功加载的数据。</div>}
    {!payload?<Skeleton/>:<div className="view-enter" key={section}>
     {section==='overview'&&<Overview registry={datasets.registry} trendHandoff={datasets.trendHandoff} buy={activeBuy} portfolio={portfolio} status={status} onSection={setSection}/>}
     {section==='trends'&&<Trends registry={datasets.registry} trendHandoff={datasets.trendHandoff} selected={selectedTrend} setSelected={setSelectedTrend}/>}
     {section==='buy'&&<Buy buy={activeBuy} archivedBuy={datasets.buyHandoff} hasEmptyTrendHandoff={trendHandoff?.trade_date===registryDay&&Array.isArray(handoffSignals)&&handoffSignals.length===0} selected={selectedBuy} setSelected={setSelectedBuy} status={status}/>}
     {section==='portfolio'&&<Portfolio data={portfolio} status={status}/>}
     {section==='validation'&&<TrendValidation/>}
    </div>}
    <footer className="main-footer"><span>w.x. · 识势</span><span>{payload?.receivedAt?`页面读取于 ${fmtTime(payload.receivedAt)}`:'等待同步'}</span></footer>
   </main>
  </div>
 </div>;
}
