export const asArray = value => Array.isArray(value) ? value : [];
export const safeText = value => value == null || value === '' ? '—' : String(value);
export const fixed = (value,digits=2) => typeof value === 'number' && Number.isFinite(value) ? value.toLocaleString('zh-CN',{minimumFractionDigits:digits,maximumFractionDigits:digits}) : '—';
export const shanghaiDay = (date = new Date()) => new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(date);
export const fmtTime = value => { if (!value) return '—'; const date = new Date(value); return Number.isNaN(date.getTime()) ? String(value) : new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(date); };
export const pct = number => typeof number === 'number' && Number.isFinite(number) ? `${number > 0 ? '+' : ''}${fixed(number)}%` : '—';
const codeOk = code => /^\d{6}$/.test(String(code || '').trim());
function operation(type) {
  const action = typeof type === 'object' && type !== null ? type.name : type;
  if (/清仓|卖出|减仓|止盈|止损/.test(String(action || ''))) return 'sell';
  if (/买入|加仓|建仓|首仓|补仓/.test(String(action || ''))) return 'buy';
  return null;
}
export function summarizeTrades(rawRecords) {
  if (!Array.isArray(rawRecords)) return {positions:[],invalidCount:0,recordCount:0};
  const byCode = new Map(); let invalidCount = 0;
  for (const record of rawRecords) {
    const code = String(record['股票代码'] || '').trim();
    if (!codeOk(code)) { invalidCount++; continue; }
    if (!byCode.has(code)) byCode.set(code,[]);
    byCode.get(code).push(record);
  }
  const positions = [];
  for (const [code, rows] of byCode) {
    rows.sort((a,b) => String(a['交易日期']||a.createdTime||'').localeCompare(String(b['交易日期']||b.createdTime||'')) || String(a.createdTime||'').localeCompare(String(b.createdTime||'')));
    let shares = 0, cost = 0, costKnown = true, valid = true;
    const reasons = [];
    const seenDates = new Map();
    for (const row of rows) {
      const kind = operation(row['操作类型']);
      const qty = Number(row['实际成交股数']);
      const price = Number(row['价格（元）']);
      const day = row['交易日期'];
      if (!day || !kind || !Number.isInteger(qty) || qty <= 0) { valid = false; reasons.push('成交日期、操作类型或股数缺失'); continue; }
      const kinds = seenDates.get(day) || new Set(); kinds.add(kind); seenDates.set(day,kinds);
      if (kind === 'buy') {
        shares += qty;
        if (Number.isFinite(price) && price > 0 && costKnown) cost += qty * price;
        else costKnown = false;
      } else {
        if (qty > shares) { valid = false; reasons.push('卖出股数大于可核实持仓'); continue; }
        if (costKnown && shares) cost -= cost / shares * qty;
        shares -= qty;
      }
    }
    if ([...seenDates.values()].some(v=>v.size > 1)) { costKnown = false; reasons.push('同日买卖顺序需核验，成本暂不估算'); }
    if (shares <= 0 && valid) continue;
    const last = rows.at(-1) || {};
    const name = rows.findLast?.(row=>row['交易标的'])?.['交易标的'] || code;
    const conditions = [...new Set(rows.map(row=>String(row['失效条件']||'').trim()).filter(Boolean))];
    // 仅映射现有成交流水字段用于持仓详情，缺失值保留为 null，不推断成交。
    const trades = rows.map(row => {
      const quantity = Number(row['实际成交股数']);
      const price = Number(row['价格（元）']);
      return {
        date: row['交易日期'] || null,
        kind: operation(row['操作类型']),
        quantity: Number.isInteger(quantity) && quantity > 0 ? quantity : null,
        price: Number.isFinite(price) && price > 0 ? price : null,
      };
    });
    positions.push({code,name,shares:valid?shares:null,avgCost:valid && costKnown && shares > 0 ? cost/shares:null,costValue:valid && costKnown && shares > 0 ? cost:null,verified:valid,issues:[...new Set(reasons)],conditions,lastDate:last['交易日期']||null,recordCount:rows.length,trades});
  }
  positions.sort((a,b)=>Number(b.verified)-Number(a.verified) || b.shares-a.shares || a.code.localeCompare(b.code));
  return {positions,invalidCount,recordCount:rawRecords.length};
}
export const formatSource = state => ({OK:'已连接',NOT_PUBLISHED:'尚未发布',NOT_CONFIGURED:'待配置',UNAUTHORIZED:'无访问权限',UNEXPECTED_SCHEMA:'结构不匹配',PAGINATION_INCOMPLETE:'分页读取未完成'}[state] || (state ? '暂不可用' : '未检查'));


