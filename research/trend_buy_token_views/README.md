# 买点榜模型输入与回读精简（研究，不上线）

原则：只优化传输；不改变原始 admission、资金来源、名单、模型协议、TOP1、价格预测、发布与盘中交接。Python 内部读取不计模型 Token。字符数不是实际 Token。

## 已明确的输入覆盖与缺口

| 模型研究所需 | 当前确定性来源 | 交接缺口 / 下一步 |
|---|---|---|
| 行业、原名单、顺序、财务来源/筛选覆盖 | prepare_trend_buy_candidates.py 生成 admission；行业路由用原 handoff | 已持久化，保留原始 SHA |
| Python预筛分项、同业相对收益、趋势持续性 | trend_buy_prescreen_core.py 的 selected_candidates、model_deep_review_packets、selection_evidence；prepare 内部生成 | admission 只保留名单和组计数，未保存这些完整事实；后续可冻结原计算输出，不再计算新排名 |
| MA20/60及斜率、3/5日及此前5日收益、相对强度、近期低点/突破、量能、回撤、收盘位置、上方阻力 | price_inputs.SelectedStockStructures.get、build_full_market_price_structure.base_metrics/phase_evidence/recent_acceptance、history_shards | 完整结构在 Python 内部，正式研究后生成临时 scoped structure；保留全部现有字段和可追溯原始逐日行情，不先裁掉历史结构 |
| 换手、个股价格、估值、累计营收及利润、现金流、财报期 | 已路由行业 low_risk parts、data/shards、经日期核验的 core_profit_refresh_latest.json；validated_core_patch | TOP5 客观财务字段可集中交接；逐项检验可用性及口径，缺项不补造 |
| 资金日序列及1/5/10/20日净额、成交额、比例、正流入天数，来源及回退尝试 | admission.fund_flow | 完整持久化，本研究无损转换；不改冻结和资金规则 |
| 相邻单季扣非同比、营收同比、增速差、实际利润、现金流质量 | 法定披露及当期可核实财报/F10；冻结累计字段不等同相邻单季 | 不应由累计数据推断。继续真实模型查询、核验和 UNKNOWN 记录；无预填虚假数值 |
| B–E公告/产业/预期/风险，重大反证与真实传导 | 当轮外部搜索；共享行业证据按协议逐股核验 | 不压缩研究范围或限制检索；不沿用昨日结论 |

TOP5 客观研究包只完成静态字段覆盖审计，尚未接入或通过独立模型对照。后续应从真实 Python 计算结果冻结全字段、核验模型可理解性并保留原始来源按需读取，不能将任何列表当证据上限。

## 两项原型

- fund_view：全 admission 无损列式视图，逐日与窗口按连续相同键集合编码，保留缺字段/null/0/false、原始数值精度、次序、来源、尝试及失败信息。编码前、还原后均调用现有资金校验，绑定原始 Git blob。原 admission 不改，研究引用路径仍使用原字段。
- publication_view：从实际冻结 commit 读取原始五类来源（含上游、索引），复用正式 handoff.project 核验含预测的完整投影、核验原始源 SHA、日期、名单、证据及组选择一致性。仅报告视图不重复载入全部原始研究矩阵，保留关键三维比较、选择理由、反证、缺口、来源和原预测。原始研究记录完整留存。此为额外只读核验，不替代正式完整工作流；未执行线上 READBACK 或 Actions 成功核验，摘要明确标记 false。正式接入时必须在原真实字节级 READBACK 成功后使用，核验当前运行及 commit，不得将旧报告用于选股。
- 回放 12/7、12/8 同版正式发布，以及12/2较大20股资金冻结（历史正式价格契约不同，仅资金回放）。CI 不发布、不修改生产文件。不声称模型判断或实际 Token 等价。
