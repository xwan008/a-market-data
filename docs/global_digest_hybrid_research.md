# 全球日报采集实现说明

正式业务以 main 的 [日报协议](../skill/GLOBAL_TREND_RESEARCH_PROTOCOL.md) 为准，交接以 [采集执行契约](../skill/GLOBAL_DIGEST_COLLECTOR_CONTRACT.md) 为准。本文件仅说明代码职责，不另立规则。

## 数据流

Cloudflare → GitHub Actions → Python 采集及规范化 → 行情会话/报价与时序校验 → 覆盖 main 的 research/global_digest_latest.json 并回读 → 模型研究及发布检查。

## 模块职责

| 模块 | 职责 |
| --- | --- |
| global_digest_source_probe.py | 并发采集信源，记录候选、错误及真实时间 |
| global_digest_snapshot_research.py | 规范化15项行情、资讯及日程候选 |
| global_digest_session_review.py | 独立交易会话、报价口径及配对检查 |
| global_digest_model_handoff.py | 汇总可用行情、带原始候选的缺口、六方向资讯及日程 |
| global_digest_slot_research.py | 检查同轮请求、实际采集时序和内部哈希 |
| .github/workflows/global-digest-source-research.yml | 组织采集，发布并回读唯一 JSON |

A股采用腾讯/新浪，海外行情采用Yahoo，原油按具体合约同系列日K；新浪金银现货关联CFD、Westmetall LME三个月期铜及恒生科技独立收盘证据由候选和缺口传递。资讯与日程采集保留来源、时间、平台和覆盖情况。所有中间文件仅当轮使用；模型只消费最新统一 JSON，不读取旧交接数据。程序交接成功不等于正式日报通过。

市场日历依赖由采集工作流安装，不改变其他任务的运行依赖。
