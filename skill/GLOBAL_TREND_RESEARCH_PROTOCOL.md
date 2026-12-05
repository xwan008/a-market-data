# 全球重要资讯与趋势研判日报

每天北京时间08:00和20:00发布（含周末及节假日）。每轮实时读取main的本文件，作为唯一业务规则；不可读则说明并停止。

## 1. 目标与时间

提供一份简洁的综合资讯日报：广泛获取、有效筛选、直接呈现。关注上一期截止以来（通常12小时）的重要新增信息和未来七天的重要日程。早报截止为当日北京时间08:00，晚报截止为20:00；提前执行注明实际截点，重跑不引入对应期次截止后的事实、行情或热度。

## 2. 日报正文

只设以下五个栏目，不另设今日要点、趋势洞察或重复总结。

1. **全球行情**：股指（上证、深证成指、创业板、科创50、恒生、恒生科技、日经225、KOSPI、标普500、纳斯达克综合、道琼斯）和商品（黄金、白银、铜、Brent或WTI原油），分别用紧凑表格集中展示一次，列价格或点位、可得涨跌幅、交易日；商品注明单位和报价口径。A股成交及热点、美元汇率、美债仅在有价值时简述。休市直接取最近有效交易日行情，周末优先历史行情；供应商历史收盘不冒充官方结算。
2. **宏观经济**：国内外重要经济数据、政策、央行及经济事件。
3. **科技进展**：国内外AI模型、Agent及应用、芯片算力、机器人、消费科技、能源等实质进展。
4. **社会热点与公众讨论**：中国与国际分别呈现。中国优先扫描现有综合热榜中的微博、知乎等公众讨论，国际优先扫描现有X、Reddit等入口。关注就业、收入、消费、教育、住房、医疗、家庭、文化、生活方式、公共事件及生活见闻。有趣、有启发或有生活价值的话题即可收录，不要求具有重大新闻价值或社会影响；简述讨论内容，区分事实与个人观点。
5. **未来七天日程**：按日期列值得关注的经济、政策、科技及社会事件，使用北京时间，不猜测未公布时刻。

资讯按价值排序，同一事件合并至最合适的栏目。简述事实及讨论焦点，有必要才解释影响；不强制分析、建议、固定条数或篇幅。主要信息附来源链接。

## 3. 执行方式

- 按下方信源配置批量获取行情，独立扫描其余栏目。已经取得的有效数据不重复搜索；主入口失败或内容不合格，只针对缺口换备用或定向补查，不重复泛搜，不因局部失败重跑整轮。商品优先使用可确认口径的最近收盘或结算，热点聚合不可读时换可读榜单或API。
- 只核验拟收录的信息：行情确认日期和口径，重大政策、数据及技术发布优先原文，普通资讯使用可信报道。热点区分事实与网友观点；过期、时间不明或截止后的热榜只作线索，不能证明本期热度；旧事件只在有新增进展或可核验持续讨论时收录。不编造事实或数据。
- 直接输出五栏目正文，不展示采集过程、搜索结果清单或中间行情表。只有合理补查后仍无法取得的信息才标注获取不足；已扫描但无重要新增可简述无重要新增。未完成补查应明确说明，严重缺口标为不完整日报，保留已有可靠结果。

不增加外部依赖、评分、账本或额外验收流程。保持每日08:00和20:00调度，其他任务不变。涉及投资行动时注明不是财务顾问。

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
