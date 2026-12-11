# 全球日报采集执行契约

业务以[正式日报协议](./GLOBAL_TREND_RESEARCH_PROTOCOL.md)为准。

- Cloudflare 每天北京时间07:40、19:40触发 main 的 global-digest-source-research.yml，模型07:45、19:45启动。
- Python 采集、规范化后覆盖 main 的 research/global_digest_latest.json，仅保留本期数据；PR 运行仅用于回归验证。局部来源失败时交接可用数据和缺口。恒生、日经225、KOSPI优先Yahoo最近有效完成交易日的日K，东方财富日K备用；跳过未完成日K的空值，通过独立交易日校验选取有效历史日K，涨跌幅采用同源相邻交易日。
- 模型调用 GitHub fetch_file（repository_full_name=xwan008/a-market-data、ref=main、path=research/global_digest_latest.json），解析 result.content，确认 schema_version=2、edition.date/session 与本期一致及更新时间合理。读取 markets、gaps、current_window_feed_candidates、domestic_topic_candidates、calendar_candidates、calendar_source_status、discovery_sources；按需使用 unverified_feed_clues。行情涨跌幅使用 change_pct。
- 在工具中解析 JSON，按六方向和来源分组返回全部当期候选标题、链接、来源及可用时间（含国内热榜、虎嗅），同时返回行情、缺口及日程。分批返回并核对数量，直至读取完整；公共字段只返回一次。按正式协议执行研究。
- 本期数据不可用时，先独立研究资讯和日程，必要时重新读取一次；仍不可用则从正式协议的信源获取数据。模型只读已发布数据并独立补查，不触发或轮询采集任务。
