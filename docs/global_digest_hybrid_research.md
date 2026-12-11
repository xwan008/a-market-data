# 全球日报采集实现说明

业务以 [日报协议](../skill/GLOBAL_TREND_RESEARCH_PROTOCOL.md) 为准，交接以 [采集执行契约](../skill/GLOBAL_DIGEST_COLLECTOR_CONTRACT.md) 为准。

Cloudflare → Actions → Python采集及规范化 → 单个本期JSON → 模型筛选、研究和发布。

| 模块 | 职责 |
| --- | --- |
| global_digest_source_probe.py | 采集并记录来源、时间和错误 |
| global_digest_snapshot_research.py | 规范化行情、资讯、热榜、日程 |
| global_digest_session_review.py | 仅选择最近完成的交易日 |
| global_digest_model_handoff.py | 打包可用数据、缺口及来源 |
| .github/workflows/global-digest-source-research.yml | 组织采集，覆盖最新JSON |

生产交付为 research/global_digest_latest.json（schema_version=2），包含行情、资讯与热榜候选、日程、来源状态和数据缺口。模型按正式协议完成标题初筛、有限正文研究与发布。
