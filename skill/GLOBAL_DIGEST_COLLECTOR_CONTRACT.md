# 全球日报采集执行契约

业务以[正式日报协议](./GLOBAL_TREND_RESEARCH_PROTOCOL.md)为准。

- Cloudflare 保持北京时间07:40、19:40触发 main 的 global-digest-source-research.yml，模型07:45、19:45启动，其他任务及调度不变。
- Python 采集、规范化后完整覆盖 main 的 research/global_digest_latest.json；PR 不写 main。只保留最新一期，不使用旧快照补齐。局部来源失败不阻断交接。恒生、日经225、KOSPI优先Yahoo已完成交易日有效日K，东方财富日K为备用；不能因未完成日K的空值丢弃有效历史日K，仍须通过独立交易日校验，涨跌幅采用同源相邻交易日。
- 模型调用 GitHub fetch_file（repository_full_name=xwan008/a-market-data、ref=main、path=research/global_digest_latest.json），解析 result.content。读取现行 JSON（schema_version=2），确认格式可读、edition.date/session 与本期一致、数据更新时间合理。直接使用 markets、gaps、current_window_feed_candidates、domestic_topic_candidates、calendar_candidates；未知时间线索 unverified_feed_clues 按需使用。行情涨跌幅使用 change_pct。
- 在工具中解析 JSON；返回行情和缺口、全部当期候选标题/链接/来源/可用时间（按六方向及来源分组，包含国内平台话题和虎嗅）及日程。候选过多时分批返回并核对数量，直至当期候选读取完成，不截断或仅取各来源前几条，不重复输出公共字段及完整原始数据。未知时间线索按需补充，不强制阅读无关旧线索。模型按正式协议先完成六方向标题初筛、去重和排序，再执行有限资讯研究、定向补查及自检；具体预算、计数方式和完成条件只以正式协议为准。
- 本期数据不可用，先独立研究资讯和日程，必要时再读一次；仍不可用则直接从正式协议的信源获取。保留可用成果，不主动触发、不提交请求文件、不轮询，不因单项数据缺口停止。模型实际完成必要研究、缺口补查及正式协议的八方向执行自检后发布；未执行与客观缺失分别处理，不将未读候选视为源不可用。
