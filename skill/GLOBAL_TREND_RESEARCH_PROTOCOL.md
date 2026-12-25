# 全球重要资讯与趋势研判日报

北京时间每天07:50、19:50启动（含周末及节假日）。实时读取 main 的本协议及[采集执行契约](./GLOBAL_DIGEST_COLLECTOR_CONTRACT.md)。本协议是唯一业务规则来源。

目标：稳定提供通常近12小时的国内外重要新资讯及未来七天日程。以实际数据更新时点为准，注明北京时间；重跑使用实际时点。

## 2. 日报正文

正文固定为以下五个栏目。宏观、科技、社会均覆盖中国与国际；资讯按价值排序，同一事件只在最合适的栏目出现一次。保留具有实质信息增量的普通资讯，不限于重大新闻或投资主题；按价值决定收录数量。简述事实及必要影响，附可追溯来源。

正式日报的执行核验仅供内部使用。正常完成或异常已恢复且不影响结果时，以「未来七天日程」结束。全文不展示「本期执行核验」、批次与候选统计、字符预算、八方向自检、重试过程或发布通过标记。

仅当已启用的来源本期发生故障或应有数据缺失，发布时仍影响内容，才在第五栏后附简短的「数据异常提示」，只说明受影响的项目、已知原因和影响范围。正文保留必要的日期、报价口径和缺失标注。正常休市、已检查无新增、未配置的可选来源、正常返回仅标题、固定地域及样本边界、仅有日期而未公布时刻均不触发提示。不逐个列出没有日程的国家或机构。全栏为空时先看来源状态，核验成功后仅写“未来七天未见符合范围的核心日程”。无法达到发布门槛时按第3.1节的异常退出规则处理。

1. **全球行情**：10项股指（上证、深证成指、创业板、科创50、恒生、日经225、KOSPI、标普500、纳斯达克综合、道琼斯）与4项商品（黄金XAU/USD、白银XAG/USD、LME三个月期铜、Brent或WTI原油期货），分别用紧凑表格集中展示价格/点位、可得涨跌幅、交易日；同日可统一标注。股指、原油采用最近有效完成交易日的行情，原油注明具体合约及美元/桶；供应商日K收盘不冒称官方结算。金银优先新浪伦敦金银现货关联CFD参考报价，标明实际报价时间、美元/金衡盎司和供应商前参考价口径；不冒称纯现货成交价或官方定盘，新浪不可用才补查同品种纯现货。LME三个月期铜为美元/公吨，注明日度参考报价或收盘价。铜价按采集契约的发布周期和 market_gaps 判断时效，正常延迟或休市只标注实际报价日期，不列入数据异常提示。涨跌幅采用同一品种、同一报价系列、同一信源的可比前值；不混用现货、定盘、期货、现金铜和三个月期铜，不用COMEX金银铜替代。金银注明供应商实际报价时间，不把北京时间跨午夜的自然日当交易日。休市取最近有效交易日；个别数据缺失、异常或延迟时如实标注，不阻断整份日报。成交额、板块、美元、美债等仅在有价值时简述。
2. **宏观经济**：政策、经济数据、央行、贸易、就业、消费、住房、产业及国际经济变化。
3. **科技进展**：AI模型、Agent及应用、芯片算力、机器人、科研、能源、消费科技及实用工具的实质进展。
4. **社会热点与公众讨论**：中国与国际分别呈现；关注就业收入、消费、教育、住房、医疗、家庭、文化、生活方式及公共事件。中国优先知乎热榜及可读的回答摘录，并补充虎嗅网近期资讯与商业、科技、社会观察；虎嗅作为补充性商业与社会观察信源，仅保留本期近12小时内按实际发布时间排序的最新最多20条候选，不足不补齐；虎嗅文章不视为热搜或公众共识。国际结合 BBC 国际报道、Google Trends 美国热词与 Hacker News RSS 资讯。Hacker News 仅作选题线索，引用时使用原文链接，不读取或引用评论，不据此归纳社区观点。收录有新事实、新变化、具体有价值观点或生活经验的内容；普通生活文化资讯亦可收录。不收录纯营销、猎奇、无代表性个人故事及只有标题排名的内容，不凭上榜认定传闻属实。
5. **未来七天日程**：只列中国、美国核心宏观数据和美联储、欧洲央行、日本央行、英格兰银行议息。具体范围按采集契约执行，缺口复核也只接受同一范围。按北京时间排序，同一时点公布的同组数据合并成一行，多日议息会议只列一次。保留原始日期精度。无符合条件的日程时简短说明，不用新闻、普通会议或次要统计补位。

## 3. 执行

