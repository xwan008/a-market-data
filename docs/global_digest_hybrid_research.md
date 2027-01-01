# 全球日报采集实现说明

业务以[日报协议](../skill/GLOBAL_TREND_RESEARCH_PROTOCOL.md)为准，交接以[采集执行契约](../skill/GLOBAL_DIGEST_COLLECTOR_CONTRACT.md)为准。

Cloudflare → Actions → Python采集及规范化 → 单个本期JSON → 模型筛选、研究和发布。

| 模块 | 职责 |
| --- | --- |
| global_digest_source_probe.py | 采集并记录来源、时间和错误 |
| global_digest_calendars.py | 美国 BEA、Census 零售和 ISM 核心数据，欧日英议息日历。与 source_probe 中的中美来源共用七天窗口 |
| global_digest_calendar_backups.py | 对美国日程缺口按月合并查询丰业银行、FRED 和 OMB。JOLTS 另查 SignalStack 与 EconomicData 并交叉核验。 |
| global_digest_calendar_tools.sh | 实采时按需安装 Poppler 的 pdftotext，安装失败只跳过 OMB。 |
| global_digest_calendar_recovery.py | 按指标月份或日历恢复缺口、处理冲突，生成独立的 48 小时缓存。 |
| global_digest_snapshot_research.py | 规范化行情、资讯、日程 |
| global_digest_session_review.py | 仅选择最近完成的交易日 |
| global_digest_news.py | 华尔街见闻 RSS、凤凰新闻和联合早报公开元数据、统计局公告发布时刻和摘要。固定入口，同站链接，限制请求数量和时间 |
| global_digest_selection.py | 对六家限额来源（含虎嗅）去重、按信息价值排序、统计每个来源的淘汰原因。只在筛选后生成引用编号 |
| global_digest_research_material.py | 删除重复标题前缀，短材料最多 300 字符，保留关联链接 |
| global_digest_model_handoff.py | 打包当期原始索引、行情、日程、缺口及来源，记录每个来源筛选前后的发布时间范围 |
| global_digest_research_budget.py | 保留原编号，按来源分组后跨组装批，生成可直接读取的 feed[i] 和对应的 [条数,字符数]。研究预算版本 2，视图目标 65000，全轮硬上限 80000 字符 |
| .github/workflows/global-digest-source-research.yml | 组织采集，覆盖最新JSON |

每期从当次采集结果生成 `research/global_digest_latest.json`（schema_version=3）。发布后读回比对此次写入的文件。上期文件缺失、损坏或超出预算均不影响本期采集。信源和备用路径见[采集程序](../scripts/global_digest_source_probe.py)与[日程模块](../scripts/global_digest_calendars.py)，当期实际覆盖以快照为准。采集和研究覆盖独立于最终展示数量。

生产只从 `research/global_digest_calendar_cache.json` 获取未过期日程证据，缺失或无法校验时从空缓存启动。与当期快照同时提交并回读。明细只包含日程，按原核验时间过期，模型无须读取缓存文件。核验范围、来源优先级和复核顺序见采集执行契约。

## 验证

- PR 只用独立测试数据和本轮实采结果，核验规范化、材料长度、候选覆盖、批次、预算和日程精度。统计局、华尔街见闻、凤凰新闻和联合早报分别核验筛选前的有效数据、覆盖计数和时间窗口，有可用文章但窗口内无新增可通过，整个来源不可用时实采检查失败。生产任务仍按来源独立降级。只输出聚合统计，不提交实际资讯、不上传 artifact。
- 编辑规则变更用真实当期快照另做只读试排。核对同一事件是否跨栏重复、引用与原编号是否对应、行情与日程是否完整。首先呈现核心研判，用可验证的条件解释判断变化。检查材料少、无新增或局部受限时是否按协议简写。采集测试无法判断成稿质量。
