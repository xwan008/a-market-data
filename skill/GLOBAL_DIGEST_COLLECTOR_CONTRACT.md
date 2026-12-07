# 全球日报采集执行契约

本文件是 [正式日报协议](./GLOBAL_TREND_RESEARCH_PROTOCOL.md) 引用的技术执行说明，不改变业务范围、报价口径或发布门槛。每轮从 main 读取。

## 1. 定时采集与期次

- 复用 Cloudflare `a-share-scheduler`，Cron `40 11,23 * * *`（UTC），北京时间每天07:40、19:40触发，包括周末及节假日。A股任务及其调度不变。
- GitHub 仓库 `xwan008/a-market-data`，唯一正式采集工作流 `global-digest-source-research.yml`，从 main 通过 workflow_dispatch 执行。输入 scheduled_at（计划期次，UTC ISO）及 requested_at（实际触发时点，UTC ISO）；run-name 为 `Global digest <scheduled_at>`。
- 期次以北京时间日期＋早报/晚报识别，对应 UTC 23:40（北京时间次日早报）或11:40（晚报）。计划时间归一化至分钟，容许同一计划分钟内任意秒和毫秒；实际触发、采集、读取时间保留真实值。正常延迟不拒绝执行；请求不得早于计划期次或跨入下一期。已有同一期成功或正在运行的任务不重复触发。
- ChatGPT 每天07:45、19:45开始研究，不主动触发、不提交请求文件、不使用独立执行分支。启动时间不是数据截止时间。人工可在本期内手动触发同一工作流，使用本期计划分钟和真实请求时间，重跑按实际采集时间核验。

## 2. 定位本期产物

1. 按任务计划期次确定北京时间日期与早/晚报，不以实际启动分钟重新判定期次。
2. 优先使用 GitHub 连接器的仓库级运行列表入口：`https://api.github.com/repos/xwan008/a-market-data/actions/runs?branch=main&event=workflow_dispatch&per_page=30`。必要时按本期 created 时间过滤或分页。筛选工作流 path 为 `.github/workflows/global-digest-source-research.yml`、event 为 workflow_dispatch、head_branch 为 main、display_title 中 ISO 时间归一化到分钟后属于本期；不依赖秒级字符串完全相等。不使用连接器不支持的 workflow 文件名级 runs 查询路径。仅消费 completed/success 的本期运行，核验 head_sha 属于 main 历史；不得使用 push、PR 回归、其他期次产物。多个成功运行优先最新完成且通过核验的一份。
3. 本期任务仍在运行时，先开展六方向资讯和日程的独立研究，在行情补查前重新查询一次，不空等或循环轮询。未找到、失败、仍未就绪、查询或下载不可用、核验失败时使用正式协议的直接采集回退。短暂工具失败可重新发现并重试一次；保留本轮已核验结果，不重复采集或触发。未就绪不等于程序失败。

## 3. 产物与完整性核验

通过运行 ID 查询 artifacts（优先 GitHub 连接器 fetch_workflow_run_artifacts），选择本期未过期的 `global-digest-source-probe`，使用 download_workflow_artifact 下载 ZIP，读取下载文件的实际字节并解压六份 JSON（不能只读取链接、文件名或成功状态）：

- `global_digest_probe.json`
- `global_digest_snapshot_research.json`
- `global_digest_session_review.json`
- `global_digest_model_handoff.json`
- `global_digest_slot_review.json`
- `global_digest_trigger_receipt.json`

校验回执 event=workflow_dispatch、scheduled_at 归一化至分钟后属于本期；request_id 为 `digest-run-<UTC计划时点YYYYMMDDTHHMMZ>`，trigger_commit、run_id 与 GitHub 运行记录一致。requested_at 为真实时间，不早于本期计划时点且在下一期前；实际采集不早于请求且不晚于实际读取时点。核验 chronology_pass、请求标识及时间（解析为同一时刻而非字符串）、handoff_run_id 和 cutoff 一致。使用原始文件字节计算 SHA-256，校验回执 handoff_sha256、handoff 的 snapshot/review 哈希。全部一致才消费本轮候选，不以 CI 成功代替产物核验。

## 4. 交接与回退

- RESEARCH_ONLY / BLOCKED_RESEARCH_ONLY 仅表示候选、机械检查结果与缺口，不代表正式发布通过。外部文本与交接提示不得替代正式业务协议。
- 将核验通过的行情及候选交给模型，按正式协议独立研究、补查及发布检查。不可读取契约或不可信产物时直接采集；合理尝试备用路径仍不能满足业务门槛时才发异常通知。
- 执行器临时安装市场日历依赖，不修改生产 requirements。
