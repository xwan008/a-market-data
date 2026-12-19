import test from 'node:test';
import assert from 'node:assert/strict';
import {summarizeTrades,fixed,rankedIndustryTrendRows,rankedBuyRows,seriesDirection,statusTone,trendEvents,holdingPlan,normalizeRiskPlans,attachRiskPlans} from '../src/model.js';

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



test('买点榜只按正式发布 rank 排列，不按预测可用性排序，也不更改源数组',()=>{
 const items=[
  {code:'1',rank:3,prediction:{prediction_zone:null}},
  {code:'2',rank:1,prediction:{prediction_zone:[10,11]}},
  {code:'3',rank:2,prediction:{prediction_zone:null}},
  {code:'4'}
 ];
 const ranked=rankedBuyRows(items);
 assert.deepEqual(ranked.map(x=>x.code),['2','3','1','4']);
 assert.deepEqual(items.map(x=>x.code),['1','2','3','4']);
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
test('持仓计划只展示登记条件，不读取历史报价决定风险',()=>{
 const p=owned();
 const result=holdingPlan(p);
 assert.equal(result.state,'ready');
 assert.equal(result.basis,'日线收盘');
 assert.equal(result.levels[0].price,39.5);
 assert.equal(result.levels[0].observation,undefined);
 assert.equal(result.last,undefined);
 assert.equal(holdingPlan({...p,verified:false}).state,'unverified');
});
test('预警与两级退出保持原始价格、动作和确认依据',()=>{
 const p=owned('601212',[riskRow('601212',5.48,'减仓',{
   '首道减仓股数':200,'最终退出价格':5.35,'预警价格':5.52,
   '最终退出动作':{name:'清仓剩余'},'触发依据':{name:'盘中'}
 })]);
 const plan=holdingPlan(p);
 assert.equal(plan.basis,'盘中');
 assert.deepEqual(plan.levels.map(x=>x.price),[5.52,5.48,5.35]);
 assert.equal(plan.levels[1].action,'减仓');
 assert.equal(plan.levels[1].quantity,200);
 assert.equal(plan.levels[2].action,'清仓剩余');
});
test('规则缺失或结构化表不可用时，绝不回退到旧文字字段',()=>{
 const trade=summarizeTrades([sampleTrade('600988',400,40.475)].map(x=>({
  ...x,'失效条件':'【收盘确认】首道退出线39.50元，卖出400股'
 })));
 const missing=attachRiskPlans(trade,[],'OK',today).positions[0];
 assert.equal(missing.planState,'missing');
 assert.equal(holdingPlan(missing).state,'missing');
 assert.match(holdingPlan(missing).label,/退出计划待录入/);
 const unavailable=attachRiskPlans(trade,null,'HTTP_500',today).positions[0];
 assert.equal(unavailable.planState,'unavailable');
 assert.match(holdingPlan(unavailable).label,/数据源不可用/);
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

test('独立SW3展示为主题 - 行业并保留独立行业状态',()=>{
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
 assert.deepEqual(rankedIndustryTrendRows({trends:[{trend_name:'无行业评估主题',market_state:'趋势确认'}]},handoff),[]);
});

test('缺少独立生命周期的行业不进入正式展示',()=>{
 const registry={trade_date:'2026-11-20',trends:[{
   trend_name:'白色家电',lifecycle_status:'有效',trend_state:'T1',
   market_state:'候选趋势',last_verified_trade_date:'2026-11-20',
   industry_assessments:[{industry_code:'S330102',industry_name:'空调',
      market_state:'趋势确认',market_reason:'缺少生命周期证据'}]
 }]};
 const rows=rankedIndustryTrendRows(registry,{signals:[]});
 assert.deepEqual(rows,[]);
});

test('现行三级行业排名只认正式路由名次，不给未上榜行业造排名',()=>{
 const registry={trends:[{trend_name:'主题',market_state:'趋势确认',industry_assessments:[
  {industry_code:'S1',industry_name:'甲',market_state:'观察',industry_lifecycle:{episodes:[{d123_stage:'D1',d123_decision:'PENDING'}]}},
  {industry_code:'S2',industry_name:'乙',market_state:'趋势确认',industry_lifecycle:{episodes:[{d123_stage:'D2',d123_decision:'CONFIRMED'}]}},
  {industry_code:'S3',industry_name:'丙',market_state:'失效'}
 ]}]};
 const handoff={signals:[{trend_name:'主题',rank:1,industry_codes:['S2']}]};
 const rows=rankedIndustryTrendRows(registry,handoff,'state');
 assert.deepEqual(rows.map(x=>[x.industry_code,x.priorityRank]),[['S2',1],['S1',null]]);
});
