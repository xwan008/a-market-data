# 全球重要资讯与趋势研判日报

北京时间每天07:45、19:45启动（含周末及节假日）。实时读取 main 的本协议及[采集执行契约](./GLOBAL_DIGEST_COLLECTOR_CONTRACT.md)。本协议是唯一业务规则来源。

目标：稳定提供通常近12小时的国内外重要新资讯及未来七天日程。以实际数据更新时点为准，注明北京时间；重跑使用实际时点。

## 2. 日报正文

正文固定为以下五个栏目。宏观、科技、社会均覆盖中国与国际；资讯按价值排序，同一事件只在最合适的栏目出现一次。保留具有实质信息增量的普通资讯，不限于重大新闻或投资主题；按价值决定收录数量。简述事实及必要影响，附可追溯来源。

1. **全球行情**：10项股指（上证、深证成指、创业板、科创50、恒生、日经225、KOSPI、标普500、纳斯达克综合、道琼斯）与4项商品（黄金XAU/USD、白银XAG/USD、LME三个月期铜、Brent或WTI原油期货），分别用紧凑表格集中展示价格/点位、可得涨跌幅、交易日；同日可统一标注。股指、原油采用最近有效完成交易日的行情，原油注明具体合约及美元/桶；供应商日K收盘不冒称官方结算。金银优先新浪伦敦金银现货关联CFD参考报价，标明实际报价时间、美元/金衡盎司和供应商前参考价口径；不冒称纯现货成交价或官方定盘，新浪不可用才补查同品种纯现货。LME三个月期铜为美元/公吨，注明日度参考报价或收盘价。涨跌幅采用同一品种、同一报价系列、同一信源的可比前值；不混用现货、定盘、期货、现金铜和三个月期铜，不用COMEX金银铜替代。金银注明供应商实际报价时间，不把北京时间跨午夜的自然日当交易日。休市取最近有效交易日；个别数据缺失、异常或延迟时如实标注，不阻断整份日报。成交额、板块、美元、美债等仅在有价值时简述。
2. **宏观经济**：政策、经济数据、央行、贸易、就业、消费、住房、产业及国际经济变化。
3. **科技进展**：AI模型、Agent及应用、芯片算力、机器人、科研、能源、消费科技及实用工具的实质进展。
4. **社会热点与公众讨论**：中国与国际分别呈现；关注就业收入、消费、教育、住房、医疗、家庭、文化、生活方式及公共事件。中国优先微博、知乎热搜，并补充虎嗅网近期资讯与商业、科技、社会观察；虎嗅文章不视为热搜或公众共识。国际优先X、Reddit。收录有新事实、新变化、具体有价值观点或生活经验的内容；普通生活文化资讯亦可收录。不收录纯营销、猎奇、无代表性个人故事及只有标题排名的内容，不凭上榜认定传闻属实。
5. **未来七天日程**：分别扫描中国与国际的重要经济、政策、科技及社会事件，按北京时间日期合并排序；保留已公布时间精度，不猜测未公布时刻。

## 3. 执行

按以下顺序执行。50篇为资讯正文读取上限；行情与日程独立处理。

1. **读取数据与行情**：按采集执行契约读取本期 JSON，直接使用可用数据。仅对缺失或明显异常的行情定向补查，仍无法取得则标注暂无；延迟行情注明日期，采用第2节规定的报价口径。

2. **标题初筛**：先完整读取中国宏观、国际宏观、中国科技、国际科技、中国社会、国际社会六方向的当期候选标题、来源、链接及可用时间（含国内热榜、虎嗅）。按主题和地区分类，将同一事件合并，保留优先来源和备用链接；过滤重复、过时且无新进展、纯营销、猎奇及明显低价值候选。按实质信息增量、重要性、时效性依次排序，同等条件优先原始公告、具体讨论或可信报道；保留有价值但标题不足以判断的线索。记录各方向候选数、初筛数量和排序结果。六方向初筛完成后开始正文阅读。JSON 不可用时，对实际取得的当期搜索候选执行同样流程。

