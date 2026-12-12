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

### 3.1 唯一研究输入与禁止事项

模型研究的唯一资讯输入是本期 `research/global_digest_latest.json`（schema_version=3）中程序已采集、预处理和交接的内容。模型不得使用浏览器、搜索引擎、外部网页、联网搜索、主动补查或自行寻找替代报道；不得用模型既有知识填补本期事实缺口。模型只可分析交接快照中实际存在的正文、RSS全文、摘要、热榜条目、行情和日程。

程序采集器负责发现来源、抓取正文、提取正文、去重、时间校验和质量分级。模型负责判断信息价值、理解事实、归纳影响、比较主题、识别趋势和撰写日报。采集成功不等于正文成功；标题、URL、来源探测成功或短摘要均不等于全文。

如果某方向采集内容不足，模型必须如实标记覆盖不足或BLOCKED，不得通过外部搜索补齐，也不得将未执行误判为NO_NEW。可以在快照内部使用不同来源的已采集材料进行交叉印证，但必须区分独立来源与转载/同源内容。

禁止模型：
- 调用网页搜索、浏览器打开外部文章、访问新闻URL或搜索缺失信息；
- 将标题、热榜排名、RSS短描述写成已核实正文事实；
- 编造文章内容、发布时间、来源或跨来源印证；
- 把采集器的SOURCE_PROBE_OK解释为ARTICLE_CONTENT_OK；
- 修改采集快照、触发/重跑/轮询采集任务或提交采集请求。

### 3.2 数据契约与内容质量

正式输入必须满足 `schema_version=3`、`result_kind=global_digest`，且包含：
- `markets`、`gaps`、`current_window_feed_candidates`；
- `domestic_topic_candidates`、`calendar_candidates`、`calendar_source_status`、`discovery_sources`；
- `article_content` 和 `content_collection`。

文章内容状态：
- `FULL_TEXT`：程序提取到达到最低正文质量门槛的正文，模型可作为主要事实材料。
- `SUMMARY_ONLY`：只有达到最低长度门槛的RSS/页面摘要，模型可用于发现线索和有限描述，必须明确标注摘要证据，不得据此扩写未提供的细节。
- `UNAVAILABLE`：正文和合格摘要均不可用，不得作为事实证据；仅可在采集质量统计中提及。
- `PENDING`：采集流程未执行到正文提取，视为未执行，阻断正式发布。

每条内容必须有唯一 `article_id`、原始URL、来源ID、所属方向、抓取时间、提取方法、正文长度、内容哈希及错误信息（若有）。正文和摘要应保留在快照中，候选条目通过 `article_id` 和 `content_status` 关联。模型引用文章时必须保留来源URL和标题。

微博/知乎等热榜是公众关注线索，不是新闻事实。若只有问题标题/热度，没有对应已采集正文，只能作为“公众讨论话题”描述，不能声称已核实事件。日程使用已采集的结构化日程数据，并保留原始来源及时间精度。行情沿用现有14项口径、交易日和报价时间规则。

### 3.3 全局阶段状态机

每轮以 `edition.date + edition.session + snapshot Git blob SHA + protocol Git blob SHA` 唯一绑定。状态只能依次迁移：

| 阶段 | 完成条件 |
|---|---|
| `INIT` | 读取正式协议、采集契约和本期快照 |
| `DATA_READY` | 校验期次、Schema、时间、字段和数据缺口 |
| `CONTENT_READY` | 校验正文内容清单、质量分级、哈希、唯一ID及各方向覆盖统计 |
| `SCREENING` | 六方向全部候选和热榜条目完成去重、分类、价值排序；明确全文、摘要、不可用数量 |
| `RESEARCH` | 六方向逐项分析快照中可用材料，形成事实、影响、趋势、证据和不确定性记录 |
| `CALENDAR` | 完成快照内中国与国际未来七天日程核查；不得外部补查 |
| `AUDIT` | 八方向状态、证据引用、内容质量、来源独立性、行情口径和日程覆盖全部审计 |
| `PUBLISH` | 仅当审计通过才发布正式日报 |

阶段只允许相邻迁移，必须记录 `phase` 和有序 `phase_history`。阶段状态不能因模型生成文本而自动完成，必须有本期快照中的实际内容引用和研究结论。

