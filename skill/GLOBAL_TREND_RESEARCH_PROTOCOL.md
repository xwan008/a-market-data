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

本节同时定义唯一执行状态机、阶段完成条件、恢复规则和正式发布门禁。模型必须按阶段推进，不得把“已读取数据”或“已生成文本”当作研究完成。50篇为全轮资讯正文读取硬上限；行情和日程正文不计入该预算，但必须记录实际读取与核查。

### 3.1 全局阶段状态机

每轮以 `edition.date + edition.session + snapshot Git blob SHA + protocol Git blob SHA` 唯一绑定运行身份；不得把其他期次、旧快照或旧协议的状态带入本轮。

阶段只能按以下顺序迁移，不得跳步：

| 顺序 | 阶段 | 进入条件 | 完成条件 |
|---|---|---|---|
| 1 | `INIT` | 新运行 | 已读取本协议、采集契约和当期数据 |
| 2 | `DATA_READY` | INIT完成 | Schema、期次、更新时间及输入字段校验完成；记录行情缺口 |
| 3 | `SCREENING` | DATA_READY完成 | 六方向全部候选标题、来源、链接、时间已完整读取、分类、去重、排序并计数 |
| 4 | `RESEARCH` | SCREENING完成 | 六方向按基础预算完成正文研究，记录每次读取及结论 |
| 5 | `SUPPLEMENT` | RESEARCH完成 | 对所有触发条件的方向完成一次集中补查；未触发者明确标记NOT_REQUIRED |
| 6 | `CALENDAR` | SUPPLEMENT完成 | 中国和国际未来七天日程均完成读取、覆盖检查及必要补查 |
| 7 | `AUDIT` | 前述阶段完成 | 八方向状态、证据、预算、补查和遗漏补做全部核验，发布门禁检查完成 |
| 8 | `PUBLISH` | AUDIT通过 | 发布正式日报；若门禁不通过，只能发布执行未完成报告，不得标记PUBLISH |

阶段状态迁移必须逐步记录在本轮运行账本 `phase` 与有序 `phase_history` 中。只允许相邻阶段迁移；工具失败、上下文中断或阶段未完成时保留最后一个已验证检查点，不得将阶段推进到下一状态。每个阶段记录开始/完成状态、实际工具结果引用、完成时间及未完成原因。行情补查可按数据缺口处理，不阻断其他方向；但行情方向仍须给出COMPLETED或BLOCKED终态。

### 3.2 八方向独立状态

八方向为：`markets`、`macro_cn`、`macro_intl`、`tech_cn`、`tech_intl`、`society_cn`、`society_intl`、`calendar`。六个资讯方向必须各自维护状态，禁止用总候选数或其他方向的完成情况代替。

每个方向使用以下状态：

- `PENDING`：尚未开始。
- `IN_PROGRESS`：正在执行当前阶段。
- `COMPLETED`：规定步骤完成且有可信成果。
- `NO_NEW`：规定步骤完整执行，但无值得收录的新内容；必须记录筛选范围、实际研究数量及无新增理由。
- `BLOCKED`：已实际尝试，首选及合理替代来源仍不可用或关键事实无法核实；必须有尝试记录、失败结果、替代来源核查和客观原因。
- `UNEXECUTED`：必要步骤未执行、未读取或未完成；这是非终态，绝不允许正式发布。

六个资讯方向另记录 `screening_complete`、候选数、初筛合格数、排序结果、正文读取数、收录/淘汰结果。研究结束后状态必须是COMPLETED、NO_NEW或有充分尝试证据的BLOCKED。标题候选为空不自动等于NO_NEW，必须核实采集覆盖和必要的补查条件。

补查单独记录 `supplement_required`、`supplement_attempted`、`supplement_result`、查询范围、实际结果及新增候选。若初筛合格候选少于8篇、关键候选无法核实或必要平台候选缺失，必须触发补查；只有实际执行一次集中补查后，才能将该方向转为完成状态。若补查仍无法取得资料，按BLOCKED规则记录真实尝试及合理替代，不得伪装为NO_NEW。未触发补查时明确记录NOT_REQUIRED及触发条件检查结果。

行情方向记录14项行情逐项读取状态、实际来源、报价时间/交易日、口径、缺失与异常；个别行情缺失可在方向整体完成时标注缺口，不得用未读取替代暂无。日程方向必须分别记录中国与国际覆盖核查；任一地区未检查即UNEXECUTED，必要补查完成或客观受限后才可终态。

### 3.3 正文预算与证据账本

