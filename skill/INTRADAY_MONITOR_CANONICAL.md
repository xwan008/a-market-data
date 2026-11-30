# 已退役｜旧版盘中交易执行监测协议

本路径仅为兼容旧链接保留，不再是任何当前盘中研判的有效业务规则。

当前唯一生效协议：[INTRADAY_FOCUS_UPGRADE_DRAFT.md](INTRADAY_FOCUS_UPGRADE_DRAFT.md)。

- 旧版 `intraday_market_snapshot.json`、`intraday_monitor_state.json` 的规则、固定七日窗口、空仓/持仓枚举及冻结动作限制不再适用于当前 focus SHADOW。
- 不读取或执行旧版动作规则，不回退旧快照，不继承旧 state，不写入旧 state。新快照或当前协议读取失败时明确停止当前动作研判，不回退本文件。
- 当前 READY/WAIT 只保留为上游历史研究状态，具体当轮动作完全由现行协议规定；这里不另设决策条款。

历史原文可从 [退役前版本](https://github.com/xwan008/a-market-data/blob/1cefa07e0b4be16f286e8d67a57d7a0aac4c4503/skill/INTRADAY_MONITOR_CANONICAL.md) 查阅，仅供审计，不作为执行输入。旧数据及代码保持不变。
