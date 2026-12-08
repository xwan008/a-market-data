# 全球重要资讯与趋势研判日报

每天北京时间07:45和19:45启动（含周末及节假日），完成本轮采集、研究和发布检查后发布。每轮实时读取main的本文件，作为唯一业务规则；不可读则说明并停止。

## 1. 目标与时间

提供一份简洁的综合资讯日报：广泛获取、有效筛选、直接呈现。关注上一期实际信息范围以来（通常12小时）的重要新增信息和未来七天的重要日程。07:45与19:45是早晚报任务启动时间，不是分钟级信息截止时间；以本轮实际采集和核验时取得的有效信息为准，注明实际信息更新时点（北京时间）。允许正常的采集、必要补查和有限重试延迟，程序于本期任务计划时点前5分钟开始采集，模型使用实际有效信息更新时点，不要求精确到启动分钟。重跑使用实际重跑时获取的信息并注明更新时点，不冒充原期次当时的热度或行情；同一轮保持期次清晰，不使用其他轮次未经核验的快照。

## 2. 日报正文

只设以下五个栏目，不另设今日要点、趋势洞察或重复总结。

1. **全球行情**：股指（上证、深证成指、创业板、科创50、恒生、恒生科技、日经225、KOSPI、标普500、纳斯达克综合、道琼斯）和商品（国际现货黄金 XAU/USD、国际现货白银 XAG/USD、LME 三个月期铜、Brent或WTI原油期货），分别用紧凑表格集中展示一次，列价格或点位、可得涨跌幅、交易日；黄金、白银为美元/金衡盎司，优先采用新浪伦敦金银 XAU/XAG 的现货关联 CFD 参考报价（明确标注新浪、CFD参考、实际行情时间及前一参考价口径，不冒称纯现货成交价或官方定盘价）；同轮优先保持同一报价系列，新浪不可用时补查同品种纯现货报价并注明来源，不能拼接不同来源涨跌幅；LME 三个月期铜为美元/公吨，明确是日度参考报价还是收盘价；原油为美元/桶，注明合约。涨跌幅必须来自同一品种、同一报价口径及同一信源的可比前一交易日，不混用现货、定盘价、期货、现金铜与三个月期铜。不以 COMEX 金银铜期货替代上述三项，不将 COMEX 铜换算为美元/吨后冒充 LME 铜。商品注明单位和报价口径。A股成交及热点、美元汇率、美债仅在有价值时简述。休市直接取最近有效交易日行情，周末优先历史行情；供应商历史收盘不冒充官方结算。
2. **宏观经济**：国内外重要经济数据、政策、央行及经济事件。
3. **科技进展**：国内外AI模型、Agent及应用、芯片算力、机器人、消费科技、能源等实质进展。
4. **社会热点与公众讨论**：中国与国际分别呈现。中国优先扫描现有综合热榜中的微博、知乎等公众讨论，国际优先扫描现有X、Reddit等入口。关注就业、收入、消费、教育、住房、医疗、家庭、文化、生活方式、公共事件及生活见闻。优先选择本期新发生的社会事件、政策或生活变化、具有代表性的现实问题及有启发的公众讨论。时效性、趣味性和热度可作为发现线索，但收录须具有实际信息增量（新事实、新变化、具体有价值的观点或生活经验之一），不要求重大新闻价值，也不限定经济投资主题。普通文化娱乐和生活见闻有实质内容时亦可收录；纯猎奇、营销、无代表性的个人故事或仅凭标题和排名无法提供实质内容的话题不收录。简述事件背景、具体讨论焦点或值得了解的观点；区分事实与个人观点，不把模型推测当作网友讨论，不凭上榜认定传闻属实，不为凑数而收录。
5. **未来七天日程**：中国与国际分别扫描，最终按日期合并列出值得关注的经济、政策、科技及社会事件，使用北京时间，不猜测未公布时刻。

宏观、科技、社会均覆盖中国和国际，不局限重大新闻或单一媒体。宏观关注政策、贸易、就业、消费、住房、产业与经济变化；科技兼顾AI/Agent、芯片算力、机器人、科研、能源、消费科技和实用工具；社会兼顾生活、文化、教育、就业、公共事件及有启发或趣味性的真实讨论。重要资讯和具有实际信息增量的普通资讯都可收录，每条简洁，不以固定条数截断，也不凑数。资讯按价值排序，同一事件合并至最合适的栏目。简述事实及讨论焦点，有必要才解释影响；不强制分析、建议、固定条数或篇幅。主要信息附来源链接。

## 3. 执行方式

按以下顺序执行。程序负责确定性采集、机械校验与候选交接；模型负责独立研究、必要补查、事实核验及最终发布判断。程序成功或候选数量充足不等于日报通过发布检查。

### 第一步：取得本轮采集数据

