# 全球日报采集执行契约

业务以[正式日报协议](./GLOBAL_TREND_RESEARCH_PROTOCOL.md)为准。

- Cloudflare 保持北京时间07:40、19:40触发 main 的 global-digest-source-research.yml，模型07:45、19:45启动，其他任务及调度不变。
- Python 采集、规范化后完整覆盖 main 的 research/global_digest_latest.json；PR 不写 main。只保留最新一期，不使用旧快照补齐。局部来源失败不阻断交接。
- 模型调用 GitHub fetch_file（repository_full_name=xwan008/a-market-data、ref=main、path=research/global_digest_latest.json），解析 result.content。只检查 JSON 可读、edition.date/session 与本期一致、数据更新时间合理。直接使用 markets、gaps、current_window_feed_candidates、domestic_topic_candidates、calendar_candidates；未知时间线索 unverified_feed_clues 按需使用。可兼容旧格式：正常行情字段 change_pct_candidate，待核验旧候选只能按其实际日期和口径使用。
- 在工具中解析 JSON；优先返回行情和缺口、按六方向及来源分组的标题/链接/时间、国内平台话题和日程，分批读取避免截断，不重复输出公共字段及完整原始数据。保留有价值的实际候选，不强制阅读无关旧线索。
- 首读失败或非本期，先独立研究资讯和日程，必要时再读一次；仍不可用则直接从正式协议的信源获取。保留可用成果，不主动触发、不提交请求文件、不轮询，不因单项数据缺口停止。按正式协议发布，缺失如实标注。
