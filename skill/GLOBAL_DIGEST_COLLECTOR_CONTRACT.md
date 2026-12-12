# 全球日报采集执行契约

业务以[正式日报协议](./GLOBAL_TREND_RESEARCH_PROTOCOL.md)为准。

## 调度与只读边界

- Cloudflare 每天北京时间07:40、19:40触发 main 的 global-digest-source-research.yml，模型07:45、19:45启动。
- Python采集、规范化和正文预抓取后覆盖 main 的 research/global_digest_latest.json，仅保留本期数据；PR运行只执行离线测试，不触发实时采集。
- 本任务不改变现有调度时间、Cloudflare触发方式或其他任务。
- 采集失败时保留局部可用数据并明确记录缺口；不因单一资讯来源失败丢弃整个快照。

## 采集与内容处理流水线

1. `global_digest_source_probe.py`：采集行情、RSS、热榜、官方日程及来源诊断。RSS解析必须保留description与content:encoded，不能只留下标题和链接。
2. `global_digest_snapshot_research.py`：规范化行情、资讯候选、热榜和日程，确定窗口、交易日和来源映射。
3. `global_digest_model_handoff.py`：整理本期可用行情、资讯候选、公众讨论、日程和缺口。
4. `global_digest_article_content.py`：对各方向当前窗口RSS候选按每方向最多10篇进行正文预抓取；优先使用RSS全文，其次请求文章HTML并提取article/main段落、JSON-LD articleBody和meta摘要。并发数、超时、响应大小和文本长度均有上限。每篇必须输出FULL_TEXT、SUMMARY_ONLY或UNAVAILABLE状态、提取方式、正文长度、内容哈希、最终URL、抓取时间及失败原因。
5. 工作流将内容就绪快照写入`research/global_digest_latest.json`，schema_version=3，并回读验证提交结果。

正文质量定义：
- FULL_TEXT：有效正文不少于600字符。
- SUMMARY_ONLY：全文不足时，RSS或页面摘要不少于180字符。
- UNAVAILABLE：正文及合格摘要均不可用。
- 页面返回200不代表正文可用；标题/导航/验证码/登录页不能计为正文。
- HTTP错误、超时、内容类型不支持、响应过大和提取内容不足分别记录，不允许用标题冒充正文。

## 交接给模型

模型读取 `research/global_digest_latest.json`（schema_version=3），解析result.content并校验edition、cutoff_at、markets、gaps、current_window_feed_candidates、domestic_topic_candidates、calendar_candidates、calendar_source_status、discovery_sources、article_content和content_collection。

模型只能分析本期JSON中的内容，禁止联网搜索、浏览器打开文章、主动补查或自行找替代来源。模型研究状态机、证据等级、八方向审计及发布门禁以正式日报协议第3节为准。

采集源状态和文章内容状态必须分开：
- `SOURCE_PROBE_OK` 只表示RSS/API/榜单等入口可访问。
- `FULL_TEXT` 才表示已取得达到门槛的文章正文。
- `SUMMARY_ONLY` 仅表示存在合格摘要。
- `UNAVAILABLE` 表示正文和摘要均不可用。

热榜数据是讨论信号，不是事实来源。模型可归纳讨论热度，但不得将榜单标题当作已核实事件。模型发现正文覆盖不足时，只能在日报审计中指出采集缺口，不得外部搜索填补。

## Schema与兼容

schema_version=3是新模型交接契约。旧版schema_version=2不得作为正式日报研究输入；缺少正文内容字段时，模型必须停止正式发布并报告交接版本不兼容。市场行情既有14项定义、交易日选择、报价时间、单位及信源口径保持不变。

模型不得修改仓库、采集数据、其他任务或生产调度；不得主动触发、重跑或轮询采集。PR验证不得运行任何外部采集步骤。
