# 全球日报采集执行契约

业务以[正式日报协议](./GLOBAL_TREND_RESEARCH_PROTOCOL.md)为准。

- Cloudflare 每天北京时间07:40、19:40触发 main 的 global-digest-source-research.yml，模型07:45、19:45启动。原有行情、日程、调度和市场口径保持不变。恒生、日经225、KOSPI优先Yahoo最近有效完成交易日的日K，东方财富日K备用；跳过未完成日K的空值，通过独立交易日校验选取有效历史日K，涨跌幅采用同源相邻交易日。
- Python 读取 RSS 并清洗短材料，每篇最多300字符，优先完整句段，标明来源描述、截断或仅标题；不抓取文章全文，不判断语义价值。临时处理文件不发布、不上传artifact、不打印材料原文。
- 沿用 main 的 research/global_digest_latest.json，每期覆盖，schema_version=3。包含行情、热榜、日程、来源状态、current_window_feed_candidates、unverified_feed_clues。候选包含标题、来源、链接、发布时间、research_material、material_status及可用关联链接。只有公开再使用依据明确且匹配来源规则的描述才能进入公开JSON；其他来源仅保留资讯索引及关联链接。不得将覆盖文件等同于清除Git历史。来源规则及政策链接见 scripts/global_digest_research_material.py，未确认规则默认仅标题。
- 模型调用 GitHub fetch_file（repository_full_name=xwan008/a-market-data、ref=main、path=research/global_digest_latest.json），解析 result.content，检查 schema_version=3、edition.date/session、cutoff_at、prepared_at 及来源状态是否与本期一致。行情涨跌幅使用 change_pct；按来源与六个资讯方向分批读取候选，一次完成筛选和事实提炼。完全相同URL和标题可合并展示但保留各来源；不同主题共用入口URL不得合并。无固定收录数、50篇正文预算、强制补查或多级筛选。
- 仅标题、关联链接和未确认发布时间的线索不冒充已阅读正文或已核实事实。日程检查中国与国际覆盖，信源及材料缺口如实披露。不主动联网补查，不触发或轮询采集，不写入仓库。
- PR测试只做离线回归和真实RSS只读统计，不发布生产数据。上线前检查各方向短材料实际供给；如果现有来源因使用权限限制基本只能交接标题，不应将本方案视为满足短材料研究目标，暂缓合并并明确缺口。
