# 全球重要资讯与趋势研判日报

北京时间每天07:45、19:45启动（含周末及节假日）。实时读取 main 的本协议及[采集执行契约](./GLOBAL_DIGEST_COLLECTOR_CONTRACT.md)。本协议是唯一业务规则来源。

目标：稳定提供通常近12小时的国内外重要新资讯及未来七天日程。以实际数据更新时点为准，注明北京时间；重跑使用实际时点。

## 2. 日报正文

仅设以下五个栏目，不另设要点、洞察、过程或重复总结。宏观、科技、社会均覆盖中国与国际；资讯按价值排序，同一事件只在最合适的栏目出现一次。保留具有实质信息增量的普通资讯，不限于重大新闻或投资主题；不设固定条数，不凑数。简述事实及必要影响，附可追溯来源。

1. **全球行情**：10项股指（上证、深证成指、创业板、科创50、恒生、日经225、KOSPI、标普500、纳斯达克综合、道琼斯）与4项商品（黄金XAU/USD、白银XAG/USD、LME三个月期铜、Brent或WTI原油期货），分别用紧凑表格集中展示价格/点位、可得涨跌幅、交易日；同日可统一标注。股指、原油采用最近有效完成交易日的行情，原油注明具体合约及美元/桶；供应商日K收盘不冒称官方结算。金银优先新浪伦敦金银现货关联CFD参考报价，标明实际报价时间、美元/金衡盎司和供应商前参考价口径；不冒称纯现货成交价或官方定盘，新浪不可用才补查同品种纯现货。LME三个月期铜为美元/公吨，注明日度参考报价或收盘价。涨跌幅采用同一品种、同一报价系列、同一信源的可比前值；不混用现货、定盘、期货、现金铜和三个月期铜，不用COMEX金银铜替代。金银注明供应商实际报价时间，不把北京时间跨午夜的自然日当交易日。休市取最近有效交易日；个别数据缺失、异常或延迟时如实标注，不阻断整份日报。成交额、板块、美元、美债等仅在有价值时简述。
2. **宏观经济**：政策、经济数据、央行、贸易、就业、消费、住房、产业及国际经济变化。
3. **科技进展**：AI模型、Agent及应用、芯片算力、机器人、科研、能源、消费科技及实用工具的实质进展。
4. **社会热点与公众讨论**：中国与国际分别呈现；关注就业收入、消费、教育、住房、医疗、家庭、文化、生活方式及公共事件。中国优先微博、知乎热搜，并补充虎嗅网近期资讯与商业、科技、社会观察；虎嗅文章不视为热搜或公众共识。国际优先X、Reddit。收录有新事实、新变化、具体有价值观点或生活经验的内容；普通生活文化资讯亦可收录。不收录纯营销、猎奇、无代表性个人故事及只有标题排名的内容，不凭上榜认定传闻属实。
5. **未来七天日程**：分别扫描中国与国际的重要经济、政策、科技及社会事件，按北京时间日期合并排序；保留已公布时间精度，不猜测未公布时刻。

## 3. 执行

严格按以下顺序执行。资讯研究预算是工作量上限，不是正文条数或最低阅读量；全球行情与未来七天日程独立处理，不占资讯预算。

1. **读取数据与行情**：读取本期 JSON，直接使用程序提供的可用行情、资讯和日程。缺失或明显异常的行情必须尝试定向补查，仍无法取得则标注；不重复验证正常报价，不要求逐项交叉验证。不同报价口径不混用，缺失数据标注暂无，延迟报价标明日期，不以旧数据冒充本期数据。

2. **全部标题初筛**：先按中国宏观、国际宏观、中国科技、国际科技、中国社会、国际社会六方向读取全部当期候选的标题、来源、链接和可用时间（含国内热榜及虎嗅；分批读取，避免截断）。未完成六方向标题初筛前，不开始逐篇阅读。按实际主题及地区归类，跨源同一事件合并为一个研究候选，保留优先原文或可信报道及备用链接。剔除重复、过时且无当期新进展、纯营销、猎奇、明显低价值的候选；按实质信息增量、重要性、时效性依次排序，同等条件优先原始公告、具体讨论或可信报道。标题不足以排除的有价值线索可进入待研究列表，不凭标题认定事实。记录各方向候选数、初筛后数量及排序结果。未取得本期 JSON 时，按采集执行契约回退，使用实际取得的当期搜索候选执行同一流程。

