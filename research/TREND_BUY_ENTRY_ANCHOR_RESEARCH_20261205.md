# 趋势买点榜入场区间研究：最终归档索引（2026-12-06）

**研究冻结**：134条已见样本（旧71、新63，13真实TOP1、11有价）；不再调参，不宣称独立样本外验证。

保留原有价格规则与风险约束独立计算、已实现的假设风险赔率子区间和WAIT展示。固定结构优先级、强制结构交集、历史寻优的动态宽度均不进入正式预测；条件分位及CLV/BODY/VR仅保留备选假设。

完整研究证据已保存在归档分支 `archive/trend-buy-entry-anchor-20261206`，固定提交 `1e30d7e3a8d5beb67650db5de18a7bdde9bdbb22`：
- [历轮完整研究报告](https://github.com/xwan008/a-market-data/blob/1e30d7e3a8d5beb67650db5de18a7bdde9bdbb22/research/TREND_BUY_ENTRY_ANCHOR_RESEARCH_20261205.md)
- [全部历史实验与复现脚本](https://github.com/xwan008/a-market-data/tree/1e30d7e3a8d5beb67650db5de18a7bdde9bdbb22/research/entry_anchor_study_20261205)
- [当前前瞻冻结协议](entry_anchor_study_20261205/FORWARD_VALIDATION_FREEZE.md)

新增样本以真实D日晚冻结、D+1事后评分验证；首个阶段检查点20个新发布且成熟的日期及至少30条有价并取得合格次日行情的TOP1。历史附件移出生产差异，不删除归档原始证据。合并前须用户明确确认。