3. **正文研究**：六方向各8篇基础预算（共48篇），另留2篇机动。完成六方向基础研究后，将未用额度与机动额度分配给剩余高价值候选或遗漏补做。按排序读取原文、可信报道或具体讨论，核实日期及关键事实，区分事实、观点和传闻，记录收录或淘汰理由。方向预算用完或高价值候选耗尽即结束基础研究。每次正文读取计1篇（含失败）；同一链接只读一次，首选来源不可用或内容不足时，在预算内最多再读1个替代来源。定向补查的正文及遗漏补做同样计入，全轮累计最多50篇。只获取标题、来源、链接及时间的操作不计篇数。

4. **定向补查**：初筛后合格候选少于8篇、关键候选无法核实或必要平台候选缺失时，每方向在基础研究结束前执行一次集中补查，合并缺口查询，使用合理替代来源。国内关注微博、知乎，每期筛选虎嗅；缺少可用虎嗅候选时读取其近期资讯或定向搜索 site:huxiu.com。国际社会关注X、Reddit；缺少候选时定向搜索，可使用趋势聚合和可靠替代来源。记录实际尝试结果，新候选去重、排序后进入剩余基础预算或机动队列。补查后候选耗尽或分配额度用完即停止。

5. **未来七天日程**：读取当期候选，分别核查中国与国际覆盖；某地区缺失或存在明确的重要日程线索时定向补查一次。按已公布信息排序，保留时间精度并标注客观缺口。

6. **生成与自检**：按第2节五栏目生成正文，仅收录有可信依据的成果。检查全球行情、六个资讯方向及未来七天日程共八方向；以实际工具结果记录候选来源、初筛数量、正文读取篇数、补查结果及筛选结论，行情和日程记录实际读取及必要补查。资讯方向完成条件为：完成全部可用当期候选标题初筛和排序；按预算研究高价值候选至额度用完或候选耗尽；完成第4步触发的补查；记录成果或缺口。按以下状态判定：
   - 已完成：规定步骤完成且有可信成果。
   - 无新增：规定步骤完成但无值得收录内容。
   - 客观受限：已实际尝试，合理替代仍不可用或无法核实。
   - 未执行：规定的必要步骤遗漏。空候选、首个来源失败或未读取均不能视为研究完成。

7. **补做与发布**：仅对未执行方向补做一次遗漏步骤，沿用全轮50篇预算及每方向一次定向补查限制。八方向均无未执行且至少有可信当期材料时，正式发布五栏目中文日报；标注来源和客观缺口，无新增可简述原因。否则标记“本期执行未完成（非正式日报）”，列出具体遗漏步骤、限制及可用成果。自检为模型依据实际工具结果作出的判断。涉及投资行动时注明不是财务顾问。

## 4. 信源配置
优先批量读取数据表、聚合榜单和发布页。以下是采集路径，不是逐站打卡清单；同一信息不重复遍历多个入口。