3. **有限资讯研究**：每期最多读取50篇资讯正文，六方向初始预算各8篇（共48篇），另留2篇机动。先完成六方向各自的基础预算内研究，再将未用额度与2篇机动额度统一分配给剩余高价值候选或遗漏补做；在六方向基础阶段完成前不得占用其他方向额度。按各方向排序逐篇读取拟收录事件原文、可信报道或热榜具体讨论，核实日期及关键事实，区分事实、观点和传闻，记录收录或淘汰理由。候选研究完或方向预算用完即停止该方向基础研究，不为凑满额度阅读低价值资讯。每次开始读取一篇原文、报道或具体讨论计1篇，读取失败也计入；同一链接不得重复读取。首选来源不可用或内容不足时，仅在剩余预算内最多再读取1个合理替代来源，替代来源同样计1篇，不进行多轮交叉验证。定向补查发现的资讯及其正文读取进入同一预算；只获取标题、来源、链接、时间的搜索与初筛不计篇数。全轮（包括失败、替代来源和遗漏补做）累计不得超过50篇。

4. **定向补查**：每方向初筛后合格候选少于8篇、关键候选无法核实或必要平台候选缺失时，对该方向执行至多一次集中定向补查，可合并多个缺口的查询并优先使用合理替代来源；将新标题去重、排序后纳入本方向剩余预算或机动分配。国内关注微博、知乎，每期筛选虎嗅近期文章；缺少可用虎嗅候选时读取其近期资讯或定向搜索 site:huxiu.com。国际社会关注X、Reddit；缺少可用候选时进行同一轮定向搜索，可使用趋势聚合与可靠替代来源。平台不可用时记录尝试结果，不强制逐站访问。补查后无高价值候选、或已用完分配预算，不再扩展研究；不得将未经核实的标题直接写入正文。补查在本方向基础研究结束前完成；若基础阶段预算已经用完，新增高价值候选进入机动队列。

5. **未来七天日程**：读取本期日程候选，分别核查中国与国际覆盖；某地区缺失或存在明确的重要日程线索时定向补查一次，按已公布信息排序并保留实际时间精度。客观缺口如实标注。

6. **生成与执行自检**：按五栏目生成正文，按实际研究成果筛选，不设固定收录数量。发布前检查全球行情、中国宏观、国际宏观、中国科技、国际科技、中国社会、国际社会、未来七天日程八方向。资讯方向的完成条件为：已完成可用当期候选标题读取、初筛与排序；已按预算读取高价值候选（或候选耗尽）；已执行第4步触发的补查；已记录可信成果或无新增/客观缺口。达到预算上限不是未完成，不要求阅读剩余候选。以实际工具返回为依据，工作过程中记录每方向候选来源、初筛数量、正文研究篇数、补查结果及筛选结论；行情、日程记录实际读取及必要补查。区分已完成（规定步骤完成且有可信成果）、无新增（规定步骤完成但无值得收录内容）、客观受限（已实际尝试，合理替代仍不可用或无法核实）、未执行（规定的必要步骤遗漏）。候选为空或首个来源失败不等于已研究；不得仅凭计划自行声称完成，不将未读取视作信源缺失。

7. **一次遗漏补做与发布**：仅对“未执行”的方向补做一次遗漏步骤，不重跑已完成方向，仍受全轮50篇上限及每方向一次定向补查限制。八方向均无“未执行”且至少有可信当期材料时，正式发布五栏目中文日报，去重、标注来源和客观数据缺口；无新增可简述原因。若补做后仍有未执行方向或无法取得任何可信当期材料，明确标记“本期执行未完成（非正式日报）”，列出具体未完成步骤、限制及可用成果。此检查仅是模型基于实际工具结果的自检，不冒称程序独立验证；不设行情完整率、信源成功率、评分，不新增审核任务、多轮审核、无限重试或调度。涉及投资行动时注明不是财务顾问。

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
