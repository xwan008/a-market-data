# A股趋势买点榜｜Trend Handoff Routing

## 1. 职责边界

本文件只负责：

```text
trend_handoff
→ resolved 三级行业
→ data/low_risk/index.json
→ routed industry manifest
→ manifest parts
→ 本轮 universe company codes
```

本文件校验行业身份并保留主题来源。交接中的核心行业范围用于核对归属，保护等级只按主协议第3.3节使用，不改变行业资格；公司过滤、预筛、业务证据和交易买点由后续流程承担。

完整数据读取、run-local working set 构造与冻结由 [主协议](TREND_BUY_CANONICAL.md) 第2节第3步统一负责。

---

## 2. Routing 规则

1. 使用 `research/trend_handoff.json` 中已经核验的**趋势确认＋独立确认受益三级行业**代码进行行业路由；只有`market_state=趋势确认`且代码来自`trend_registry.json#trends[].industry_assessments`的`CORE/DIRECT+趋势确认`集合才允许进入正式个股研究。handoff可以只包含宽主题的合格子集，绝不能把候选/观察/RELATED外围代码一起传下去；缺少确认行业时可为空，禁止借用上轮股票名单。
2. 行业身份、名称及市场状态直接沿用本轮handoff，并必须与同日已通过配对Gate的正式Registry核对；不允许在个股榜中重新计算或擅自升级板块状态。非合格路由应BLOCKED，不可用个股预测或观察标签绕过上游确认Gate。
3. 若存在人工行业名称别名，它只允许帮助展示或辅助查找，不具有新增行业代码、修改已确认受益范围或放宽正式交接资格的权力。
4. 数据生产层的Universe以 `data/research/company_industry_index.json` 生成；研究阶段以完成日期及覆盖校验的 `data/low_risk/index.json`、各行业manifest与声明的全部parts为公司事实权威。
5. Manifest的 `universe_company_codes` 必须与所有parts的公司身份、顺序、总数严格一致；完整读取一次并冻结研究工作集按主协议第2节第3步执行。
6. index存在性、公司数量及异常状态按第3节处理；日期/manifest/parts校验失败属于数据错误，停止该行业研究，按主协议阻断正式发布。
7. 同一三级行业命中多个主题时，按行业代码合并为一个研究组，每家公司只研究一次，保留全部来源。公司事实的归属主题优先选取已确认核心范围包含该行业的主题，同等条件按 `episode_id` 升序确定。预筛、个股研究、质量比较和报告共用 `routes_by_industry`，主题顺序和保护等级不决定归属。保护状态的引用按主协议第3.3节执行。

---

**零信号**：通过正式配对Gate且 `signals=[]` 时路由输出为空；最终业务处理按主协议第2节执行。有信号但路由或行情缺失属于数据错误。

## 3. Unresolved / Empty 语义

- handoff 行业映射成功，且 materialized index 明确 company_count == 0：
  `NO_UNIVERSE_MEMBER`（正式路由阻断；不得视为合法零信号或预筛后的空候选组）
- 行业有公司但后续全部被公司级硬过滤：
  `NO_ELIGIBLE_COMPANY`
- 本轮handoff提供的三级行业代码无法与同日正式Registry及有效index共同核验（包括代码缺失于有效index）时：
  `ROUTING_UNRESOLVED`（数据错误，必须BLOCK；**不得通过人工alias、名称猜测或外围概念代码绕过确认/受益Gate**）

---

## 4. 输出给 canonical flow

Routing 只输出：

- routed industry codes / names
- universe_company_codes
- 每家公司对应的 trend_name / trend_state / market_state 来源上下文

按主协议第2节第3步构造并冻结工作集。

三级行业代码只承担身份与路由功能，不重复判断行业景气。