| 模块 | 优先入口 | 按需补充 |
|---|---|---|
| 全球股指 | [Investing主要指数](https://www.investing.com/indices/major-indices)，[日经225官方](https://indexes.nikkei.co.jp/en/nkave) | 各市场收盘综述、官方指数及历史行情 |
| A股及港股 | 当日可靠本地收盘综述，结合全球指数表 | 东方财富、同花顺、智通财经、官方指数历史行情 |
| 商品 | [新浪伦敦金 CFD](https://finance.sina.com.cn/futures/quotes/XAU.shtml)、[新浪伦敦银 CFD](https://finance.sina.com.cn/futures/quotes/XAG.shtml)、[现货黄金 XAU/USD](https://www.investing.com/currencies/xau-usd-historical-data)、[现货白银 XAG/USD](https://www.investing.com/currencies/xag-usd-historical-data)、[LME 三个月铜日度报价](https://www.westmetall.com/en/markdaten.php?action=table&field=LME_Cu_cash)、[LME 官方价格](https://www.lme.com/en/Market-data/Reports-and-data/LME-Official-Prices)、[Investing 原油期货](https://www.investing.com/commodities/real-time-futures) | 同品种同口径历史行情、[LME 收盘价](https://www.lme.com/en/market-data/reports-and-data/lme-closing-prices)或可信财经报道；不同报价系列不得混算涨跌幅 |
| 宏观 | [国家统计局数据发布](https://www.stats.gov.cn/sj/zxfb/)、[Investing经济日历](https://www.investing.com/economic-calendar)、[Trading Economics日历](https://tradingeconomics.com/calendar) | [中新网财经](https://www.chinanews.com.cn/rss/finance.xml)、[BBC商业](https://feeds.bbci.co.uk/news/business/rss.xml)、[美联储公告页](https://www.federalreserve.gov/newsevents/pressreleases.htm)、其他各国统计机构、央行发布及可靠财经媒体 |
| 科技 | [Techmeme](https://www.techmeme.com/)、[新浪新闻](https://news.sina.com.cn/)科技入口 | [TechCrunch](https://techcrunch.com/)、企业公告、监管文件、论文、可靠科技报道 |
| 中国社会 | [今日热榜聚合](https://top.goodssoft.com/)（微博、知乎、IT之家等多平台）、[虎嗅网](https://www.huxiu.com/)及其[RSS](https://rss.huxiu.com/) | [NewsNow知乎JSON](https://newsnow.busiyi.world/api/s?id=zhihu)、[百度热搜](https://top.baidu.com/board?tab=realtime)及[民生榜](https://top.baidu.com/board?tab=livelihood)、[IT之家](https://www.ithome.com/)、[知乎](https://www.zhihu.com/hot)、[微博](https://s.weibo.com/top/summary)、[豚榜](https://www.tunbang.com/)等可读榜单、聚合/API，[中新网社会](https://www.chinanews.com.cn/rss/society.xml)用于核实社会事件，不替代公众讨论 |
| 国际社会 | X（Twitter）的[Trends24全球及分地区热榜](https://trends24.in/)、[Reddit Popular](https://www.reddit.com/r/popular/)、[Google Trends](https://trends.google.com/trending?geo=US)（按国家和地区切换） | [GetDayTrends](https://getdaytrends.com/)、可访问的X原帖、Reddit地区和生活主题社区、[中新网国际](https://www.chinanews.com.cn/rss/world.xml)和[BBC国际](https://feeds.bbci.co.uk/news/world/rss.xml)用于发现国际社会事件，[Hacker News](https://news.ycombinator.com/) |
| 日程 | 中国：[国家统计局年度发布日程](https://www.stats.gov.cn/sj/fbrc/bnxxfb/)、[历年发布日程索引](https://www.stats.gov.cn/xxgk/sjfb/fbrcb/)、海关总署当年统计数据公布时间表（2026年见[官方公告转载](https://www.mofcom.gov.cn/zcfb/zgdwjjmywg/art/2026/art_f1be0183462142a28dbd9fd727220e3e.html)）；国际：[美国劳工统计局日历](https://www.bls.gov/schedule/)、[美联储会议日历](https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm) | 上述经济日历、其他官方日程及可靠媒体；海关附件不可读时查同年度可靠公开转载表，注明来源口径 |

固定行情补充页：[创业板](https://www.investing.com/indices/chinext-price-historical-data)、[科创50](https://cn.investing.com/indices/sse-star-50-historical-data)、[KOSPI](https://www.investing.com/indices/kospi-historical-data)、[现货黄金](https://www.investing.com/currencies/xau-usd-historical-data)、[现货白银](https://www.investing.com/currencies/xag-usd-historical-data)、[LME 三个月期铜历史表](https://www.westmetall.com/en/markdaten.php?action=table&field=LME_Cu_cash)、[Brent](https://www.investing.com/commodities/brent-oil-historical-data)。