// 三级行业正式状态排序独立于 handoff rank。
const MARKET_STATE_ORDER=new Map([['趋势确认',0],['候选趋势',1],['观察',2]]);
const formalNumber=value=>Number.isInteger(value)&&value>0?value:Infinity;
export function rankedBuyRows(items){
  return (Array.isArray(items)?items:[]).slice().sort((a,b)=>{
    const x=formalNumber(a?.rank),y=formalNumber(b?.rank);
    return x===y?0:x-y;
  });
}
// 板块趋势榜按申万三级行业展示，主题提供研究上下文。
export function rankedIndustryTrendRows(registry, handoff, mode='formal') {
  const priorities=new Map((Array.isArray(handoff?.signals)?handoff.signals:[])
    .filter(x=>Number.isInteger(x?.rank)&&x.rank>0&&x.trend_name)
    .map(x=>[x.trend_name,x]));
  const items=[];
  for (const theme of (Array.isArray(registry?.trends)?registry.trends:[])) {
    if (theme?.lifecycle_status==='已失效') continue;
    const assessments=Array.isArray(theme?.industry_assessments)?theme.industry_assessments:[];
    const signal=priorities.get(theme.trend_name);
    for (const assessment of assessments) {
      if (!['趋势确认','候选趋势','观察'].includes(assessment?.market_state)) continue;
      const episodes=assessment?.industry_lifecycle?.episodes;
      if(!Array.isArray(episodes)||episodes.length!==1||!episodes[0]||
         !['D1','D2','D3'].includes(episodes[0].d123_stage)||
         !['PENDING','CONFIRMED','NOT_CONFIRMED'].includes(episodes[0].d123_decision))continue;
      const episode=episodes[0];
      const isRouted=signal?.industry_codes?.includes(assessment.industry_code)===true;
      items.push({
        ...theme,
        trend_name:theme.trend_name+' - '+assessment.industry_name,
        theme_name:theme.trend_name,
        theme_market_state:theme.market_state,
        industry_code:assessment.industry_code,
        industry_names:[assessment.industry_name],
        market_state:assessment.market_state,
        industry_reason:assessment.market_reason,
        industry_benefit_reason:assessment.benefit_reason,
        state_history:Array.isArray(episode.state_history)?episode.state_history:[],
        d123_stage:episode.d123_stage||null,
        d123_decision:episode.d123_decision||null,
        d123_decision_trade_date:episode.d123_decision_trade_date||null,
        last_verified_trade_date:assessment.evidence_trade_date||theme.last_verified_trade_date,
        priorityRank:isRouted?signal.rank:null,
        prioritySubRank:isRouted?signal.industry_codes.indexOf(assessment.industry_code)+1:null,
        originalIndex:items.length,
      });
    }
  }
  const formal=(a,b)=>(a.priorityRank??Infinity)-(b.priorityRank??Infinity)
    || (a.prioritySubRank??Infinity)-(b.prioritySubRank??Infinity)
    || a.originalIndex-b.originalIndex;
  if(mode==='state')return items.sort((a,b)=>
    (MARKET_STATE_ORDER.get(a.market_state)??6)-(MARKET_STATE_ORDER.get(b.market_state)??6)||formal(a,b));
  return items.sort(formal);
}

