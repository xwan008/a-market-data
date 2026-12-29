# 识势 · 板块趋势验证

本模块独立观察正式板块趋势榜，不参与生产决策。

- archive/YYYY-MM-DD/：同一完成交易日的 trend_registry、trend_handoff 原始副本、来源 Git blob SHA 与当日冻结板块成分 universe.json；板块原始档案及来源哈希不可改写。
- prices/YYYY-MM-DD.json：完成日收盘价格和市场等权日收益代理，仅跟踪冻结板块成分。
- results/summary.json、trends.json：板块趋势确认及推荐事件的观察统计。
- archive_signals.py、analyze.py：独立只读正式板块数据，仅写 validation/。

## 调度

账本 v3 起，当日按申万三级行业代码去重，跨主题只冻结一次。跨日按行业的 `episode_id` 跟踪确认和推荐事件。同一轮降级后恢复确认，原事件的状态轨迹保留修复过程。退出后重新触发 D1，另起一轮，旧轨迹不再追加。旧版主题样本按原口径保留，切换日不把主题消失计作行业降级。

新建归档前联合校验同一提交的账本、行业交接、健康度及当日行情来源，在 manifest 记录核验过的健康度 Git blob SHA。失败时不创建归档，不改变已有档案。正式板块 handoff 提交时运行；保留原工作日北京时间20:10兜底及手动触发。

## 口径

首次正式趋势确认开启确认事件，连续确认按交易日计数；首次降级为 lost_confirmation，不等于产业趋势完全失效。缺失归档为 censored_data_gap。正式推荐退出不等于趋势失效。
信号日收盘至第1/3/5/10/20个完整交易日收盘，使用当日冻结成分等权收益与主板等权日收益代理；覆盖不足90%或价格口径不一致不出结论。未成熟为 pending，缺口为 data_gap。观察收益不等于实际交易收益。

运行板块回归测试：python -m unittest discover -s validation -p 'test_*.py' -v。
