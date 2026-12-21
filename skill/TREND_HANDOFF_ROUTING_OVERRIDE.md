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

公司工作集的完整读取与冻结按[主协议](TREND_BUY_CANONICAL.md)第2节第3步执行。

---

## 2. Routing 规则

1. `scripts/validate_theme_handoff_routes.py#check_theme_routes` 调用 `scripts/validate_trend_publication_pair.py`，对照同一交易日的 `research/trend_registry.json` 核验 `research/trend_handoff.json` 的主题、名次、行业范围、周期和健康度。空交接按主协议第2节处理。
2. 按信号原序接收全部已解析的三级行业代码和名称，逐一核对同日行业索引。交接范围由[趋势榜主协议](TREND_REGISTRY_PROTOCOL.md)第3.3节确定。行业身份或状态不符时阻断，不在下游重新判定。
3. 若存在人工行业名称别名，它只允许帮助展示或辅助查找，不具有新增行业代码、修改已确认受益范围或放宽正式交接资格的权力。
4. 数据生产层的Universe以 `data/research/company_industry_index.json` 生成；研究阶段以完成日期及覆盖校验的 `data/low_risk/index.json`、各行业manifest与声明的全部parts为公司事实权威。
5. Manifest的 `universe_company_codes` 必须与所有parts的公司身份、顺序、总数严格一致。
6. index存在性、公司数量及异常状态按第3节处理；日期/manifest/parts校验失败属于数据错误，停止该行业研究，按主协议阻断正式发布。
7. 同一三级行业命中多个主题时，按行业代码合并为一个研究组，每家公司只研究一次，保留全部来源。公司事实的归属主题优先选取已确认核心范围包含该行业的主题，同等条件按 `episode_id` 升序确定。预筛、个股研究和报告共用 `routes_by_industry`，主题顺序和保护等级不决定归属。保护状态的引用按[买点榜主协议](TREND_BUY_CANONICAL.md)第3.2节“主题健康度与保护状态”执行。

---

## 3. Unresolved / Empty 语义

- handoff 行业映射成功，且 materialized index 明确 company_count == 0：
  `NO_UNIVERSE_MEMBER`（正式路由阻断；不得视为合法零信号或预筛后的空候选组）
- 行业有公司但预筛后无合格候选时，空组及原因统一按[买点榜主协议](TREND_BUY_CANONICAL.md)第5节第2项记录。
- 本轮handoff提供的三级行业代码无法与同日正式Registry及有效index共同核验（包括代码缺失于有效index）时：
  `ROUTING_UNRESOLVED`（数据错误，必须BLOCK；**不得通过人工alias、名称猜测或外围概念代码绕过确认/受益Gate**）

---

## 4. 输出给 canonical flow

Routing 只输出：

- routed industry codes / names
- universe_company_codes
- 每家公司对应的 trend_name / trend_state / market_state 来源上下文
