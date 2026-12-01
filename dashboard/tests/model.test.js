import test from 'node:test';
import assert from 'node:assert/strict';
import {summarizeTrades,fixed,rankedIndustryTrendRows,rankedBuyRows,seriesDirection,statusTone,trendEvents,assessHoldingRisk,evaluateExitCondition,normalizeRiskPlans,attachRiskPlans,focusSnapshotValid,focusQuote,focusNodePrices,focusDailyBars,focusBoard,focusIndustryBoard} from '../src/model.js';
import {focusFixture} from './focusFixture.js';

function row(code,kind,qty,price,day,extras={}) {return {'股票代码':code,'操作类型':kind,'实际成交股数':qty,'价格（元）':price,'交易日期':day,'交易标的': '测试股票',...extras};}
test('买入、加仓、卖出移动加权成本正确',()=>{
  const a=summarizeTrades([row('603659','首仓',500,22.1,'2026-10-08'),row('603659','加仓',200,21.94,'2026-10-09'),row('603659','卖出',300,22.30,'2026-10-10')]);
  assert.equal(a.positions[0].shares,400);
  assert.ok(Math.abs(a.positions[0].avgCost - (500*22.1+200*21.94)/700)<0.001);
});
test('同日买卖顺序模糊，不计算估算成本',()=>{
 const p=summarizeTrades([row('000001','买入',400,10,'2026-10-08'),row('000001','卖出',100,11,'2026-10-08')]).positions[0];
 assert.equal(p.shares,300);assert.equal(p.avgCost,null);
});
test('股数冲突需标待核验，不能推断已清仓',()=>{
 const p=summarizeTrades([row('000001','买入',100,10,'2026-10-08'),row('000001','卖出',150,11,'2026-10-09')]).positions[0];
 assert.equal(p.verified,false);assert.equal(p.shares,null);
});
test('不认识的操作和缺日期均不推断空仓',()=>{
 const p=summarizeTrades([row('000002','未知',100,10,'2026-10-08')]).positions[0];assert.equal(p.verified,false);
});
test('完整清仓不列为在持',()=>{
 const p=summarizeTrades([row('000001','买入',100,10,'2026-10-08'),row('000001','卖出',100,11,'2026-10-09')]);assert.equal(p.positions.length,0);
});
test('记录代码不合规不作为持仓',()=>{const p=summarizeTrades([row('abc','买入',100,10,'2026-10-08')]);assert.equal(p.invalidCount,1)});
test('缺失价格不产生假数值',()=>assert.equal(fixed(null),'—'));



test('买点榜 READY 在 WAIT 之前，同状态内保留正式 rank，且不更改源数组',()=>{
 const items=[
  {code:'1',status:'WAIT',rank:1},{code:'2',status:'READY',rank:8},
  {code:'3',status:'WAIT',rank:2},{code:'4',status:'READY',rank:3},
  {code:'5',status:'OTHER',rank:0},{code:'6',status:'READY'}
 ];
 const ranked=rankedBuyRows(items);
 assert.deepEqual(ranked.map(x=>x.code),['4','2','6','1','3','5']);
 assert.deepEqual(items.map(x=>x.code),['1','2','3','4','5','6']);
 assert.deepEqual(rankedBuyRows(null),[]);
});

test('A 股折线只按同指标首末有效点判断红涨绿跌',()=>{
 assert.equal(seriesDirection([{value:20},{value:21}]),'rise');
 assert.equal(seriesDirection([{value:20},{value:19}]),'fall');
 assert.equal(seriesDirection([{value:20},{value:20}]),'neutral');
 assert.equal(seriesDirection([{value:20}]),'neutral');
 assert.equal(seriesDirection([{value:null},{value:20}]),'neutral');
 assert.equal(seriesDirection([{ratio:.43},{ratio:.61}],'ratio'),'rise');
});
test('研究状态分别对应确认、候选、观察、扩散和衰弱语义',()=>{
 assert.equal(statusTone('趋势确认'),'rise');
 assert.equal(statusTone('趋势扩散'),'rise');
 assert.equal(statusTone('候选趋势'),'candidate');
 assert.equal(statusTone('观察'),'watch');
 assert.equal(statusTone('分歧'),'caution');
 assert.equal(statusTone('减弱'),'fall');
 assert.equal(statusTone('READY'),'ready');
 assert.equal(statusTone('WAIT'),'neutral');
});


