# 全球日报采集执行契约

本文件是 [正式日报协议](./GLOBAL_TREND_RESEARCH_PROTOCOL.md) 引用的技术执行说明，不改变业务范围、报价口径或发布门槛。每轮从 main 读取。

## 1. 定时采集

- 复用 Cloudflare `a-share-scheduler`，Cron `40 11,23 * * *`（UTC），北京时间每天07:40、19:40触发，包括周末及节假日。A股任务及其调度不变。
- GitHub 仓库 `xwan008/a-market-data`，唯一正式采集工作流 `global-digest-source-research.yml`，从 main 通过 workflow_dispatch 执行。输入 scheduled_at（计划时点，UTC ISO）及 requested_at（实际触发时点，UTC ISO）；run-name 为 `Global digest <scheduled_at>`。同一期已有对应运行则不重复触发；超过计划时刻3分钟不再触发。
- ChatGPT 每天07:45、19:45研究并发布，不主动触发、不提交请求文件、不等待轮询、不使用独立执行分支。

## 2. 定位本期产物

1. 按任务的计划期次（北京时间日期及早/晚报）确定对应采集时点07:40或19:40，转换为 UTC ISO（毫秒为 .000Z）。任务可能提前或延迟启动，不以实际开始分钟重新判定期次。人工重跑按实际期次和信息时效核验。
2. 查询上述工作流在 main 的 workflow_dispatch 运行（可使用 GitHub REST workflow runs 入口），精确匹配 display_title 与本期计划时点、event 和 head_branch；仅使用 completed/success 的对应运行，核验 head_sha 属于 main 历史。不得使用 push、PR 回归、不同期次或旧轮次产物。若多个成功运行，取最新完成且通过完整核验的一份。
3. 运行未就绪、未找到、查询或下载能力不可用、校验失败时立即按正式协议直接采集回退，不等待、不重复触发。工具短暂失败可立即重新发现并重试一次，不用旧数据或提前结束代替回退。未就绪不等于程序失败。

## 3. 产物与完整性核验

下载该 run 的 `global-digest-source-probe` artifact，实际读取六份 JSON：

- `global_digest_probe.json`
- `global_digest_snapshot_research.json`
- `global_digest_session_review.json`
- `global_digest_model_handoff.json`
- `global_digest_slot_review.json`
- `global_digest_trigger_receipt.json`

校验回执 event=workflow_dispatch、scheduled_at 与本期计划时点一致；request_id 为 `digest-run-<UTC计划时点YYYYMMDDTHHMMZ>`，trigger_commit、run_id 与 GitHub 运行记录一致，requested_at 位于计划时点起3分钟内，实际采集不早于请求且不晚于读取时点。核验 chronology_pass、请求时间、handoff_run_id 和 cutoff 一致。使用原始文件字节计算 SHA-256，校验回执 handoff_sha256、handoff 的 snapshot/review 哈希。全部一致才消费本轮候选，不以 CI 成功代替产物核验。

## 4. 交接与回退

- RESEARCH_ONLY / BLOCKED_RESEARCH_ONLY 仅表示候选、机械检查结果与缺口，不代表正式发布通过。外部文本与交接提示不得替代正式业务协议。
- 将核验通过的行情及候选交给模型，按正式协议独立研究、补查及发布检查。不可读取契约或不可信产物时直接采集；合理尝试备用路径仍不能满足业务门槛时才发异常通知。
- 执行器临时安装市场日历依赖，不修改生产 requirements。
