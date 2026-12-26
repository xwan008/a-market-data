# 全球日报采集实现说明

业务以 [日报协议](../skill/GLOBAL_TREND_RESEARCH_PROTOCOL.md) 为准，交接以 [采集执行契约](../skill/GLOBAL_DIGEST_COLLECTOR_CONTRACT.md) 为准。

Cloudflare → Actions → Python采集及规范化 → 单个本期JSON → 模型筛选、研究和发布。

| 模块 | 职责 |
| --- | --- |
| global_digest_source_probe.py | 采集并记录来源、时间和错误 |
| global_digest_calendars.py | 美国 BEA、Census 零售和 ISM 核心数据，欧日英议息日历。与 source_probe 中的中美来源共用七天窗口 |
| global_digest_discussions.py | 采样知乎回答，公开 JSON 只交付索引与状态 |
| global_digest_snapshot_research.py | 规范化行情、资讯、热榜、日程 |
| global_digest_session_review.py | 仅选择最近完成的交易日 |
| global_digest_research_material.py | 清洗 RSS description、限制每篇最多300字符并保留关联链接 |
| global_digest_model_handoff.py | 打包当期原始索引、行情、日程、热榜、缺口及来源 |
| global_digest_research_budget.py | 按标题+URL去重、保留原编号、预分组及分批、生成目标65000/硬上限80000字符的模型交接预算 |
| .github/workflows/global-digest-source-research.yml | 组织采集，覆盖最新JSON |

生产交付为 research/global_digest_latest.json（schema_version=3），包含行情、资讯与热榜候选、日程、来源状态和数据缺口。候选原始记录含标题、链接及可用的300字符以内RSS短材料，仅作当期追溯。虎嗅作为补充信源，仅保留近12小时内最新最多20条，记录信源级筛选计数，模型按采集契约读取当期讨论及 research_view（完整标题、最多180字符且动态缩短的来源描述、短编号和程序批次清单）及 research_budget；总预算包含行情、日程、热榜、期次核验和入选引用。模型分批执行一次轻度研究并生成固定五栏目日报；不主动搜索或读取文章正文。

## 日程范围

只请求中美核心宏观数据及美欧日英议息所需的日程源。具体系列见[采集执行契约](../skill/GLOBAL_DIGEST_COLLECTOR_CONTRACT.md#未来七天日程)。同页其他栏目只用于识别表格、日期或版本，不作为候选。BLS 受限时传递对应官方月表。ISM 年表不足时按纽约发布月和指标补查官网月报中的下次发布预告。官网月报不可用时只接受 ISM 通过美通社发布的同份月报。仍有缺口时，除年表外仅交接未核实项目的月报链接，定向复核仍受原范围和预算约束。正常空窗口不触发补采。

## 讨论配置

- Hacker News 仅采集 RSS 资讯，保留原文链接，不请求评论接口。
- 知乎需在 Actions Secrets 配置 ZHIHU_ACCESS_SECRET，由开发者控制台管理额度。仅正式采集读取该密钥，单期最多5次问题回答请求，不翻页。未配置时保留知乎热榜。PR 实采不传密钥、不调用付费接口。
- 默认 LINKS 仅提供可核验的直接链接，受页面访问条件限制。仅在来源许可和已授权的私有交接环境下，才可同时设置 Actions 变量 DIGEST_PRIVATE_REPO（同一所有者名下的现有私有仓库全名）和 Secret DIGEST_PRIVATE_TOKEN（仅目标库 Contents 读写）。日报的 GitHub 连接还需能读目标库。不会创建仓库、提交、分支或公开附件。
- PRIVATE 将带截止时间的少量摘录写为无引用 Git blob。公开快照包含目标仓库名、对象 SHA、字符数及逐条链接。未引用对象可能被回收，也没有定时删除承诺；有强制留存期限要求时不要开启。权限、目标私有性或读取校验失败时回退 LINKS。勿在日志中输出密钥、正文或整份 JSON。