test('近五次趋势核验按交易日排序、不补缺失日期、末次同日记录优先',()=>{
 const rows=trendEvents({state_history:[
 {trade_date:'2026-10-09',to:'观察',reason:'收盘维持'},
 {trade_date:'2026-09-30',to:'趋势确认'},
 {trade_date:'2026-10-09',to:'候选趋势',reason:'最新核验'},
 {trade_date:'invalid',to:'趋势确认'},
 {trade_date:'2026-10-08',to:'候选趋势'}]},5);
 assert.deepEqual(rows.map(x=>x.trade_date),['2026-09-30','2026-10-08','2026-10-09']);
 assert.equal(rows.at(-1).market_state,'候选趋势');
 assert.equal(rows.at(-1).reason,'最新核验');
});
test('高优先级风险状态和分歧不会与正常状态混用',()=>{
 assert.equal(statusTone('衰退预警'),'fall');
 assert.equal(statusTone('高潮/衰退'),'fall');
 assert.equal(statusTone('分歧'),'caution');
 assert.equal(statusTone('趋势确认'),'rise');
 assert.equal(statusTone('候选趋势'),'candidate');
});



const today='2026-10-12';
const sampleTrade=(code,quantity,price)=>row(code,'首仓',quantity,price,today);
const riskRow=(code,first,action='清仓剩余',extras={})=>({
 '股票代码':code,'股票名称':'测试股票','计划状态':{name:'生效'},'生效日期':today,
 '首道退出价格':first,'首道退出动作':{name:action},'触发依据':{name:'日线收盘'},...extras
});
function owned(code='600988',plans=[riskRow(code,39.50)],shares=400){
 const portfolio=summarizeTrades([sampleTrade(code,shares,40.475)]);
 return attachRiskPlans(portfolio,plans,'OK',today).positions[0];
}
function monitor(price=39.28){return focusFixture(today,{'600988':price});}
test('交易流水继续单独计算净持仓与加权成本，退出计划不改变持仓股数',()=>{
 const trade=summarizeTrades([
  sampleTrade('601212',2000,5.70),
  row('601212','加仓',2000,5.54,today)
 ]);
 const joined=attachRiskPlans(trade,[
  riskRow('601212',5.48,'减仓',{
   '首道减仓股数':2000,'最终退出价格':5.35,
   '最终退出动作':{name:'清仓剩余'}
  })
 ],'OK',today);
 assert.equal(joined.positions[0].shares,4000);
 assert.ok(Math.abs(joined.positions[0].avgCost-5.62)<0.0001);
 assert.equal(joined.positions[0].riskPlan.firstQuantity,2000);
});
test('赤峰黄金39.50元结构化收盘线优先，盘中走弱只是辅助证据',()=>{
 const p=owned();
 const result=assessHoldingRisk(p,monitor(),'2026-10-12');
 assert.equal(result.rule.state,'close_pending');
 assert.equal(result.rule.levels[0].price,39.5);
 assert.match(result.label,/39.50/);
 assert.match(result.label,/待收盘确认/);
 assert.equal(result.state,'pending');
 assert.ok(result.evidence.some(x=>x.includes('盘中走弱')));
 assert.ok(result.evidence.some(x=>x.includes('相对所属行业')));
});
test('淮北矿业预警价15.88与收盘退出线15.70分开处理',()=>{
 const p=owned('600988',[
  riskRow('600988',15.70,'清仓剩余',{'预警价格':15.88})
 ],500);
 const a=assessHoldingRisk(p,monitor(15.82),today);
 assert.equal(a.rule.state,'warning_only');
 assert.equal(a.rule.levels.length,2);
 assert.equal(a.rule.levels[0].kind,'warning');
 assert.equal(a.rule.levels[1].price,15.7);
 assert.equal(a.state,'warning');
 assert.doesNotMatch(a.label,/盘中走弱/);
});
test('白银有色多级退出计划直接用数字和股数，不从备注提取',()=>{
 const p=owned('601212',[
  riskRow('601212',5.48,'减仓',{
   '首道减仓股数':2000,'最终退出价格':5.35,
   '最终退出动作':'清仓剩余','策略说明':'备注写5.99元并不构成退出线。'
  })
 ],4000);
 assert.equal(p.riskPlan.firstQuantity,2000);
 const missing=assessHoldingRisk(p,monitor(5.3),today);
 assert.equal(missing.state,'not_covered');
 assert.equal(missing.rule.state,'await_price');
 assert.deepEqual(missing.rule.levels.map(x=>x.price),[5.48,5.35]);
 assert.equal(missing.rule.levels[0].quantity,2000);
 assert.ok(missing.rule.detail.includes('5.35'));
 assert.doesNotMatch(missing.rule.detail,/5\.99/);
});
test('两级价格盘中均低于时展示最终退出（但日线必须收盘确认）',()=>{
 const p=owned('600988',[riskRow('600988',5.48,'减仓',{
  '首道减仓股数':200,'最终退出价格':5.35,
  '最终退出动作':'清仓剩余'
 })],400);
 const r=assessHoldingRisk(p,monitor(5.30),today);
 assert.equal(r.rule.state,'close_pending');
 assert.deepEqual(r.rule.levels.map(x=>x.observation),['below','below']);
 assert.match(r.label,/最终退出价5.35/);
 assert.match(r.rule.detail,/拟清仓剩余/);
 assert.notEqual(r.state,'triggered');
});
test('只在明确选择盘中触发依据且存在有效READY快照时提示触及，不代表成交',()=>{
 const p=owned('600988',[riskRow('600988',40,'清仓剩余',{'触发依据':'盘中'})]);
 const result=assessHoldingRisk(p,monitor(39.28),today);
 assert.equal(result.rule.state,'intraday_touched');
 assert.equal(result.state,'triggered');
 assert.match(result.rule.detail,/不代表已委托或成交/);
 const safe=assessHoldingRisk(p,monitor(40.20),today);
 assert.equal(safe.rule.state,'intraday_not_touched');
});
test('规则缺失或结构化表不可用时，绝不回退到旧文字字段',()=>{
 const trade=summarizeTrades([sampleTrade('600988',400,40.475)].map(x=>({
  ...x,'失效条件':'【收盘确认】首道退出线39.50元，卖出400股'
 })));
 const missing=attachRiskPlans(trade,[],'OK',today).positions[0];
 assert.equal(missing.planState,'missing');
 assert.equal(evaluateExitCondition(missing,39.28).state,'no_plan');
 assert.match(assessHoldingRisk(missing,monitor(),today).label,/退出计划待录入/);
 const unavailable=attachRiskPlans(trade,null,'HTTP_500',today).positions[0];
 assert.equal(unavailable.planState,'unavailable');
 assert.match(assessHoldingRisk(unavailable,monitor(),today).label,/数据源不可用/);
});
test('同股票多条生效计划须拦截，不自动选择价格较低的一条',()=>{
 const trade=summarizeTrades([sampleTrade('600988',400,40.475)]);
 const plans=[riskRow('600988',39.5),riskRow('600988',37.2)];
 const p=attachRiskPlans(trade,plans,'OK',today).positions[0];
 assert.equal(p.planState,'invalid');
 assert.equal(p.riskPlan,null);
 assert.match(p.planIssue,/多条生效/);
});
test('超额减仓、首道已清仓仍配置最终退出、逆序阈值和无生效日期均拦截',()=>{
 const base=summarizeTrades([sampleTrade('601212',400,5.7)]);
 const check=extra=>attachRiskPlans(base,[riskRow('601212',5.48,'减仓',extra)],'OK',today).positions[0];
 assert.equal(check({'首道减仓股数':500}).planState,'invalid');
 assert.equal(check({'首道减仓股数':200,'最终退出价格':5.49,'最终退出动作':'清仓剩余'}).planState,'invalid');
 assert.equal(check({'首道减仓股数':200,'生效日期':''}).planState,'invalid');
 const p=attachRiskPlans(base,[riskRow('601212',5.48,'清仓剩余',{
  '最终退出价格':5.35,'最终退出动作':'清仓剩余'
 })],'OK',today).positions[0];
 assert.equal(p.planState,'invalid');
});
test('停用、待核验、未来生效计划不能用于正式风险判断',()=>{
 const base=summarizeTrades([sampleTrade('600988',400,40.475)]);
 for(const status of ['待核验','停用']){
  const p=attachRiskPlans(base,[riskRow('600988',39.5,'清仓剩余',{'计划状态':status})],'OK',today).positions[0];
  assert.equal(p.planState,'missing');
 }
 const future=attachRiskPlans(base,[riskRow('600988',39.5,'清仓剩余',{'生效日期':'2026-10-13'})],'OK',today).positions[0];
 assert.equal(future.planState,'invalid');
});
test('过期行情、DEGRADED采样、未覆盖池不会模拟当前退出触发',()=>{
 const p=owned();
 const old=monitor();old.trade_date='2026-10-09';
 assert.equal(assessHoldingRisk(p,old,today).state,'stale');
 const quality=monitor();quality.stocks.sh600988.core_gate='MINUTE_UNAVAILABLE';
 assert.equal(assessHoldingRisk(p,quality,today).state,'not_covered');
 const noSymbol=owned('600985',[riskRow('600985',15.7)],500);
 assert.equal(assessHoldingRisk(noSymbol,monitor(),today).state,'not_covered');
 const verify=assessHoldingRisk({...p,verified:false},monitor(),today);
 assert.equal(verify.state,'unverified');
});


