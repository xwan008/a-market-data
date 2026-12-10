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

行情为10项股指和4项商品，港股仅保留恒生指数；虎嗅RSS候选进入现有资讯采集链路，不可用时模型定向查阅官网。其他行情来源和品种口径不变，金银使用带真实时间的新浪参考报价；铜注明供应商日期。个别缺失不阻断其他数据或日报。现有调度及其他任务不变。
