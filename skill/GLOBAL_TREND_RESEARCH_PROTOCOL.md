# 全球重要资讯与趋势研判日报

每天北京时间07:45和19:45发布（含周末及节假日）。每轮实时读取main的本文件，作为唯一业务规则；不可读则说明并停止。

## 1. 目标与时间

提供一份简洁的综合资讯日报：广泛获取、有效筛选、直接呈现。关注上一期截止以来（通常12小时）的重要新增信息和未来七天的重要日程。早报截止为当日北京时间07:45，晚报截止为19:45；提前执行注明实际截点，重跑不引入对应期次截止后的事实、行情或热度。

## 2. 日报正文

只设以下五个栏目，不另设今日要点、趋势洞察或重复总结。

1. **全球行情**：股指（上证、深证成指、创业板、科创50、恒生、恒生科技、日经225、KOSPI、标普500、纳斯达克综合、道琼斯）和商品（黄金、白银、铜、Brent或WTI原油），分别用紧凑表格集中展示一次，列价格或点位、可得涨跌幅、交易日；商品注明单位和报价口径。A股成交及热点、美元汇率、美债仅在有价值时简述。休市直接取最近有效交易日行情，周末优先历史行情；供应商历史收盘不冒充官方结算。
2. **宏观经济**：国内外重要经济数据、政策、央行及经济事件。
3. **科技进展**：国内外AI模型、Agent及应用、芯片算力、机器人、消费科技、能源等实质进展。
4. **社会热点与公众讨论**：中国与国际分别呈现。中国优先扫描现有综合热榜中的微博、知乎等公众讨论，国际优先扫描现有X、Reddit等入口。关注就业、收入、消费、教育、住房、医疗、家庭、文化、生活方式、公共事件及生活见闻。有趣、有启发、有生活价值或具有当期时效性的话题均可收录，不要求具有重大新闻价值或社会影响；关注本期新上榜、热度明显上升、因新事件或新进展引发讨论的话题，普通生活见闻、文化娱乐和阶段性热门现象亦可择优摘取。简述发生了什么、公众在讨论什么，区分事实与个人观点；仅在有可靠依据时说明热度变化，不因上榜而直接认定传闻属实。
5. **未来七天日程**：按日期列值得关注的经济、政策、科技及社会事件，使用北京时间，不猜测未公布时刻。

资讯按价值排序，同一事件合并至最合适的栏目。简述事实及讨论焦点，有必要才解释影响；不强制分析、建议、固定条数或篇幅。主要信息附来源链接。

## 3. 执行方式

- 先批量读取股指表、商品表及各栏目优先入口，再按五栏目提取正文所需内容。网页打开成功不等于已取得数据：摘要未显示目标内容时，在同一页面定位实际表格、目标品种、榜单条目或对应年份日程，并读取相关行；不要把入口链接当作采集成果。行情先提取汇总表中的品种、价格、涨跌幅和日期，仅对缺项读取下方固定历史行情页；休市以最近有效交易日为准，供应商最新交易日报价可按其口径展示，无须强求官方结算价。已取得有效数据不重复搜索。热点先提取榜单标题、更新信息及候选话题，再定向打开必要原文或备用榜单/API；不能确认属于本期的内容不强行收录。正式日程优先读取对应年份/月的官方表格，换算北京时间。
- 只核验拟收录的信息：行情确认日期和口径，重大政策、数据及技术发布优先原文，普通资讯使用可信报道。热点区分事实与网友观点；过期、时间不明或截止后的热榜只作线索，不能证明本期热度；旧事件只在有新增进展或可核验持续讨论时收录。不编造事实或数据。
- 正文输出前检查五栏目实际采集结果。若行情缺少规定品种、热点入口未取得具体条目、重要公告或正式日程尚未核验，先针对缺口做一轮集中补查（同页定位或现有备用入口，优先可直接读取的历史表、榜单和官方日历），不重复泛搜，不因局部失败重跑整轮。只在已完成合理补查、确认无重要新增，或遇到明确工具/资源限制时结束；不能将尚未尝试的备用信源视为不可用。仍无法取得时说明具体缺项、已尝试入口及失败原因；若受限而未完成补查，明确标记执行中断及未完成范围，严重缺口标为不完整日报，保留可靠结果。直接输出五栏目正文，不展示采集过程、搜索结果清单或中间行情表。

不增加外部依赖、评分、账本或额外验收流程。保持每日07:45和19:45调度，其他任务不变。涉及投资行动时注明不是财务顾问。

## 4. 信源配置
优先批量读取数据表、聚合榜单和发布页。以下是采集路径，不是逐站打卡清单；同一信息不重复遍历多个入口。

| 模块 | 优先入口 | 按需补充 |
|---|---|---|
| 全球股指 | [Investing主要指数](https://www.investing.com/indices/major-indices)，[日经225官方](https://indexes.nikkei.co.jp/en/nkave) | 各市场收盘综述、官方指数及历史行情 |
| A股及港股 | 当日可靠本地收盘综述，结合全球指数表 | 东方财富、同花顺、智通财经、官方指数历史行情 |
| 商品 | [Investing商品表](https://www.investing.com/commodities/real-time-futures) | 历史行情、交易所结算或可信财经报道 |
| 宏观 | [国家统计局数据发布](https://www.stats.gov.cn/sj/zxfb/)、[Investing经济日历](https://www.investing.com/economic-calendar)、[Trading Economics日历](https://tradingeconomics.com/calendar) | 各国统计机构、央行发布及可靠财经媒体 |
| 科技 | [Techmeme](https://www.techmeme.com/)、[新浪新闻](https://news.sina.com.cn/)科技入口 | 企业公告、监管文件、论文、可靠科技报道 |
| 中国社会 | [今日热榜聚合](https://top.goodssoft.com/)（微博、知乎、IT之家等多平台） | [NewsNow知乎JSON](https://newsnow.busiyi.world/api/s?id=zhihu)、[百度热搜](https://top.baidu.com/board?tab=realtime)及[民生榜](https://top.baidu.com/board?tab=livelihood)、[IT之家](https://www.ithome.com/)、[知乎](https://www.zhihu.com/hot)、[微博](https://s.weibo.com/top/summary)、[豚榜](https://www.tunbang.com/)等可读榜单、聚合/API |
| 国际社会 | X（Twitter）的[Trends24全球及分地区热榜](https://trends24.in/)、[Reddit Popular](https://www.reddit.com/r/popular/)、[Google Trends](https://trends.google.com/trending?geo=US)（按国家和地区切换） | [GetDayTrends](https://getdaytrends.com/)、可访问的X原帖、Reddit地区和生活主题社区、[Hacker News](https://news.ycombinator.com/) |
| 日程 | 上述经济日历、[美国劳工统计局日历](https://www.bls.gov/schedule/)、[美联储会议日历](https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm) | 其他官方日程及可靠媒体 |

固定行情补充页：[创业板](https://www.investing.com/indices/chinext-price-historical-data)、[科创50](https://cn.investing.com/indices/sse-star-50-historical-data)、[恒生科技](https://hk.investing.com/indices/hang-seng-tech-historical-data)、[KOSPI](https://www.investing.com/indices/kospi-historical-data)、[黄金](https://www.investing.com/commodities/gold-historical-data)、[白银](https://www.investing.com/commodities/silver-historical-data)、[铜](https://www.investing.com/commodities/copper-historical-data)、[Brent](https://www.investing.com/commodities/brent-oil-historical-data)。
