# 全球日报采集执行契约

业务以[正式日报协议](./GLOBAL_TREND_RESEARCH_PROTOCOL.md)为准。

- Cloudflare 每天北京时间07:40、19:40触发 main 的 global-digest-source-research.yml，模型07:45、19:45启动。现有信源、行情、日程、调度和市场口径保持不变。恒生、日经225、KOSPI优先Yahoo最近有效完成交易日的日K，东方财富日K备用；跳过未完成日K的空值，通过独立交易日校验选取有效历史日K，涨跌幅采用同源相邻交易日。
- Python 仅处理现有 RSS 提供的 description，清洗并保留最多300字符，优先完整句段，标明来源描述、截断或仅标题。无描述时保留标题链接；不回退 content:encoded，不抓取文章正文，不判断语义价值。材料并非已核实事实。不得打印原文、上传临时文件或另建资讯历史库。来源使用条件仍适用；不能把300字符或个人研究目的当作自动获得公开转载许可。
- 沿用 xwan008/a-market-data 的 main/research/global_digest_latest.json（schema_version=3），每期整体覆盖。现有行情、热榜、日程、来源状态、current_window_feed_candidates、unverified_feed_clues 字段不变，候选新增 research_material、related_news，顶层新增 material_coverage。只将本期所需字段交接给模型；未定日期线索仅保留索引。保留来源、链接和发布时间。Git历史可能保留旧版本；当前公开仓库的材料并非私有。生产发布须遵守来源适用条件。
- 模型调用 GitHub fetch_file（repository_full_name=xwan008/a-market-data、ref=main、path=research/global_digest_latest.json），解析 result.content，核验 schema_version=3、edition.date/session、cutoff_at、prepared_at、material_coverage 与来源状态。按六个资讯方向与来源分批取得全部当期标题、链接及可用短材料，核对返回数量。行情涨跌幅用change_pct；日程核对中国与国际覆盖。不得使用其他期次代替。
- 一次分批轻度筛选、归类、合并事件、提炼事实及观点；URL和标题相同可合并但保留来源，不同主题共用URL不得视为重复。没有可用短描述时允许跳过或据明确标题标注报道线索，不冒称已核实正文。无需固定收录数、50篇正文预算、强制补查或多级筛选。模型只读，不主动搜索、不触发或轮询采集、不写入仓库。
- PR只读测试按生产路径运行真实采集、规范化与JSON生成，检查材料长度、候选计数与内容一致性，只输出聚合统计，不提交实际资讯、不上传artifact。上线前以真实当期数据验证采集、交接、模型读取和五栏日报输出；不增加信源、存储服务、仓库或模型API。 