// A 股图表语义：只比较同一指标首末两个有效数值，红涨绿跌；不足两点为中性。
export function seriesDirection(rows,field='value') {
  const values=(Array.isArray(rows)?rows:[]).map(row=>row?.[field])
    .filter(value=>typeof value==='number' && Number.isFinite(value));
  if (values.length < 2) return 'neutral';
  return values.at(-1)>values[0]?'rise':values.at(-1)<values[0]?'fall':'neutral';
}

// 研究状态与涨跌分开编码：红色仅用于趋势确认/扩散等正向描述，候选为金、观察为蓝灰。
export function statusTone(raw) {
  const value=String(raw??'').trim();
  if (/趋势确认|趋势扩散|扩散|增强|走强|上涨/.test(value)) return 'rise';
  if (/候选趋势|候选/.test(value)) return 'candidate';
  if (/观察|待复核/.test(value)) return 'watch';
  if (/分歧|修复|关注|等待确认/.test(value)) return 'caution';
  if (/失效|衰退|退化|破位|收缩|回落|转弱|下跌|减弱/.test(value)) return 'fall';
  if (value==='暂停') return 'neutral';
  return 'neutral';
}


// 研究账本中的状态核验序列，缺失交易日不补值。
export function trendEvents(trend,limit=5){
 const records=Array.isArray(trend?.state_history)?trend.state_history:[];
 const byDay=new Map();
 for(const record of records){
  if(!record || !/^\d{4}-\d{2}-\d{2}$/.test(String(record.trade_date||'')))continue;
  byDay.set(record.trade_date,{...record,market_state:record.to||null});
 }
 return [...byDay.values()].sort((a,b)=>a.trade_date.localeCompare(b.trade_date)).slice(-Math.max(1,Math.min(30,limit)));
}

// 结构化风控计划契约：价格/股数/判断时点仅来自 Airtable typed fields。
// "策略说明"和历史交易记录的"失效条件"都只用于人工阅读，决不解析成数值规则。
const selectName = raw => typeof raw==='object'&&raw!==null?raw.name:raw;
const money = value => typeof value==='number'&&Number.isFinite(value)&&value>0?value:null;
const sixDigit = value => /^\d{6}$/.test(String(value??'').trim());
const validDay = value => /^\d{4}-\d{2}-\d{2}$/.test(String(value??''));

export function normalizeRiskPlans(rawPlans, today=shanghaiDay()){
 if(!Array.isArray(rawPlans))return new Map();
 const byCode=new Map();
 for(const row of rawPlans){
  const code=String(row?.['股票代码']??'').trim();
  if(!sixDigit(code))continue;
  const status=String(selectName(row['计划状态'])??'');
  const day=String(row['生效日期']??'');
  const plan={
   id:row.id??null,code,name:String(row['股票名称']??code),
   status,effectiveDate:day,warningPrice:money(row['预警价格']),
   firstPrice:money(row['首道退出价格']),firstAction:String(selectName(row['首道退出动作'])??''),
   firstQuantity:row['首道减仓股数']??null,
   finalPrice:money(row['最终退出价格']),finalAction:String(selectName(row['最终退出动作'])??''),
   basis:String(selectName(row['触发依据'])??''),
   notes:String(row['策略说明']??'')
  };
  if(!byCode.has(code))byCode.set(code,[]);
  byCode.get(code).push(plan);
 }
 const resolved=new Map();
 for(const [code,list] of byCode){
  const active=list.filter(x=>x.status==='生效');
  if(active.length>1){
   resolved.set(code,{state:'invalid',issue:'同一股票存在多条生效计划，请停用旧版本。',plan:null});
   continue;
  }
  if(!active.length){
   resolved.set(code,{state:'missing',issue:'尚无生效的结构化退出计划。',plan:null});
   continue;
  }
  const p=active[0],issues=[];
  if(!validDay(p.effectiveDate))issues.push('生效日期缺失或格式无效');
  else if(p.effectiveDate>today)issues.push('生效日期尚未到达');
  if(!p.firstPrice)issues.push('首道退出价格必须为正数');
  if(!['减仓','清仓剩余'].includes(p.firstAction))issues.push('首道退出动作未指定');
  if(p.firstAction==='减仓'&&(!Number.isInteger(p.firstQuantity)||p.firstQuantity<=0))
   issues.push('首道减仓股数必须为正整数');
  if(p.firstAction==='清仓剩余'&&p.firstQuantity!=null)
   issues.push('清仓剩余时不应填写减仓股数');
  if((p.finalPrice===null)!==(p.finalAction===''))
   issues.push('最终退出价格与动作需要同时填写');
  if(p.finalPrice!==null){
   if(p.firstPrice!==null&&p.finalPrice>=p.firstPrice)issues.push('最终退出价须低于首道退出价');
   if(p.firstAction==='清仓剩余')issues.push('首道已清仓，不能继续设置最终退出');
   if(p.finalAction!=='清仓剩余')issues.push('当前最终退出只支持清仓剩余');
  }
  if(p.warningPrice!==null&&p.firstPrice!==null&&p.warningPrice<=p.firstPrice)
   issues.push('预警价应高于首道退出价');
  if(!['日线收盘','盘中'].includes(p.basis))issues.push('触发依据必须选择日线收盘或盘中');
  resolved.set(code,{state:issues.length?'invalid':'ready',issue:issues.join('；'),plan:p});
 }
 return resolved;
}