test('持仓详情只展示登记流水中可核验的成交字段，不推断缺失数据',()=>{
 const p=summarizeTrades([
  row('603659','首仓',500,22.1,'2026-10-08'),
  row('603659','加仓',200,21.94,'2026-10-09'),
  row('603659','卖出',300,22.3,'2026-10-10')
 ]).positions[0];
 assert.equal(p.shares,400);
 assert.deepEqual(p.trades.map(t=>[t.date,t.kind,t.quantity,t.price]),[
  ['2026-10-08','buy',500,22.1],['2026-10-09','buy',200,21.94],['2026-10-10','sell',300,22.3]
 ]);
 const pending=summarizeTrades([row('000002','未知',100,null,'2026-10-08')]).positions[0];
 assert.equal(pending.verified,false);
 assert.equal(pending.trades[0].kind,null);
 assert.equal(pending.trades[0].price,null);
});

test('独立SW3展示为主题 - 行业且不借用主题盘中快照',()=>{
 const registry={
  trade_date:'2026-11-23',
  trends:[{
   trend_name:'白色家电',market_state:'候选趋势',trend_state:'T1',lifecycle_status:'有效',
   industry_assessments:[
    {industry_code:'S330102',industry_name:'空调',market_state:'趋势确认',
     benefit_level:'CORE',evidence_trade_date:'2026-11-23',market_reason:'空调多日确认',
     industry_lifecycle:{episodes:[{d123_stage:'D2',d123_decision:'CONFIRMED',d123_decision_trade_date:'2026-11-17',
       state_history:[{trade_date:'2026-11-23',to:'趋势确认'}]}]}},
    {industry_code:'S330106',industry_name:'冰洗',market_state:'观察',
     benefit_level:'DIRECT',evidence_trade_date:'2026-11-23',market_reason:'冰洗走势转弱',
     industry_lifecycle:{episodes:[{d123_stage:'D3',d123_decision:'NOT_CONFIRMED',
       state_history:[{trade_date:'2026-11-23',to:'观察'}]}]}},
   ],
  }],
 };
 const handoff={signals:[{trend_name:'白色家电',rank:1,industry_codes:['S330102']}]};
 const broadThemeMonitor={'白色家电':[{scan_at:'2026-11-23T10:00:00+08:00',data_quality:'READY',up_ratio:0.5}]};
 const items=rankedIndustryTrendRows(registry,handoff,'state');
 assert.deepEqual(items.map(x=>x.trend_name),['白色家电 - 空调','白色家电 - 冰洗']);
 assert.deepEqual(items.map(x=>x.market_state),['趋势确认','观察']);
 assert.deepEqual(items.map(x=>x.priorityRank),[1,null]);
 assert.equal(items[0].theme_market_state,'候选趋势');
 assert.equal(items[0].industry_code,'S330102');
 assert.equal(items[1].d123_decision,'NOT_CONFIRMED');
 assert.deepEqual(rankedIndustryTrendRows({trends:[{trend_name:'旧主题',market_state:'趋势确认'}]},handoff),[]);
});

