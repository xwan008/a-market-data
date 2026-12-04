# 全球重要资讯与趋势研判日报
版本：v1.3（社会热榜多入口）
适用：每日北京时间18:00，含周末节假日。

## 1. 目标与范围
每天稳定获取全球重要信息，去重、核验、简明汇总；重点解释发生了什么、为什么重要、值得关注什么。信息获取是核心，趋势研判是增值项。不做专业投研、评分、研究账本或强制个人建议。

- 股市：上证、深证成指、创业板、科创50、恒生、恒生科技、日经225、KOSPI、标普500、纳斯达克综合、道琼斯；简述A股成交额、市场广度与热点。
- 商品：黄金、白银、铜、原油（Brent或WTI，可兼列）；美元、汇率、美债等有重要变化时补充。
- 宏观：国内外重要经济数据、政策、央行和经济形势。
- 科技：AI模型、Agent、应用、芯片算力、机器人、消费科技、能源等实质进展。
- 社会：从普通人的生活与公众讨论出发，独立关注中国与国际的就业收入、消费与生活成本、人口家庭、教育住房、医疗养老、公共服务、生活方式、文化与价值观、制度及重要公共事件；不局限于政策、投资或AI，也不排除有意义的日常生活热点。
- 日程：未来七天重要经济、政策、科技及社会事件。

## 2. 固定采集入口
优先直接读取数据表、新闻聚合页、官方发布页；再沿链接读取必要的原文。不把下表变成逐站打卡清单。以下主入口经2026-12-04单轮可读性测试（不代表跨日稳定或全部内容均已核验）。

