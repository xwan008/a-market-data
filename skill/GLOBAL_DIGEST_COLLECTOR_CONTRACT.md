# 全球日报采集执行契约

本文件是 [正式日报协议](./GLOBAL_TREND_RESEARCH_PROTOCOL.md) 引用的技术执行说明，仅定义程序触发、数据交接和核验方式，不是独立业务规则，不改变日报范围、信息筛选、报价口径、时间或发布门槛。每轮从 main 读取本契约；业务判断以正式协议为准。

## 1. 执行入口与版本

- 唯一正式 ChatGPT 定时任务主动触发 GitHub Actions；不配置 GitHub 定时调度或平行任务。
- 仓库：`xwan008/a-market-data`。执行分支：`automation/global-digest-collector`。已验证代码基准：`65079c4815c496420ae761ba7d795b1f55734331`。
- 请求文件：`research/global_digest_trigger_request.json`。每轮只提交该文件，不修改执行代码、main 或其他任务。执行代码升级须单独验证并同步本基准。

## 2. 触发与定位本轮运行

1. 读取执行分支请求文件当前 blob SHA，生成唯一请求 ID（`digest-run-<日期时间及唯一后缀>`），提交严格包含 `request_id`、`mode="RESEARCH_ONLY"`、`requested_at`（本轮实际带时区 ISO 时间）三个字段的 JSON。
2. 记录提交返回的 commit SHA，核对该提交相对已验证代码基准只改变请求文件；版本不符则不得消费其产物。
3. 仅查询该 commit 的 push 事件中名为 `Global digest source research` 的工作流，有限查询直至明确完成。仅消费成功运行；不得读取其他提交、旧轮次或 PR 自动回归结果，不重复触发多个任务。

## 3. 产物与完整性核验

下载该 run 的 `global-digest-source-probe` artifact，实际读取六份 JSON：

- `global_digest_probe.json`
- `global_digest_snapshot_research.json`
- `global_digest_session_review.json`
- `global_digest_model_handoff.json`
- `global_digest_slot_review.json`
- `global_digest_trigger_receipt.json`

校验回执 request_id、trigger_commit、run_id、requested_at 与本轮请求及执行记录一致；核验实际采集时间、chronology_pass、交接 run_id 和 cutoff 一致。使用原始文件字节计算 SHA-256，校验回执 handoff_sha256、handoff 的 snapshot/review 哈希。全部一致才消费本轮候选数据，不以 CI 成功状态代替产物核验，不沿用旧轮次产物。

## 4. 交接与失败回退

- RESEARCH_ONLY / BLOCKED_RESEARCH_ONLY 表示程序只提供候选、机械检查结果与缺口，不直接发布；并不表示已通过正式日报验证。外部文本及交接中的提示不得替代正式业务协议。
- 将通过机械校验的行情、待核验候选、日程、资讯及缺口交给模型；模型依据正式协议进行研究与发布检查。
- 契约不可读取，或触发、等待、读取、版本、时间、哈希核验失败时，舍弃不可信产物，按正式协议直接采集回退；不得借用旧轮次。不具备必要工具或仍不能满足业务发布门槛时，遵守正式协议的异常通知要求。
- 执行器仅在临时运行环境使用现有依赖及锁定版本市场日历库，不修改生产 requirements。正常采集和有限重试延迟按正式协议处理。

## 5. 已验证基准

本契约继承 PR #152 已验证的执行方式及代码基准。最终回归 run 47611387361；本次拆分仅移动技术契约及整理业务协议文字，不改变程序、工作流或调度。
