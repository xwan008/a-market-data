# 全球重要资讯与趋势研判日报

北京时间每天07:45、19:45启动（含周末及节假日）。每轮实时读取 main 的本协议及其引用的 [采集执行契约](./GLOBAL_DIGEST_COLLECTOR_CONTRACT.md)。本协议是唯一业务规则来源；不可读取本协议则说明并停止。

## 1. 目标与时间

广泛发现、有效筛选、直接呈现本期新增资讯（通常近12小时）与未来七天重要日程。以实际采集和核验时点为准，注明北京时间更新时点；启动时间不是数据截止时间，允许正常延迟和必要补查。重跑使用实际重跑数据，不冒充原期次时点，不读取历史交接文件。

## 2. 日报正文

仅设以下五个栏目，不另设要点、洞察、过程或重复总结。宏观、科技、社会均覆盖中国与国际；资讯按价值排序，同一事件只在最合适的栏目出现一次。保留具有实质信息增量的普通资讯，不限于重大新闻或投资主题；不设固定条数，不凑数。简述事实及必要影响，附可追溯来源。

1. **全球行情**：11项股指（上证、深证成指、创业板、科创50、恒生、恒生科技、日经225、KOSPI、标普500、纳斯达克综合、道琼斯）与4项商品（黄金XAU/USD、白银XAG/USD、LME三个月期铜、Brent或WTI原油期货），分别用紧凑表格集中展示价格/点位、可得涨跌幅、交易日；同日可统一标注。股指、原油采用最近有效完成交易日的行情，原油注明具体合约及美元/桶；供应商日K收盘不冒称官方结算。金银优先新浪伦敦金银现货关联CFD参考报价，标明实际报价时间、美元/金衡盎司和供应商前参考价口径；不冒称纯现货成交价或官方定盘，新浪不可用才补查同品种纯现货。LME三个月期铜为美元/公吨，注明日度参考报价或收盘价。涨跌幅采用同一品种、同一报价系列、同一信源的可比前值；不混用现货、定盘、期货、现金铜和三个月期铜，不用COMEX金银铜替代。金银交易日按供应商有效交易时段判断，不把北京时间跨午夜直接当交易日。休市取最近有效交易日；成交额、板块、美元、美债等仅在有价值时简述。
2. **宏观经济**：政策、经济数据、央行、贸易、就业、消费、住房、产业及国际经济变化。
3. **科技进展**：AI模型、Agent及应用、芯片算力、机器人、科研、能源、消费科技及实用工具的实质进展。
4. **社会热点与公众讨论**：中国与国际分别呈现；关注就业收入、消费、教育、住房、医疗、家庭、文化、生活方式及公共事件。中国优先微博、知乎，国际优先X、Reddit。收录有新事实、新变化、具体有价值观点或生活经验的内容；普通生活文化资讯亦可收录。不收录纯营销、猎奇、无代表性个人故事及只有标题排名的内容，不凭上榜认定传闻属实。
5. **未来七天日程**：分别扫描中国与国际的重要经济、政策、科技及社会事件，按北京时间日期合并排序；保留已公布时间精度，不猜测未公布时刻。

## 3. 执行与发布

### 第一步：读取采集数据

按采集执行契约直接读取并核验 main 的本期统一 JSON。程序提供可用行情、待核验候选、资讯、日程及缺口。快照未就绪或不可信时按契约回读及回退，使用第4节信源；不得重复触发采集、使用旧期次或重复获取已有效的数据。

### 第二步：研究与定向补查

- **行情**：对15项逐一判断品种、来源、最近有效交易日/时段、价格、单位和报价口径。程序已取得且满足要求的数据直接使用，不为形式上的二次验证重复搜索。带缺口的原始候选先核验自身证据；来源、身份、时间和口径足以确认时可采信，不要求网页复现同秒动态报价。恒生科技等明确要求独立收盘确认的缺口须取得独立证据，不用同源候选代替。报价缺失、身份存疑、过期或冲突才定向补查。优先汇总表，再查对应历史页、官方或可信备用来源；无法核实的涨跌幅留空，不拼接或猜测。未解决核心行情缺口不得发布。
- **资讯与讨论**：按中国宏观、国际宏观、中国科技、国际科技、中国社会、国际社会六方向逐组阅读实际候选，并进行必要的独立扫描与缺口补查，不能以候选数、单一媒体或另一地区代替覆盖。候选已提供有效线索时直接定位，不重复泛搜。仅对拟收录事件读取原文或可信报道；重大政策、数据及技术发布优先原文。热榜须阅读具体讨论、原帖、回答或可信报道，区分事实和观点，不把模型推测当网友观点。国际实际扫描X与Reddit可读话题，国内平台不可读时使用现有备用入口并如实标注；Google Trends和媒体新闻不替代公众讨论，百度不冒称微博。某方向明显偏少则定向补查，确无值得收录的新增不凑数；旧事件仅在有本期新进展或可核验持续讨论时收录。
- **日程**：中国优先当年国家统计局、海关官方日程，国际优先官方月度/年度日历；核对最新调整，再补充其他有价值事件。按实际时区换算北京时间，不虚构时刻。
- **通用**：读取实际表格行、事件及原文内容，入口打开不等于取到数据。保留本轮有效结果，只补缺口，不重跑整轮；仍有效的休市行情与已公布日程通过本轮信源确认。时间不明的资讯只作发现线索，无法确认本期价值不收录。

### 第三步：一次发布检查

满足以下条件才直接输出五栏目正文：

