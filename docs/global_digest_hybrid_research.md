# 全球日报混合采集：现行研究交接说明（2026-12-06）

本文件是研究实现说明，不是正式业务协议。每轮正式执行以 main 的 skill/GLOBAL_TREND_RESEARCH_PROTOCOL.md 为准。历史实验见本文件 Git 历史和 PR #152 评论，旧报价、旧时间窗及旧依赖方案不再作为执行依据。

## 当前流程

ChatGPT 任务主动提交唯一研究请求 → GitHub Actions 按指定 commit 的 push 触发 → Python 采集 → 统一快照 → 独立市场会话及报价检查 → 模型交接 → 校验请求/commit/run_id/时间/哈希 → 模型独立核验及针对性补查 → 按正式协议检查五栏目 → 通过才发布。
- 北京时间07:45/19:45为启动时刻，不是信息截止时刻；记录实际采集及核验时点。允许正常延迟和有限重试。重跑不冒充历史快照。
- workflow 接受研究分支及专用执行分支 automation/global-digest-collector 上请求文件的 push；PR 测试另用于回归，不存在 GitHub cron。执行分支与 main 业务协议分离，日常任务只更新请求文件，不修改代码或 main；以 main 协议载明的已验证执行版本为准。
- 每个请求有唯一 request_id、requested_at、commit SHA；消费者只读取该 commit 的 push run，检查成功状态、回执与手头请求匹配、handoff run_id、快照/审查/交接的字节哈希和实际时序。CI 的 artifact_read_at 是运行器内部检查时间，不代表 ChatGPT 读取时刻。旧轮次或错配立即拒绝。

## 模块与产物（仅研究）

| 模块 | 输入 → 输出 |
| --- | --- |
| global_digest_source_probe.py | 固定来源并发请求 → global_digest_probe.json（原始候选、失败及时间） |
| global_digest_snapshot_research.py | probe → global_digest_snapshot_research.json（15个规范行情ID、资讯与日程候选） |
| global_digest_session_review.py | snapshot → global_digest_session_review.json（交易日、口径、阻塞、快照哈希） |
| global_digest_model_handoff.py | snapshot + review → global_digest_model_handoff.json（通过机械检查的行情及缺口附候选、资讯日程线索） |
| global_digest_slot_research.py | 同一轮四份 JSON + 请求 → global_digest_slot_review.json（实际时序、哈希一致性） |
| workflow | 同轮回执 global_digest_trigger_receipt.json，绑定 request_id、commit、run_id、实际采集时间与交接哈希 |

15项为11个指数、XAU/USD与XAG/USD、LME三个月期铜、WTI（协议允许Brent）。A股腾讯/新浪，海外Yahoo，原油读取供应商选定具体月份合约同系列日K。金银采用新浪伦敦金银现货关联CFD作为候选/参考（原始报价时间、美元/金衡盎司及供应商前参考价），不是交易所期货或官方现货定盘；正式 main 已统一为优先使用明确标注的新浪现货关联CFD参考报价，失败时才补查同品种纯现货，不把CFD冒称纯现货，不混算涨跌幅。铜采用Westmetall明确LME三个月期列、美元/公吨、同列前一交易日比较，区分参考报价与收盘价。恒生科技候选仍需独立收盘确认。禁止COMEX金银铜替代。StatMuse和Dukascopy路径已删除，金十/正式现货历史页仅作需要时的模型补查。未核验候选不计入正式行情有效数。

宏观及科技、国内外公众讨论、未来七天国内外日程：程序只负责采集和发现候选。模型读取拟纳入的原始证据、核对时效、价值和国内外扫描覆盖；热榜标题不能证明事实或网友意见。日程按北京时间、已公布的日期精度及最新调整。不得将候选计数当成五栏完成。当前交接新增六方向 discovery_coverage（宏观/科技/社会分别中国与国际）及真实备用源、缺失平台标记。新增中新网财经、BBC商业、中新网社会、BBC国际四个互补RSS；36氪两条官方RSS实测均解析失败，已从程序删除，由模型读取官方资讯页面；美联储原RSS失败则改读官方公告页，不假造发布时间。Google Trends不替代X/Reddit公众讨论，百度不冒称微博。模型按各方向和主题补查，保留有实质信息增量的普通资讯，不设硬性条数。

## 当前状态及上线条件

截至 run 47606183786（request digest-trigger-test-20261206-sina-08，artifact 15969157618）全部程序步骤成功，15/15行情候选，11项机械检查无阻塞，4项待模型核验（恒生科技、金、银、铜），100国内热点候选、91带时间窗口的资讯候选、7日程候选。消费者已读取实际六份文件并核对交接哈希；尚未完成全栏模型核验及正式定时任务接入。所有研究产物恒为 RESEARCH_ONLY / production_ready=false / BLOCKED_RESEARCH_ONLY；程序成功不等于正式日报通过。
研究CI临时安装市场日历库（未加入生产 requirements）。正式接入须统一唯一协议、明确最小依赖及触发入口，验证真实任务消费和回滚；不另设平行调度或生产验收任务。不强制7日14轮作为本轮测试门槛；同日重复运行不等同于跨市场、跨交易日的长期稳定性。只按正式协议完整发布门槛判定日报。

上一轮 audit-09 (run 47606826309) 的91条时间窗口候选分布：IT之家56、HN20、Google Trends US10、Techmeme5；宏观无已确认时间窗口候选，国内平台知乎49/百度51、微博缺失。因此本次修复覆盖失衡，不扩大其他模块。balanced-10（run 47608254082）实测15/15、128条窗口候选，六方向9/2/59/26/14/18，微博50/知乎49。专用分支首次真实请求 pilot-01（run 47611228378，artifact 15970704432）全部步骤成功，下载六份JSON并核验回执、三份哈希和时序，15/15行情、128条窗口候选，微博50/知乎50，采集10.100秒。36氪仍解析失败，已移出固定探针。最终精简版本执行分支基准65079c4815c496420ae761ba7d795b1f55734331，pilot-02（run 47611387361，artifact 15971641949，commit e3acb244d1f2251985f1f165f4c8ab2f9cbb6e0b）全部程序步骤成功；实际读取六份 JSON，核验回执、请求与commit/run绑定、三个文件哈希及采集时序均一致；28/30探针成功，15/15行情候选，11机械无阻塞，4待模型核验，129条窗口资讯（9/2/60/26/15/17），微博50/知乎50，7项日程候选，采集11.104秒。仅HSTECH两条独立解析失败，候选已随缺口交接。正式任务读取main现行协议，模型始终独立验证六方向并完成五栏正式发布门槛；不能把程序候选包直接发布。

历史实验、具体提交及证据保留在 PR #152 和本文件历史中。