- Cloudflare 每天北京时间07:40、19:40触发采集程序；ChatGPT 唯一正式定时任务启动后，实时读取 main 的 [采集执行契约](./GLOBAL_DIGEST_COLLECTOR_CONTRACT.md)，直接读取 main 固定统一 JSON 快照 research/global_digest_latest.json（每次覆盖，仅保留最新期次）并核验本期；如尚未发布本期快照，先开展独立资讯与日程研究，再按契约回读一次，不主动触发或空等轮询。技术契约只定义执行和交接，不另立业务规则。
- 快照通过核验时，直接使用其中可用的行情、待核验候选、日程、资讯线索及缺口，不重新批量采集已经有效的行情。若契约不可读取，或按契约补查后本期产物仍未就绪、查询、读取、期次、时效或完整性核验失败，舍弃不可信产物，改用第4节信源直接采集；仅在此回退模式先批量读取股指表、商品表及各栏目优先入口。不得读取或评估历史交接文件、使用非本期快照或重复触发多个任务。
- 网页打开成功不等于已取得数据。读取实际表格、目标品种、榜单条目、对应年份日程等；摘要未显示目标内容时先在同一页面定位相关行，不把入口链接当采集成果。

### 第二步：研究并补齐五栏目

- 行情：核验15项品种、价格、可得涨跌幅、交易日和第2节报价口径；程序缺项或存疑时，先取汇总表相应数据，再查固定历史页或可靠备用来源。休市取最近有效交易日，供应商报价如实标注，不强求官方结算价。已取得且有效的行情不重复搜索。
- 宏观、科技、社会：按第2节范围，分别完成中国宏观、国际宏观、中国科技、国际科技、中国社会、国际社会六个方向的有效内容扫描，不能以一方或单一媒体代替另一方，也不能把候选总数当覆盖，即使程序已有候选也不得省略。先广泛发现，再择优定向读取拟收录的原文或讨论；对明显偏少的一侧按对应入口与不同主题补查，不强行凑数。程序RSS及热榜是候选而非已核实事实。中国社会优先微博、知乎；微博失败用现有备用入口并如实标注平台，不把百度冒称微博。国际社会实际查看X、Reddit等平台可读话题，不用Google Trends或媒体报道代替公众讨论。
- 日程：中国优先国家统计局年度发布日程、海关年度统计公布时间表，再补查经济日历和有价值的政策、科技、社会事件；国际独立扫描，优先官方月度或年度日历。年度表采用当年版本，遇调整以最新公告为准。按实际日期换算北京时间，不猜测未公布时刻。

### 第三步：核验、去重与定向补查

- 资讯只对拟收录的信息做事实核验：重大政策、数据及技术发布优先原文，普通资讯用可信报道。热点先提取标题、更新信息和候选，再读取实际原帖、回答、讨论或可信报道，确认新事实、新变化、具体有价值观点或生活经验；区分事实和网友观点，不把推测当讨论。过期或时间不明的榜单只作线索，不能证明本期热度；旧事件仅在有新增进展或可核验持续讨论时收录。不能确认属于本期的信息不强行收录，不编造事实或数据。
- 保留本轮已取得的有效结果，仅针对缺口同页定位、使用现有备用入口或定向检索原始来源及可信报道，避免重复泛搜，不因局部失败重跑整轮。休市行情和已公布的年度日程可以复用可追溯、已核验且仍适用于本轮实际采集时点的结果（确认各市场最近有效交易日及日程未调整）；不得沿用旧报告或旧轮次快照；仍有效的休市行情与已公布日程通过本轮信源核实，不依赖历史交接文件。不引入尚未发生的事实。
- 按第2节整理、排序与去重，采集、核验及必要补查全部完成后才进入发布检查，不提前输出部分日报。

### 第四步：正式发布检查

- **正式发布门槛（一次内部检查，不另设正文栏目）**：① 11项股指和4项商品全部取得可追溯、符合本轮实际采集时点及各自最近有效交易日的实际点位/价格、日期与报价口径（涨跌幅尽力取得，不可凭空填补）；② 宏观、科技已分别完成必要的国内外信息扫描，收录的重要事实均有可信来源，重大公告按前述规则核验；③ 中国、国际公众热点分别完成有效扫描、读取具体候选并按信息增量筛选，不能仅打开入口；④ 中国、国际未来七天日程分别完成必要扫描与日期核验；⑤ 无未完成的必要补查，无待核验核心数据、虚构信息、过期内容或未经核验的旧轮次数据。资讯栏目经过有效扫描确无值得收录的新增，可简述无重要新增，不设最低条数，不以低价值内容填充；可选信息及非核心字段的合理缺失不阻断发布，但不得冒称已核验。
- 门槛未满足时继续完成针对性补查，不因首次查询失败、内容偏少或已取得部分数据而直接结束。已合理尝试现有备用路径仍无法满足门槛，或遇明确工具/资源限制而无法完成时，停止正式发布，仅发简短的“本期日报未通过发布检查”异常通知，写明期次、具体缺口、已尝试入口、失败原因或未完成范围；不附半成品日报，不冒称正常完成，也不承诺未配置的自动重试。重跑注明实际信息更新时点，保持同一发布门槛。通过门槛后才直接输出五栏目正文，不展示采集过程、搜索结果清单、中间行情表或例行验收清单。

不增加常驻服务、付费接口、评分、账本或独立验收任务；发布门槛由本轮执行内部检查。保持每日07:45和19:45任务启动调度，其他任务不变。涉及投资行动时注明不是财务顾问。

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