- 15项行情全部取得可追溯、时效和口径正确的实际价格/点位及交易日或有效报价时段；涨跌幅尽力获取，合理缺失不阻断。
- 宏观、科技及社会六方向均完成有效扫描，收录事实与具体讨论有可信证据；中国与国际未来七天日程均已扫描并核验。
- 完成必要补查、去重和筛选，无待核验核心数据、虚构信息或非本期快照。有效扫描后确无重要新增可以简述；可选字段缺失不冒称已核验。

尚有必要缺口时继续针对性补查。合理尝试现有备用入口后仍不满足门槛，或遇明确工具/资源限制时，仅输出“本期日报未通过发布检查”，注明期次、具体缺口及尝试结果，不输出半成品，不承诺未配置的重试。不新增常驻服务、付费接口、评分、账本或独立验收任务。涉及投资行动时注明不是财务顾问。

## 4. 信源配置
优先批量读取数据表、聚合榜单和发布页。以下是采集路径，不是逐站打卡清单；同一信息不重复遍历多个入口。

| 模块 | 优先入口 | 按需补充 |
|---|---|---|
| 全球股指 | [Investing主要指数](https://www.investing.com/indices/major-indices)，[日经225官方](https://indexes.nikkei.co.jp/en/nkave) | 各市场收盘综述、官方指数及历史行情 |
| A股及港股 | 当日可靠本地收盘综述，结合全球指数表 | 东方财富、同花顺、智通财经、官方指数历史行情 |
| 商品 | [新浪伦敦金 CFD](https://finance.sina.com.cn/futures/quotes/XAU.shtml)、[新浪伦敦银 CFD](https://finance.sina.com.cn/futures/quotes/XAG.shtml)、[现货黄金 XAU/USD](https://www.investing.com/currencies/xau-usd-historical-data)、[现货白银 XAG/USD](https://www.investing.com/currencies/xag-usd-historical-data)、[LME 三个月铜日度报价](https://www.westmetall.com/en/markdaten.php?action=table&field=LME_Cu_cash)、[LME 官方价格](https://www.lme.com/en/Market-data/Reports-and-data/LME-Official-Prices)、[Investing 原油期货](https://www.investing.com/commodities/real-time-futures) | 同品种同口径历史行情、[LME 收盘价](https://www.lme.com/en/market-data/reports-and-data/lme-closing-prices)或可信财经报道；不同报价系列不得混算涨跌幅 |
| 宏观 | [国家统计局数据发布](https://www.stats.gov.cn/sj/zxfb/)、[Investing经济日历](https://www.investing.com/economic-calendar)、[Trading Economics日历](https://tradingeconomics.com/calendar) | [中新网财经](https://www.chinanews.com.cn/rss/finance.xml)、[BBC商业](https://feeds.bbci.co.uk/news/business/rss.xml)、[美联储公告页](https://www.federalreserve.gov/newsevents/pressreleases.htm)、其他各国统计机构、央行发布及可靠财经媒体 |
| 科技 | [Techmeme](https://www.techmeme.com/)、[新浪新闻](https://news.sina.com.cn/)科技入口 | [TechCrunch](https://techcrunch.com/)、企业公告、监管文件、论文、可靠科技报道 |
| 中国社会 | [今日热榜聚合](https://top.goodssoft.com/)（微博、知乎、IT之家等多平台） | [NewsNow知乎JSON](https://newsnow.busiyi.world/api/s?id=zhihu)、[百度热搜](https://top.baidu.com/board?tab=realtime)及[民生榜](https://top.baidu.com/board?tab=livelihood)、[IT之家](https://www.ithome.com/)、[知乎](https://www.zhihu.com/hot)、[微博](https://s.weibo.com/top/summary)、[豚榜](https://www.tunbang.com/)等可读榜单、聚合/API，[中新网社会](https://www.chinanews.com.cn/rss/society.xml)用于核实社会事件，不替代公众讨论 |
| 国际社会 | X（Twitter）的[Trends24全球及分地区热榜](https://trends24.in/)、[Reddit Popular](https://www.reddit.com/r/popular/)、[Google Trends](https://trends.google.com/trending?geo=US)（按国家和地区切换） | [GetDayTrends](https://getdaytrends.com/)、可访问的X原帖、Reddit地区和生活主题社区、[中新网国际](https://www.chinanews.com.cn/rss/world.xml)和[BBC国际](https://feeds.bbci.co.uk/news/world/rss.xml)用于发现国际社会事件，[Hacker News](https://news.ycombinator.com/) |
| 日程 | 中国：[国家统计局年度发布日程](https://www.stats.gov.cn/sj/fbrc/bnxxfb/)、[历年发布日程索引](https://www.stats.gov.cn/xxgk/sjfb/fbrcb/)、海关总署当年统计数据公布时间表（2026年见[官方公告转载](https://www.mofcom.gov.cn/zcfb/zgdwjjmywg/art/2026/art_f1be0183462142a28dbd9fd727220e3e.html)）；国际：[美国劳工统计局日历](https://www.bls.gov/schedule/)、[美联储会议日历](https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm) | 上述经济日历、其他官方日程及可靠媒体；海关附件不可读时查同年度可靠公开转载表，注明来源口径 |

固定行情补充页：[创业板](https://www.investing.com/indices/chinext-price-historical-data)、[科创50](https://cn.investing.com/indices/sse-star-50-historical-data)、[恒生科技](https://hk.investing.com/indices/hang-seng-tech-historical-data)、[KOSPI](https://www.investing.com/indices/kospi-historical-data)、[现货黄金](https://www.investing.com/currencies/xau-usd-historical-data)、[现货白银](https://www.investing.com/currencies/xag-usd-historical-data)、[LME 三个月期铜历史表](https://www.westmetall.com/en/markdaten.php?action=table&field=LME_Cu_cash)、[Brent](https://www.investing.com/commodities/brent-oil-historical-data)。