| 模块 | 优先入口 | 缺失时的获取路径 |
|---|---|---|
| 全球股指 | [Investing主要指数](https://www.investing.com/indices/major-indices)，[日经225官方](https://indexes.nikkei.co.jp/en/nkave) | 各市场当日收盘报道、指数官方或历史行情页；衍生报价不能冒充正式收盘 |
| A股及港股 | 当日可靠本地收盘综述，结合全球指数表 | 东方财富、同花顺、智通财经、官方指数历史行情；见下方固定补充页 |
| 商品 | [Investing商品表](https://www.investing.com/commodities/real-time-futures) | 对应历史行情页（见下方）或可靠交易所结算、财经报道 |
| 宏观 | [国家统计局数据发布](https://www.stats.gov.cn/sj/zxfb/)，[Investing经济日历](https://www.investing.com/economic-calendar)，[Trading Economics日历](https://tradingeconomics.com/calendar) | 各央行、统计机构官方发布，可靠财经媒体 |
| 科技 | [Techmeme](https://www.techmeme.com/)，[新浪新闻](https://news.sina.com.cn/)科技入口 | 企业公告、监管文件、论文和可靠科技报道；国内外均关注 |
| 中国社会 | [NewsNow知乎热榜JSON](https://newsnow.busiyi.world/api/s?id=zhihu)、[今日热榜聚合](https://top.goodssoft.com/)（微博、知乎、IT之家等）、[百度热搜](https://top.baidu.com/board?tab=realtime)及[民生榜](https://top.baidu.com/board?tab=livelihood)、[IT之家日榜](https://www.ithome.com/) | [知乎热榜](https://www.zhihu.com/hot)、[微博热搜](https://s.weibo.com/top/summary)或其他可读聚合/API；[豚榜](https://www.tunbang.com/)可辅助发现，但逐榜检查更新时间；定向核验原帖及当期报道 |
| 国际社会 | X（Twitter）：[Trends24全球及分地区热榜](https://trends24.in/)、[Reddit Popular](https://www.reddit.com/r/popular/)、[Google Trends](https://trends.google.com/trending?geo=US)（按不同国家和地区切换） | [GetDayTrends](https://getdaytrends.com/)及可访问的X原帖；Reddit地区或生活主题社区；[Hacker News](https://news.ycombinator.com/)补充技术与职业生活话题；当地非官方媒体和可靠报道用于事实核验 |
| 日程 | 上述经济日历，[美国劳工统计局日历](https://www.bls.gov/schedule/)，[美联储会议日历](https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm) | 其他官方发布日程及可靠媒体，按实际重要事件补充 |

固定行情补充页：[创业板](https://www.investing.com/indices/chinext-price-historical-data)、[科创50](https://cn.investing.com/indices/sse-star-50-historical-data)、[恒生科技](https://hk.investing.com/indices/hang-seng-tech-historical-data)、[KOSPI](https://www.investing.com/indices/kospi-historical-data)、[黄金](https://www.investing.com/commodities/gold-historical-data)、[白银](https://www.investing.com/commodities/silver-historical-data)、[铜](https://www.investing.com/commodities/copper-historical-data)、[Brent](https://www.investing.com/commodities/brent-oil-historical-data)。历史行情仍须确认日期及报价性质。Trading Economics市场页本轮返回404，新华网旧社会频道返回2023年内容，AP/BBC国际首页本轮不可读；不作为必经入口。

社会入口2026-12-04实测：NewsNow知乎JSON返回标题、链接、热度和updatedTime；微博NewsNow接口及知乎/微博平台直接网页和接口本轮不可读，但今日热榜聚合页返回微博、知乎等榜单。Trends24全球、美国、日本分小时热榜及GetDayTrends可读，X Explore直接访问失败。X官方趋势API需要授权，不新增账号、付费或部署依赖。百度、IT之家、Reddit Popular、Google Trends、Hacker News仍为可用入口。聚合页更新时间不代表每个子榜单更新时间（豚榜本轮微博榜显示四天前更新）；使用每个榜单的实际更新时间，X分小时榜单选择截止T之前的快照，过期或无法确认时间的榜单仅作线索，不能当作本期新增。官方媒体不作为社会热点发现入口，必要时仅用于核验事实。

## 3. 三步执行
1. 采集：以北京时间当日18:00为截止T，新闻关注(T-24h,T]，日程关注(T,T+7天]。先批量获取股指和商品，再分别扫描宏观、科技、中国社会、国际社会及日程，避免金融新闻占满研究资源。手动重跑仍遵守当日截止；提前运行必须注明实际截点，不假称覆盖18:00。滚动页面晚于截止的数据不可回填。
2. 筛选：检查实际交易日、新闻发布时间和事件时间；去重并优先保留重要新增事实。主入口失效、过期、数据不全或仅返回导航时，切换备用；仍缺失则按具体指数/商品/事件及日期定向检索，优先可靠原文或历史数据。基础行情尽量补齐，不因一次泛搜失败即整表留空；合理补查无结果则如实标记，避免无休止重复搜索。没有重要新增与未完成扫描分别说明，不硬凑新闻数量。
社会采集与筛选：优先批量读取国内聚合热榜/API及国际X分地区热榜、Reddit、搜索趋势，直接网页失败不等于该平台数据不可获取；合理切换可读入口，不重复遍历同一榜单。从这些入口分别发现有生活价值的话题，关注真实经历、消费与文化变化、普遍困扰及值得了解的新鲜事；过滤低价值八卦、营销、重复话题。热度仅表示平台关注，不代表社会共识或趋势；区分已核验事件与网友观点、个人经历，未经核实的指控不当事实报道。优先核验原帖发布时间、榜单时效与事件时间，不能确认属于截止窗口的不列为当日新增。不要用官方政策新闻或其他栏目重复内容填充社会部分。

3. 汇总：直接给事实、数字、变化及简明影响；有充分证据时才提炼趋势和观察点，不强行作长期推演。主要信息附实际数据页或报道链接。发布前快速确认各模块均已处理，日期、数据口径与引用准确。

## 4. 最小数据口径
- 股指列点位、涨跌幅（可得时）、交易日和收盘/盘中性质；美股取截止前最近有效常规收盘，亚洲及港股取截止前最近有效收盘，休市注明最近交易日。若衍生指数与正式收盘不一致，优先官方或可靠收盘综述；A股成交额、涨跌家数注明统计范围。
- 商品列价格、币种单位、现货/期货或供应商衍生报价、报价时间或交易日及可得涨跌幅。时间无法确认时用截止前最近有效历史收盘/结算并标注性质，不能将供应商历史收盘称为交易所结算。不同口径不直接比较，不猜数字。
- 新闻区分新增、背景与预测；重大政策、技术发布、经济数据优先原文，普通新闻可使用可信媒体。日程注明北京时间，未公布时刻不猜测。
- 无可靠证据不编造；部分缺失不阻塞其他内容。基础信息严重不足时明确标为不完整日报，而非正常完成。

## 5. 输出
A. 今日要点；B. 全球股市与商品（紧凑表格）；C. 宏观经济；D. 科技进展；E. 中国与国际社会（分列公众热点及生活观察，简述事实与讨论焦点，附原帖或实际报道链接）；F. 未来七天日程；G. 趋势洞察（仅有价值且有依据时输出，可包含个人启示）。
资讯以简明事实和必要解读为主，不设固定篇幅或新闻配额。无需强制复盘、职业/生活建议或重复审计。文末仅提示影响阅读的实际缺口。涉及投资行动时注明不是财务顾问。

## 6. 维护
本文件为唯一业务规则入口；定时任务每轮从main实时读取完整文件，无法读取则报告并停止，不用记忆规则代替。保留北京时间18:00每日调度，不引用截止后同日18:30趋势榜、19:00买点榜，不修改其他任务。不引入Python、外部工程依赖、评分、检查账本或固定验收流程。后续仅针对实际反复出现的采集问题更新信源和路径，变更记录于Git历史。