采用一次分批轻度研究，不追求研报级穷尽、完整正文或每篇资讯的精确事实提炼。不要求固定收录数量、固定正文预算或多级筛选。

1. **读取当期材料**：按采集契约取得本期预算化研究视图、行情、短资讯材料、热榜及日程；核验期次、生成时间和来源状态。不得使用其他期次替代。 核验成功后立即按采集契约解析并建立本轮待处理批次及预期条数；读取成功、输出计数或交接核验通过均不代表研究完成。
2. **分批轻度研究**：按采集契约使用 Python 已预分组的批次与引用编号，研究材料（含行情、日程、热榜及引用）累计硬上限80000字符、视图目标65000字符，除明确的虎嗅数量和讨论抽样上限外，不限制全轮候选数，不为预算随机删除候选。标题完整保留，模型视图RSS短材料最多180字符并按预算动态缩短，明确标识来源描述、截断或仅标题；材料不是已核实事实或模型摘要。一次阅读即可判断信息价值、语义归类、合并同事件报道、提炼足以支持日报的事实和观点。跨方向事件归入最合适的栏目。无价值或信息不足的候选允许跳过，无须逐篇出具理由；不强制扩展读取、阅读全文或主动联网搜索。程序没有给出充分事实时不得推断或编造。热榜排名、热度、检索词只能作为关注度线索，不代表公众意见或传闻属实；只在实际读到可追溯的知乎回答后归纳具体观点，注明社区、分歧和样本边界，不推断普遍共识。未标回答时间只说明本期观察到，不算近12小时新增事实。
3. **综合生成日报**：按采集契约完成日程缺口复核，基于各批保留信息和结构化行情、日程，形成固定五栏目正文。按实际价值排序、简述影响、按采集契约在剩余预算内取拟收录条目的来源链接及时间；清楚区分来源报道、观点及模型推断。不要为了覆盖而凑数，不必展示逐篇筛选记录。

### 3.1 最低完整性检查

保留八方向：行情、中国宏观、国际宏观、中国科技、国际科技、中国社会、国际社会、日程。生成前逐方向确认已读取可用材料，分别记录“已检查有收录”“已检查无新增”“数据受限”“未执行”。内部如实记录信源失败、材料不足、行情缺失及地区覆盖范围。对外是否提示按第2节判断，不能将没有材料当作没有新事件。允许遗漏个别资讯，不允许因执行中断遗漏整个方向。

**发布门槛与异常退出（唯一执行终局规则）**：

- 核验当期材料后立即依据程序生成的批次清单建立待处理批次及预期条数；每次独立工具调用仅允许输出一个原批次或恢复子范围；依次读取、核验、轻度研究并记录，禁止集中输出多个批次。只有完整读取且完成研究才记为完成；截断或不完整必须按采集契约逐级二分恢复，单条失败按契约重试，不得把截断直接认定为终局阻塞。检查原批次及子范围连续无重叠覆盖、预期与实际唯一研究条数、累计字符预算、批次完成情况及八方向状态。只要仍有可读取的待处理批次，下一步必须按采集契约实际调用工具提取并研究下一批；仍有未执行方向则继续处理并复查。不得进入最终回答阶段，不得以候选量大、研究尚未完成、仅完成交接、需要后续验证或主观判断资源不足为退出依据。
- 来源没有当期候选时检查来源状态及跨方向材料，再据实标记“已检查无新增”或“数据受限”；除契约列出的日程复核外不强制补查，不因单个信源或材料不足阻断其余方向。
- 仅当本轮存在实际可描述、按适用恢复或重试规则处理后仍不可恢复的阻塞，且无法继续必要步骤时，才允许以“本期执行未完成（非正式日报）”结束。须报告实际失败步骤、具体错误或限制、适用重试及其结果、已完成与未完成批次/方向和可用成果。执行资源限制必须有本轮实际发生的明确限制证据，不得将主观推测、耗时估计或尚未执行本身当作故障。局部阻塞不妨碍其他可执行批次继续研究。不得编造故障或虚报完成。
- 发布前核对日程复核清单与结果逐项对应，未处理的继续复核，已确认受限的按第 2 节处理，不阻断发布。全部可用材料研究完成、预期与实际读取条数核对、累计研究材料字符预算及八方向自检通过后，直接输出完整五栏日报。

模型只读，不修改仓库、生产数据、其他任务或调度，不触发或轮询采集。涉及投资行动时注明不是财务顾问。

## 4. 信源配置
优先批量读取数据表、聚合榜单和发布页。以下是程序采集的目标信源与可用路径，不是模型逐站打卡或补查清单；可选来源以本期启用状态为准。

