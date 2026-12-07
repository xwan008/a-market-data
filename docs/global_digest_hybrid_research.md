# 全球日报混合采集：现行研究交接说明

本文件是研究实现说明，不是正式业务协议。每轮正式执行以 main 的 skill/GLOBAL_TREND_RESEARCH_PROTOCOL.md 为准。历史实验见本文件 Git 历史和 PR #152 评论，旧报价、旧时间窗及旧依赖方案不再作为执行依据。

## 当前流程

Cloudflare 每天07:40/19:40定时触发 → GitHub Actions 从 main 通过 workflow_dispatch 采集 → Python 采集 → 统一快照 → 独立市场会话及报价检查 → 模型交接 → 校验请求/commit/run_id/时间/哈希 → 模型独立核验及针对性补查 → 按正式协议检查五栏目 → 通过才发布。
- 北京时间07:45/19:45为启动时刻，不是信息截止时刻；记录实际采集及核验时点。允许正常延迟和有限重试。重跑不冒充历史快照。
- 正式采集仅由 Cloudflare 触发 main，PR 用于回归；不配置 GitHub cron，不提交请求文件，不依赖模型空等；运行未完成时先独立研究，再检查一次产物。
- 每期请求以北京时间日期与早/晚报识别，计划时间归一化至分钟，实际请求及采集时间如实记录，允许正常延迟。消费者通过仓库级 Actions 运行列表定位本期 main 的 workflow_dispatch run，检查成功状态、回执与期次匹配、handoff run_id、快照/审查/交接的字节哈希和实际时序。CI 的 artifact_read_at 是运行器内部检查时间，不代表 ChatGPT 读取时刻。旧轮次或错配立即拒绝。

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

所有产物恒为 RESEARCH_ONLY / production_ready=false / BLOCKED_RESEARCH_ONLY；程序成功不等于正式日报通过。CI 临时安装市场日历依赖，模型按照正式协议独立验证和发布。
