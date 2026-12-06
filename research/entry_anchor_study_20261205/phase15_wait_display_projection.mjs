// Research-only; caller must validate formal envelope, date/run/blob, quote and minute data.
// Not a production state machine. Do not infer trade action from price touches.
export function present(row,pairedFormal){
  const upstream=row.upstream??row.status;
  const scenarios=(row.scenarios??[]).map(s=>{
    const valid=s.kind!=="no_reference"&&typeof s.lo==="number"&&Number.isFinite(s.lo)&&typeof s.hi==="number"&&Number.isFinite(s.hi)&&s.lo>0&&s.hi>=s.lo;
    const reference=valid?{kind:s.kind,lo:s.lo,hi:s.hi}:null;
    const risk=s.riskGate==="REWARD_TOO_LOW"?"原假设赔率不足":s.riskGate==="OVERHEAD_UNKNOWN"?"原假设上方阻力未确定":s.riskGate==="ARITHMETIC_ONLY_PASS"?"仅算术风险通过，仍需独立确认":s.kind==="observation_point"?"仅观察价，非已确认入场区间":!valid?"无已核验参考":null;
    if(!valid)return {mode:s.mode,reference,observation:"无有效参考",risk};
    if(!pairedFormal||row.core!=="CORE_VALID")return {mode:s.mode,reference,observation:"暂无同日有效盘中证据",risk};
    const evidence=s.firstMinuteIn?"分钟价格在区间内":s.firstMinuteCross&&s.dayRangeOverlap?"相邻分钟价格跨越参考":s.dayRangeOverlap?"累计高低价覆盖参考":null;
    const position=s.currentIn?"当前报价在参考内":s.currentBelow?"当前报价低于参考":s.currentAbove?"当前报价高于参考":"当前报价未知";
    return {mode:s.mode,reference,observation:evidence?"已见价格触及或跨越证据":"截至快照未见触达证据",evidence,firstEvidenceAt:s.firstMinuteIn??s.firstMinuteCross??null,position,risk};
  });
  return {upstream,scenarios,independentAction:"未提供独立当轮研判结果",notTradeAuthorization:true};
}