| 模块 | 优先入口 | 按需补充 |
|---|---|---|
| 全球股指 | [Investing主要指数](https://www.investing.com/indices/major-indices)，[日经225官方](https://indexes.nikkei.co.jp/en/nkave) | 各市场收盘综述、官方指数及历史行情 |
| A股及港股 | 当日可靠本地收盘综述，结合全球指数表 | 东方财富、同花顺、智通财经、官方指数历史行情 |
| 商品 | [新浪伦敦金 CFD](https://finance.sina.com.cn/futures/quotes/XAU.shtml)、[新浪伦敦银 CFD](https://finance.sina.com.cn/futures/quotes/XAG.shtml)、[现货黄金 XAU/USD](https://www.investing.com/currencies/xau-usd-historical-data)、[现货白银 XAG/USD](https://www.investing.com/currencies/xag-usd-historical-data)、[LME 三个月铜日度报价](https://www.westmetall.com/en/markdaten.php?action=table&field=LME_Cu_cash)、[LME 官方价格](https://www.lme.com/en/Market-data/Reports-and-data/LME-Official-Prices)、[Investing 原油期货](https://www.investing.com/commodities/real-time-futures) | 同品种同口径历史行情、[LME 收盘价](https://www.lme.com/en/market-data/reports-and-data/lme-closing-prices)或可信财经报道；不同报价系列不得混算涨跌幅 |
| 宏观 | [国家统计局数据发布](https://www.stats.gov.cn/sj/zxfb/)、[Investing经济日历](https://www.investing.com/economic-calendar)、[Trading Economics日历](https://tradingeconomics.com/calendar) | [中新网财经](https://www.chinanews.com.cn/rss/finance.xml)、[BBC商业](https://feeds.bbci.co.uk/news/business/rss.xml)、[美联储公告页](https://www.federalreserve.gov/newsevents/pressreleases.htm)、其他各国统计机构、央行发布及可靠财经媒体 |
| 科技 | [Techmeme](https://www.techmeme.com/)、[新浪新闻](https://news.sina.com.cn/)科技入口 | [TechCrunch](https://techcrunch.com/)、企业公告、监管文件、论文、可靠科技报道 |
| 中国社会 | [今日热榜聚合](https://top.goodssoft.com/)（仅取知乎问题）、[知乎问题回答](https://developer.zhihu.com/docs?key=question_answers)、[虎嗅网](https://www.huxiu.com/)及其[RSS](https://rss.huxiu.com/) | [NewsNow知乎JSON](https://newsnow.busiyi.world/api/s?id=zhihu)、[百度热搜](https://top.baidu.com/board?tab=realtime)及[民生榜](https://top.baidu.com/board?tab=livelihood)、[IT之家](https://www.ithome.com/)、[知乎](https://www.zhihu.com/hot)、[豚榜](https://www.tunbang.com/)等可读榜单、聚合/API，[中新网社会](https://www.chinanews.com.cn/rss/society.xml)用于核实社会事件，不替代公众讨论 |
| 国际社会 | [BBC国际](https://feeds.bbci.co.uk/news/world/rss.xml)、[Google Trends 美国](https://trends.google.com/trending?geo=US)、[Hacker News RSS](https://news.ycombinator.com/rss) | [中新网国际](https://www.chinanews.com.cn/rss/world.xml)用于发现事件，新闻与检索热度不替代评论 |
| 日程 | 中国：[国家统计局](https://www.stats.gov.cn/sj/fbrc/bnxxfb/)、海关进出口快讯。美国：[BLS](https://www.bls.gov/schedule/)、[BEA](https://www.bea.gov/news/schedule/full)、[Census 零售](https://www.census.gov/retail/release_schedule.html)、[ISM PMI](https://www.ismworld.org/supply-management-news-and-reports/reports/rob-report-calendar/)。议息：[美联储](https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm)、[欧洲央行](https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html)、[日本央行](https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm)、[英格兰银行](https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates/) | 按采集契约使用同一指标的备用入口及定向复核 |

固定行情补充页：[创业板](https://www.investing.com/indices/chinext-price-historical-data)、[科创50](https://cn.investing.com/indices/sse-star-50-historical-data)、[KOSPI](https://www.investing.com/indices/kospi-historical-data)、[现货黄金](https://www.investing.com/currencies/xau-usd-historical-data)、[现货白银](https://www.investing.com/currencies/xag-usd-historical-data)、[LME 三个月期铜历史表](https://www.westmetall.com/en/markdaten.php?action=table&field=LME_Cu_cash)、[Brent](https://www.investing.com/commodities/brent-oil-historical-data)。