export function attachRiskPlans(portfolio,rawPlans,sourceStatus='OK',today=shanghaiDay()){
 const records=normalizeRiskPlans(rawPlans,today);
 return {...portfolio,positions:portfolio.positions.map(position=>{
  if(sourceStatus!=='OK')return {...position,riskPlan:null,planState:'unavailable',planIssue:'风控计划数据源暂不可用（'+formatSource(sourceStatus)+'）。'};
  const entry=records.get(position.code);
  if(!entry)return {...position,riskPlan:null,planState:'missing',planIssue:'尚未在「持仓风控计划」录入生效规则。'};
  if(entry.state!=='ready')return {...position,riskPlan:null,planState:entry.state,planIssue:entry.issue};
  const p=entry.plan;
  if(p.firstAction==='减仓'&&p.firstQuantity>position.shares)
   return {...position,riskPlan:null,planState:'invalid',planIssue:'首道拟减仓股数超过已核实净持仓，请核对交易记录和计划。'};
  return {...position,riskPlan:p,planState:'ready',planIssue:null};
 })};
}

// Display registered terms only. Price and execution checks belong to the private report.
export function holdingPlan(position){
 const plan=position?.riskPlan;
 if(!position?.verified||!Number.isInteger(position.shares)||position.shares<=0)
  return {state:'unverified',label:'持仓待核验',levels:[],detail:'请先核对登记股数。'};
 if(position.planState!=='ready'||!plan)return {
  state:'missing',levels:[],label:position.planState==='unavailable'?'风控计划数据源不可用':
    position.planState==='invalid'?'退出计划待核对':'退出计划待录入',
  detail:position.planIssue||'请核对结构化风控计划。'};
 const levels=[
  ...(plan.warningPrice!==null?[{name:'预警价',kind:'warning',price:plan.warningPrice}]:[]),
  {name:'首道退出价',kind:'exit',price:plan.firstPrice,action:plan.firstAction,
   quantity:plan.firstAction==='减仓'?plan.firstQuantity:null},
  ...(plan.finalPrice!==null?[{name:'最终退出价',kind:'final',price:plan.finalPrice,
   action:plan.finalAction}]:[])
 ];
 return {state:'ready',label:'计划已登记',levels,basis:plan.basis,
  detail:plan.basis==='日线收盘'?'按有效日线收盘确认，盘中触价仅作预警。':'盘中条件由私有监测任务核实。'};
}