### 3.4 八方向状态与证据账本

八方向：`markets`、`macro_cn`、`macro_intl`、`tech_cn`、`tech_intl`、`society_cn`、`society_intl`、`calendar`。每个方向维护独立状态：

- `PENDING`：未开始；
- `IN_PROGRESS`：正在分析；
- `COMPLETED`：按本期可用采集材料完成研究，且有可信证据；
- `NO_NEW`：已完整检查本方向所有可用材料，但没有值得收录的新信息；必须记录检查范围和原因；
- `BLOCKED`：采集快照中没有足够可用材料，或内容质量/覆盖缺陷使可靠分析无法完成；必须引用具体采集状态、缺口或失败记录；
- `UNEXECUTED`：必要的快照检查或分析未执行，非终态，禁止发布。

六个资讯方向记录候选总数、去重后数量、FULL_TEXT数量、SUMMARY_ONLY数量、UNAVAILABLE数量、分析数量、收录数量、淘汰数量及证据引用。允许方向因采集失败进入BLOCKED，但不得把BLOCKED伪装成NO_NEW。FULL_TEXT为主要证据；SUMMARY_ONLY只能支撑有限的线索性结论。纯标题热榜只可支持“热度/讨论存在”，不能支撑事件事实。

每条研究结论记录 `article_id`、`content_sha256`、证据等级（FULL_TEXT/SUMMARY_ONLY/TOPIC_SIGNAL/MARKET_DATA/CALENDAR_DATA）、事实摘要、分析判断、影响范围和不确定性。至少一条主要事实结论必须能追溯到FULL_TEXT；若某方向没有FULL_TEXT，只能报告该方向证据受限，不能虚构研究完成度。

行情方向逐项核验14项行情的实际值、报价时间/交易日、单位、口径、来源和缺口。日程方向分别核验中国和国际覆盖及事件时间精度；快照未提供的地区标记BLOCKED，不得外部搜索补足。

### 3.5 内容质量与采集诊断

模型只读取采集器已交接的正文，不承担网页可读性修复。若发现某来源大量UNAVAILABLE、正文长度异常、标题与正文不匹配、重复正文哈希、内容明显为验证码/导航/登录页，应在审计中记录为采集质量问题，并指出来源ID、错误类别和受影响方向。不得再次打开该网页或自行寻找镜像。

采集成功率按方向和来源统计：
- `FULL_TEXT` 成功率 = FULL_TEXT / 已尝试抓取数；
- `usable_content_rate` = (FULL_TEXT + SUMMARY_ONLY) / 已尝试抓取数；
- `UNAVAILABLE` 率及HTTP错误类型分布单独报告。
RSS全文与网页正文分别记录提取方法。转载同源文章按规范化URL/内容哈希去重，避免将同一篇稿件误认为多源证据。

### 3.6 最终审计与发布门禁

正式发布必须同时满足：
- 全局阶段已到AUDIT且审计通过；
- 八方向均为COMPLETED、NO_NEW或有明确采集缺口证据的BLOCKED；不存在UNEXECUTED；
- 六个资讯方向均检查了快照内全部候选及公众讨论条目，并完成价值筛选；
- 所有作为事实依据的文章均有FULL_TEXT正文和有效内容哈希；摘要与热榜仅按其证据等级使用；
- 至少存在一项可信当期成果，并能追溯到本期实际采集内容；
- 中国与国际日程覆盖、14项行情口径及全部缺口均已核查；
- 研究结论未引用快照外事实，未发生模型联网搜索或外部补查。

任一门禁不满足，发布状态必须为 `NOT_PUBLISHED`，报告标题使用“本期执行未完成（非正式日报）”，列出阶段、方向、正文覆盖率、采集失败类别及可用成果。允许发布采集质量报告，但不得包装成正式趋势日报。

### 3.7 恢复规则

运行账本绑定同一期次、快照SHA和协议SHA。上下文中断后仅可使用已保存且可验证的本轮账本与同一快照恢复；不得重跑采集、搜索外部网页或拼接不同期次数据。账本丢失时，未能由本轮证据证明完成的步骤标记UNEXECUTED并阻断正式发布。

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
