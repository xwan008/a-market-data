# 已退役消费者｜旧版跨日数据生产说明（仅历史兼容）

本文件仅描述旧版数据结构和归档机制，保留供旧代码维护及审计。当前 `A股盘中深度研判` 唯一生效规则为 [INTRADAY_FOCUS_UPGRADE_DRAFT.md](INTRADAY_FOCUS_UPGRADE_DRAFT.md)。以下旧版字段、七日窗口及 state 迁移规则不得作为当前 focus SHADOW 的决策规则、数据来源或写入权限。

The GitHub Actions snapshot builder materializes **optional** historical references
directly into research/intraday_market_snapshot.json, the historical live input of the retired monitor, alongside its former
research/intraday_monitor_state.json. Neither file is a current focus SHADOW input.

- trends[*].history_context.seven_day: median current-constituent returns and
  positive-constituent ratio over **seven completed return intervals** through
  source_trend_buy_trade_date (eight valid closing observations). Coverage and
  sample sizes must accompany any conclusion. These are not benchmark-relative
  returns. The snapshot does not publish board five_day or twenty_day metrics.
- trend_buy_stocks[*].seven_day: individual seven-session return using the same
  eight-valid-close convention and prior close baseline as the board. An unavailable window is null. The materialized company technical history provides separate structural context.
- trends[*].history_context.previous_trade_day: last successfully persisted
  intraday board scan from that **exact** preceding handoff trade date. It is
  **not** the official close, and same_industry_codes must be true before direct
  breadth comparisons. No previous day available means null, not a guess.
- trend_buy_stocks[*].history_context: established multi-session stock K-line
  structure from validated, materialized industry parts, with the independently verified seven-session return provided as a separate field.
- trend_buy_stocks[*].previous_trade_day_monitor: separate prior-day observed
  stock execution state when the same code was monitored that day.
- research/intraday_crossday_archive.json: bounded 30-date rolling archive of
  the last persisted intraday scans. On a new day, snapshot generation archives
  the outgoing dated monitor state before today's monitor resets it.

**Never** populate previous_state, previous_structure_momentum,
previous_entry_action, previous_holding_action, or any stock previous_* from
cross-day context. They remain **same-day**, earlier and already persisted only.
Don't call the previous last scan an official closing observation; don't
classify a same-day deterioration solely from prior-day history. Cross-day
history is corroborating context, not a substitute for the live snapshot or
freshness/coverage gates.

History failure is optional enrichment: expose errors and coverage in snapshot
validation, but don't fabricate past states or suppress otherwise valid live
market data.
