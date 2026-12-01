// Synthetic current-schema fixture: no old monitor shape or generated historical scans.
export function focusFixture(day='2026-10-12',prices={'600988':39.28},slot='14:27'){
 const stamp=day+'T'+slot+':00+08:00',received=day+'T'+slot+':20+08:00';
 const symbols=Object.keys(prices).map(code=>(code.startsWith('6')?'sh':'sz')+code);
 const stocks={},related_boards={},industries={};
 for(const sym of symbols){
  const code=sym.slice(2),price=prices[code],q={symbol:sym,name:'测试股票',quality:'LIVE',price,prev_close:41.38,change_pct:(price/41.38-1)*100,quote_at:stamp,received_at:received};
  const times=['0937','1037','1317','1427'].filter(t=>t<=slot.replace(':',''));
  stocks[sym]={core_gate:'CORE_VALID',components:{tencent_quote:{status:'ok',data:q},minute:{status:'ok',data:{quality:'LIVE',missing_minutes:[],last_minute_at:stamp,points:times.map(t=>({time:t,price}))}},daily:{status:'ok',data:{adjustment:'qfq',bars:['2026-09-25','2026-09-28','2026-09-29','2026-09-30','2026-10-09'].map(date=>({date,open:price,high:price+1,low:price-1,close:price}))}}}};
  related_boards[sym]={status:'PROXY_ONLY',taxonomy:'tencent_SW2_parent_proxy_not_SW3',data:{name:'黄金代理',board_code:'801053',source:'tencent',quality:'LIVE',quote_at:stamp,change_pct_candidate:-4}};
  industries[sym]='黄金';
 }
 return {schema_version:2,result_kind:'a_share_intraday_focus_shadow',mode:'SHADOW',production_eligible:false,trade_date:day,expected_baseline_date:'2026-10-09',slot:stamp,started_at:stamp,finished_at:received,run_id:'test-1',baseline:{status:'ok',data:{run_id:'formal-1',industries}},stocks,related_boards};
}
