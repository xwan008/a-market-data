# 趋势榜修订与暂存附录

仅在[主协议](TREND_REGISTRY_PROTOCOL.md)指定的场景使用。正式执行命令和原子发布步骤见同一提交的[收盘执行附录](TREND_REGISTRY_CLOSE.md)第四节。

### 4.1 同一交易日正式修订与纠错

**同一交易日允许正式修订覆盖**：当日18:30首次收盘发布成功后，只要实际执行时仍为**同一北京时间交易日**，允许以同一收盘数据和新增核验资料修订并覆盖正式`research/trend_registry.json`；同样只提供按本节修订契约生成的完整Registry草案，按第3.5、3.6节重算当日观察和榜内名次，按收盘执行附录第四节重新生成、校验和原子发布三份文件。

保留初次收盘审计和已发布修订，向 `scan_audit.same_day_revisions[]` 追加 `previous_registry_blob_sha`、`previous_generated_at`、`revised_at`（等于新生成时刻）、`reason`、`changes[]`、`exits[]`。变更及移除分组的记录格式见收盘执行附录第二节。每个变更至少两条当日事实。行业改判须有本行业当日证据。仅程序重排名次不计作研究变更。

保留原分组和行业顺序、产业阶段及原有支持证据。行业改判追加 `same_day_revision` 事件，按当日最终状态计一次。允许纠正当日修复到期，不能重开此前已结束的周期。提前失效逐行业按第3.3节留证，移除最后一个行业时用 `exits` 记录。

同日不得新增或重启周期、推进D阶段或改写首次验证结论。跨到下一北京时间自然日，禁止再用同日模式追写旧日榜单，下一有效收盘按`full_close`跨日迁移。

同日修订如生成的 handoff（含健康度及保护状态）除生成时间外与上一有效交接完全一致，组装程序保留原handoff字节及SHA；其生成时间仍代表原交接发布时点，不是最新Registry修订时点。若交接内容实际改变，发布新handoff并明确提示已发布买点榜的源交接是否失配；保留原已锁定结果，不自动改选，按买点榜第4.1节处理用户授权的开盘前全量重跑。无充分证据、配对校验失败或GitHub回读失败不得声称修订成功。修订后的正式配对即当日最新正式榜，审计区分18:30首次发布与同日修订。

### 4.2 技术暂存

仅限收盘执行附录第四节第2步。先记录具体技术原因。数据缺失或损坏、迁移或联合校验未通过、行情来源不符、SHA 不匹配均立即停止并报告，禁止转暂存。

1. 从已核验的源提交创建唯一分支 `trend-publish/<32位小写十六进制随机串>`，一次提交 `research/.trend-publish/` 下的 `draft_registry.json` 和 `source.json`，触发 `.github/workflows/validate-trend-state.yml` 的 `stage-publication`。其中 `source.json` 必填 `source_commit`、`registry_blob_sha`、`handoff_blob_sha`、`health_blob_sha`、`sector_audit_blob_sha` 及传输前按原始草案计算的 `draft_blob_sha`（`git hash-object draft_registry.json`）。禁止按接收后的字节反填。
2. 只认本轮草案对应的成功作业及 `STAGED_PUBLICATION_READBACK_PASS` 指定的提交。核对 `result.json` 的 PASS、分支、源提交、草案提交、输入哈希、交易日及三枚输出 SHA 和远端文件。已有本地输出凭据时必须与其一致。失败停止，保留分支排查。
3. 回到收盘执行附录第四节第3、4步完成正式提交和回读。
4. **备用分支清理**。`trend-health.yml` 在 main 校验成功后按本轮提交标记回读远端，仅在三文件、暂存回执和分支头全部匹配时删除本轮分支。清理失败保留分支并告警，不改变已核验的发布结果。
