# 全球重要资讯与趋势研判日报
版本：v1.4（聚合汇总版）
调度：每日北京时间18:00，含周末节假日。

## 1. 目标与范围
稳定获取全球重要信息，广泛采集、严格筛选、主题聚合、适度解读。回答发生了什么、为什么重要、值得关注什么；信息汇总为核心，趋势洞察按需提供。

- 股市：上证、深证成指、创业板、科创50、恒生、恒生科技、日经225、KOSPI、标普500、纳斯达克综合、道琼斯；简述A股成交额、市场广度与热点。
- 商品：黄金、白银、铜、原油（Brent或WTI，可兼列）；美元、汇率、美债等有重要变化时补充。
- 宏观：国内外重要经济数据、政策、央行及经济形势。
- 科技：国内外AI模型、Agent、应用、芯片算力、机器人、消费科技、能源等实质进展。
- 社会：独立关注中国与国际公众讨论及日常生活，包括就业收入、消费与生活成本、人口家庭、教育住房、医疗养老、公共服务、生活方式、文化与价值观、制度和公共事件。不局限于政策、投资或AI；有价值、有趣的生活见闻亦可收录。
- 日程：未来七天重要经济、政策、科技及社会事件。

## 2. 信源路由
优先批量读取数据表、聚合榜单和发布页，按缺口补查；同一信息不重复遍历多个入口。以下为采集路径，不是逐站打卡清单。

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

社会热点由公众平台发现，官方媒体不作为热点发现入口；核验事实可使用原帖、当事方声明、正式文件和可靠报道。平台网页不可读时优先切换可用聚合/API，不新增授权、付费或部署依赖。

## 3. 执行流程
1. 广泛采集：先批量获取股指、商品，再分别扫描宏观、科技、中国社会、国际社会和日程。主源不可读、过期或不完整时切换备用；仍有缺口则按具体对象及日期定向补查。合理补查后如仍缺失，明确说明，不反复泛搜。
2. 严格筛选与核验：优先保留重要新增事实、有生活价值或能拓宽视野的话题；过滤低价值八卦、营销、重复及无可靠依据的信息。依据第4节确认时间和数据性质；重大政策、技术发布、经济数据优先原文，普通事实可用可信媒体。只对入选话题进行必要核验。
3. 主题聚合：同一事件跨平台去重，相关事件按共同主题归纳，按信息价值排序，不按信源或热度堆砌；独立重要事件可单列，不强行关联。不同栏目避免重复叙述。
4. 简明汇总：给出事实、数字、讨论焦点及必要影响；仅在证据充分时提炼趋势或观察点。主要信息附实际数据页、原帖或报道链接。发布前确认各模块均已处理，日期、口径及引用准确。

## 4. 时间与数据口径
- 时间：截止T为当日北京时间18:00；新闻窗口(T-24h,T]，前瞻窗口(T,T+7天]。手动重跑仍用当日截止；提前执行注明实际截点，不使用截止后的信息。旧事件仅在有本期新增进展或可核验的持续讨论时收录，明确原事件日期及新增内容；无新增的旧素材只作必要背景。
- 股指：列点位、涨跌幅（可得时）、交易日及收盘/盘中性质；美股取截止前最近有效常规收盘，亚洲及港股取截止前最近有效收盘，休市注明最近交易日。衍生报价不得冒充正式收盘；A股成交额和涨跌家数注明统计范围。
- 商品：列价格、币种单位、报价性质（现货/期货/供应商衍生报价）、报价时间或交易日及可得涨跌幅。无法确认实时口径时用截止前最近有效历史收盘或结算并注明；供应商历史收盘不等于交易所结算，不混用口径比较。
- 社会：核对具体子榜单更新时间、原帖发布时间及事件时间；X分小时榜选择截止前快照。过期、晚于截止或时间不明的榜单仅作线索，不作为本期热度或新增证据；可另行核验截止前已发布的事实。区分事实、个人经历、网友观点和推论；平台热度不代表社会共识，未经证实的指控不当事实报道。
- 日程：采用可信发布安排，统一北京时间；未公布时刻不猜测。
- 缺失：不得编造。区分无重要新增与扫描不足；部分缺失不阻塞其余内容，基础信息严重不足时标为不完整日报。

## 5. 输出
A. 今日要点；B. 全球股市与商品（紧凑表格）；C. 宏观经济；D. 科技进展；E. 中国与国际社会（分地区、按主题聚合，提炼事实与讨论焦点）；F. 未来七天日程；G. 趋势洞察（有价值、有证据时输出，可包含个人启示）。

不设固定新闻数量和篇幅，不硬凑话题；不强制复盘、投资、职业或生活建议。文末仅说明影响阅读的实质缺口。涉及投资行动时注明不是财务顾问。

## 6. 维护
本文件是唯一业务规则入口，定时任务每轮实时读取main完整文件；不可读则报告并停止，不用记忆规则代替。保持北京时间18:00每日调度，不引用同日截止后的18:30趋势榜、19:00买点榜，不修改其他任务。不引入Python、外部工程依赖、评分、检查账本或固定验收流程。仅针对实际反复出现的问题更新规则和信源，测试历史及变更保留于Git历史。
