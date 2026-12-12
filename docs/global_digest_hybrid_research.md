# 全球日报采集实现说明

业务以[日报协议](../skill/GLOBAL_TREND_RESEARCH_PROTOCOL.md)为准，交接以[采集执行契约](../skill/GLOBAL_DIGEST_COLLECTOR_CONTRACT.md)为准。

Cloudflare → Actions → Python来源采集 → 规范化 → RSS全文/文章正文预抓取 → 内容质量分级 → 单个本期JSON → 模型离线研究 → 状态审计与发布。

| 模块 | 职责 |
| --- | --- |
| global_digest_source_probe.py | 采集行情、RSS、热榜、日程及来源诊断；保留RSS description和content:encoded |
| global_digest_snapshot_research.py | 规范化行情、资讯候选、热榜和日程，确定窗口与来源映射 |
| global_digest_session_review.py | 仅选择最近完成的交易日 |
| global_digest_model_handoff.py | 打包本期行情、候选、热榜、日程和缺口 |
| global_digest_article_content.py | 有界预抓取当前窗口文章正文，提取并质量分级为FULL_TEXT、SUMMARY_ONLY或UNAVAILABLE |
| global_digest_execution_state.py | 校验模型研究阶段、证据引用和发布门禁 |
| global-digest-source-research.yml | 组织采集、正文处理、快照发布和回读验证 |

生产交付为research/global_digest_latest.json（schema_version=3），包含行情、资讯候选、正文内容、热榜、日程、来源状态、内容质量统计和数据缺口。模型不联网搜索、不打开文章URL、不补充快照外信息，只分析本期采集内容。

文章抓取不是网页可访问性探测：每篇都必须经过正文提取和质量检测。SOURCE_PROBE_OK只表示入口可访问；FULL_TEXT表示取得达到门槛的正文；SUMMARY_ONLY表示只有合格摘要；UNAVAILABLE表示无可用内容。正文抓取失败按来源、HTTP错误和方向统计，供采集侧修复。

每个资讯方向最多预抓取10篇当前窗口RSS文章，六方向的实际候选量由各采集源决定；热榜是公众讨论信号，不等同于事件正文。若某方向内容不足，模型报告覆盖不足，不通过外部搜索补齐。