六方向各8篇基础预算（共48篇），另留2篇机动；全轮累计最多50篇。每次正文读取计1篇，包括失败、页面不可读和内容不足；只获取标题、来源、链接及时间不计篇数。行情和日程独立处理。

本轮账本必须记录：
- 每次正文读取的唯一URL、所属方向、候选标识、来源、读取结果（READ/FAILED/INSUFFICIENT）、读取顺序及对应事实核验结论；
- 同一URL不得重复读取；首选来源不可用或内容不足时，在预算内最多再读取1个替代来源；
- 六方向各自的基础预算消耗、未用额度、机动额度分配及分配理由；
- 补查和遗漏补做的正文读取同样计入50篇，不能因阶段切换重置预算；
- 事实、观点、传闻分别标识；每项收录内容必须有实际读取的可追溯来源和日期，未读取标题不能作为已核实事实。

恢复时沿用同一运行身份、最后已验证阶段、已完成方向结论、已读取URL集合和剩余预算。只恢复未完成步骤，不重读已完成来源、不清空已完成阶段、不改变已核实结论。若原账本不可用，不得声称已恢复或继承进度；只能依据可验证的本轮实际证据重建账本，无法确认的步骤标记UNEXECUTED并按补做规则处理。不得为恢复而重新触发采集、轮询或提交采集请求。

### 3.4 生成与最终审计

生成正文前，先完成八方向审计。对每个方向检查：
1. 所有应读取的候选标题、来源、链接和时间均已纳入初筛；六资讯方向有候选数、初筛数及排序记录。
2. 正文研究达到方向基础预算用完或高价值候选耗尽；所有读取（含失败）均计入全轮50篇。
3. 触发的定向补查已实际执行一次；未触发者有NOT_REQUIRED依据。
4. 已记录收录、淘汰、无新增或客观受限的证据与原因。
5. 日程同时核查中国与国际，行情记录14项读取情况及口径/缺口。
6. 没有未处理的UNEXECUTED步骤；如有，按3.5节补做一次。

最终审计账本必须包括：运行身份（edition、snapshot SHA、protocol SHA）、阶段历史、八方向终态、各方向候选/初筛/正文读取数量、50篇预算消耗、唯一URL集合、补查触发与实际结果、日程地区覆盖、行情读取与缺口、当前可信证据数量、审计结论和阻断原因。审计只可引用本轮真实工具结果，不得凭模型回忆补填“成功”。

### 3.5 遗漏补做与发布门禁

AUDIT发现UNEXECUTED时，只对未执行步骤补做一次，沿用原运行身份、原已完成证据、原唯一URL集合和全轮剩余预算；每方向补查次数仍最多一次。补做后重新审计。仍未完成则保留UNEXECUTED，不得无限重试或将其降级成NO_NEW/BLOCKED。

正式发布必须同时满足：
- 全局阶段已到AUDIT且最终审计通过；
- 八方向均为COMPLETED、NO_NEW或有实际尝试及替代来源证据的BLOCKED；
- 六资讯方向均完成初筛、正文研究及所有必要补查；
- 中国与国际日程覆盖均已核查；
- 正文读取总数不超过50、无重复URL、预算分配及替代来源规则合规；
- 至少存在一项可信的当期成果（行情、资讯或日程），并能追溯到本轮实际读取证据。

只有全部条件满足才允许迁移至PUBLISH并发布正式五栏目中文日报。否则发布状态必须为 `NOT_PUBLISHED`，报告标题使用“本期执行未完成（非正式日报）”，列出未完成阶段、方向、缺失步骤、已尝试的替代方案、预算及可用成果。禁止以部分日报内容、模型自评或空候选证明流程完成。八方向均无UNEXECUTED且至少有可信当期材料时，才允许正式发布；BLOCKED须明确披露，不得隐去。

### 3.6 恢复与运行账本的边界

运行账本是本期模型研究的检查点，不是采集数据，也不是下一期的研究输入。它只绑定当前edition及两个Git blob SHA，不进入 `research/global_digest_latest.json`，不改变采集数据，不作为历史研究依据。跨阶段恢复必须保留账本和实际证据引用；跨期必须新建账本。当前执行环境若不能可靠保存账本，则在同一连续执行上下文中维护；上下文丢失后不得假称可恢复，应按3.3节重建和补做。

模型不得修改仓库、采集数据、其他任务或生产调度；不得主动触发采集、提交采集请求文件或轮询。涉及投资行动时注明不是财务顾问。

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