test('11月20日旧正式账本按三级行业展示但不伪造独立D1阶段',()=>{
 const registry={trade_date:'2026-11-20',trends:[{
   trend_name:'白色家电',lifecycle_status:'有效',trend_state:'T1',
   market_state:'候选趋势',last_verified_trade_date:'2026-11-20',
   industry_assessments:[{industry_code:'S330102',industry_name:'空调',
      market_state:'趋势确认',market_reason:'归档原始判断'}]
 }]};
 const rows=rankedIndustryTrendRows(registry,{signals:[]});
 assert.equal(rows[0].trend_name,'白色家电 - 空调');
 assert.equal(rows[0].market_state,'趋势确认');
 assert.equal(rows[0].legacyIndustryStatus,true);
 assert.equal(rows[0].d123_stage,null);
 assert.equal(rows[0].priorityRank,null);
});

test('当前快照同日校验、真实计划点、前复权日K与代理分开显示',()=>{
 const x=focusFixture();
 assert.equal(focusSnapshotValid(x,today),true);
 assert.equal(focusQuote(x,'600988',today).price,39.28);
 assert.deepEqual(focusNodePrices(x,'600988',today).map(p=>p.slot),[1,2,3,4]);
 assert.equal(focusDailyBars(x,'600988',today).length,5);
 assert.equal(focusBoard(x,'600988',today).taxonomy,'tencent_SW2_parent_proxy_not_SW3');
 assert.equal(focusIndustryBoard(x,'黄金',today).name,'黄金代理');
 assert.equal(focusIndustryBoard(x,'其他行业',today),null);
 assert.equal(focusQuote(x,'600988','2026-10-13'),null);
 assert.equal(focusQuote({...x,mode:'SHADOW'},'600988',today),null);
 assert.equal(focusQuote({...x,research_only:false},'600988',today),null);
 assert.equal(focusQuote({...x,schema_version:2,result_kind:'a_share_intraday_focus_shadow',mode:'SHADOW',production_eligible:false},'600988',today),null);
 x.stocks.sh600988.components.tencent_quote.data.received_at=today+'T14:29:00+08:00';
 assert.equal(focusQuote(x,'600988',today),null);
});
test('缺失计划时点不得补造；无效行情不触发风险计划',()=>{
 const x=focusFixture();
 x.stocks.sh600988.components.minute.data.points.splice(1,1);
 assert.deepEqual(focusNodePrices(x,'600988',today).map(p=>p.slot),[1,3,4]);
 x.stocks.sh600988.core_gate='QUOTE_CONFLICT';
 assert.equal(focusQuote(x,'600988',today),null);
 assert.equal(assessHoldingRisk(owned(),x,today).state,'not_covered');
});

test('现行三级行业排名只认正式路由名次，不给未上榜行业造排名',()=>{
 const registry={trends:[{trend_name:'主题',market_state:'趋势确认',industry_assessments:[
  {industry_code:'S1',industry_name:'甲',market_state:'观察'},
  {industry_code:'S2',industry_name:'乙',market_state:'趋势确认'},
  {industry_code:'S3',industry_name:'丙',market_state:'失效'}
 ]}]};
 const handoff={signals:[{trend_name:'主题',rank:1,industry_codes:['S2']}]};
 const rows=rankedIndustryTrendRows(registry,handoff,'state');
 assert.deepEqual(rows.map(x=>[x.industry_code,x.priorityRank]),[['S2',1],['S1',null]]);
});
