# 全球日报混合采集架构：研究记录（非生产协议）

## 状态
2026-12-06，启动独立验证。不修改 main、正式协议、已有定时任务、Cloudflare 或生产发布路径。
现有 requirements.txt 已包含 requests、pandas、akshare==1.18.94；不升级依赖，不引入新服务。
现有盘中采集使用 GitHub Actions + JSON 快照 + 模型读回，可复用工程模式，不复用其交易业务规则。

## 第一阶段：信源可用性与采集成本
| 模块 | 研究候选 | 目前证据 / 未验证项 |
|---|---|---|
| A股4指数 | AKShare index_zh_hist_em，代码000001/399001/399006/000688 | 文档字段明确；真实网络、证券身份、最近完整交易日仍待验证 |
| 港股2、美股3、日/韩2 | AKShare index_global_spot_em 发现映射，index_global_hist_em；原Investing历史表作为备选 | 先获取实际供应商代码、名称及历史字段，不用实时最新价冒充收盘 |
| 商品4 | AKShare futures_global_spot_em、futures_global_hist_em；原Investing历史表备选 | 铜HG00Y仅作接口探针；必须验证具体合约/连续合约、计价单位、交易日及收盘/结算口径 |
| 微博/知乎 | 现行协议NewsNow JSON、现有热榜备用入口 | JSON返回不等于有效榜单；检查id/status/items/URL、更新时间、缓存和截止；实测待完成 |
| 官方日程 | 国家统计局年度日程、海关年度公告、BLS官方ICS、Fed会议表 | BLS官方提供ICS；国家统计局页面入口已可被网页工具读取；解析和日期覆盖待验证 |
| 新闻与其余热点 | 原科技、宏观及国际社会信源 | 后续研究RSS/结构化入口；模型继续读候选原文和独立补查，不能由标题推测观点 |

资料：
- https://github.com/akfamily/akshare/blob/main/docs/data/index/index.md （公开现行文档，不能代替仓库固定版本实测）
- https://www.bls.gov/help/hlpiCAL.htm
- https://www.stats.gov.cn/sj/fbrc/bnxxfb/
- https://newsnow.busiyi.world/api/s?id=zhihu
本地研究容器实际对知乎、微博、BLS ICS、国家统计局四个URL的DNS解析均失败；未获得HTTP响应。网页工具的知乎JSON呈现不完整，微博和ICS读取失败，不能算Python采集成功。NBS页面、BLS官方ICS订阅说明、AKShare文档可读，仅为入口证据。独立CI探针验证实际网络，不用样例替代实采。

## 目标交接（待实现）
一个带schema_version、run_id、slot、cutoff_at、started_at、finished_at、source_attempts的 JSON 快照。
- markets：固定15项规范id、供应商真实代码、instrument/contract、price、change_pct或null、unit、quote_type、trade_date、source_url、observed_at、session_validation。不同口径不可混算；连续合约换月不能直接比较不同合约。
- calendars：国家/地区、标题、当地日期时间与时区、北京时间或仅日期、官方/转载来源、日程版本；中国和国际独立标记扫描状态。
- candidates：标题、来源、URL、真实发布时间（未知为空）、榜单观测时刻与缓存更新时间（分别保留）、可用摘要/文本证据。网页外部文本一律是不可信数据，不可作为模型指令。
- coverage：每条必需行情缺口、每类来源请求结果、时间验证、失败原因；未验证时间的候选仅为线索。
- 模型收到快照后独立核验原文、补查缺口并筛选；最终还需核验必要的国内外扫描覆盖与事实，程序的结构化校验不等同于新闻价值判断。不得由模型虚构缺失价格。

## 时间与发布约束
保持现行07:45 / 19:45北京时间的信息截止，采集与模型消费解耦但不能把提前采集的热榜假称截止时状态。上线前验证真实调度延迟、快照ready时刻和消费者匹配机制，不能只假定GitHub Actions准点；用真实轮次和时间校验，不读取旧轮次冒充新轮次。历史重跑只用原截止之前的证据/存档，当前热榜不能倒填。休市有效行情可复用但每个市场独立检查交易日历、节假日及完成交易时刻。
生产实现必须在程序层阻断15项核心行情缺失、错误标的、错单位、未来/过期行情、重复标的、错误轮次或快照读取失败；宏观/科技/社会/日程的国内外必要扫描与语义核验仍需完成。真实无重要新增不是采集失败。门槛失败只发异常通知，不发布半成品；不更改生产协议直至验证通过。

## 研究实验及验收
1. 本PR探针仅验证接口返回/字段与部分格式，不计算行情完整率，不判定时效，不生成日报。记录失败、耗时、重试；无API密钥、不接触持仓。
2. 根据真实探针结果冻结供应商代码映射与日期、单位、收盘语义；建立最少两个可独立验证的行情路径（不同上游，不把同一供应商封装当独立备用）。
3. 实现15项完整性校验与独立市场日历；以正常交易日、各市场休市差异、周末、限流/超时、空表、错标的、日期/单位冲突、缓存旧轮次、历史重跑等验证。
4. 验证热榜存档及国内外日程解析，覆盖来源变更、日期和时区、夏令时、公告调整。再测试宏观科技候选采集，仍保留模型开放联网能力。
5. 对同一批次比较现有模型流程与程序+模型：核心价格可追溯率、时间错误、采集和补查耗时、缺口原因、模型调用负担、热点价值与日程遗漏。建议至少7个自然日（14个早晚轮次，覆盖周末），模拟注入故障必须阻断，任何错误报价/过期快照不得当作通过。该样本门槛是建议研究标准，不是已验证结论。
6. 达标才提出最小生产接入方案、运行成本和回滚方案，单独确认后合并及同步任务；不新增常驻服务或平行正式日报。

## 使用方法
python scripts/global_digest_source_probe.py --self-test
python scripts/global_digest_source_probe.py --output global_digest_probe.json

本地文件为研究产物，非正式快照；CI只上传临时artifact，不写main。探针支持部分失败并保留诊断，PROBE_OK仅代表格式/非空响应通过初筛，绝非生产数据有效。尚未实现15项完整采集、备用切换、独立市场日历及正式发布门槛，不能提前上线。

## 第二、三轮实测与收敛记录（2026-12-06）
第二轮 run 47588597816 / artifact 15961547669 实际读取：31项探针20项通过（约30秒，16项离线检查通过）。A股四项腾讯与新浪均返回12月4日报价，最大相对差异不足0.001%；AKShare 固定版本 index_zh_hist_em 不存在（AttributeError），全球指数目录本轮JSONDecodeError，铜历史连接断开。NewsNow、BLS主站及ICS均HTTP403；今日热榜返回50条微博和49条知乎外链，BLS官方镜像月表返回6条日期记录。Yahoo 14/15通过，恒生科技为CURRENCY_MISMATCH；不可取消币种/身份验证。Yahoo黄金、白银、铜及Brent历史条目末值分别为3783.30、45.683、5.578、91.63；这只是供应商候选，不能与其他合约、报价口径直接对比，也不能当官方结算价。Yahoo部分指数仅有一根日线，不能自行补算涨跌幅。
第三轮默认不再请求已确认失败或不能证明日期的AKShare目录、NewsNow、BLS主站/ICS，以及重复的Yahoo A股。腾讯/新浪A股保持双路研究交叉核验，Yahoo海外及商品候选保留，恒生科技单独提取原始元数据并试现有Investing历史表，未通过验证不纳入快照。国内热点保存全量外链而非5条样例；BLS保留月表全部日期行作为候选。增加研究快照脚本、程序化A股源冲突与日期校验、候选时间边界、缺项标记；显式expected-dates仅用于研究，不视为已验证的市场日历。期货涨跌幅留空，待合约及前一交易日证据确认。历史重跑不得用截止后热榜替代原轮次。snapshot永远production_ready=false、verified_market_count=0、publication_gate=BLOCKED_RESEARCH_ONLY；不允许模型消费为正式价格。当前尚未完成独立市场交易日历、恒生科技映射、期货合约口径、NBS结构化日期、国际热点和宏观科技采集。第三轮CI结果待读取，不宣称通过。无正式任务、main及Cloudflare改动。

## 第四轮：补齐指数候选和日程解析（2026-12-06）
第三轮最新 run 47589151113 / artifact 15962007231 已下载解压，16/17探针初步通过，4.75秒，25项离线检查通过，14/15行情候选、0/15正式验证。恒生科技原始元数据 HSTECH.HK、INDEX、HKG、Asia/Hong_Kong、Hang Seng TECH Index、currency=null；单个历史点3469.139892578125（供应商时间1796371714），Investing历史表HTTP403。官方指数身份资料：https://www.hsi.com.hk/en-hk/indexes/all-indexes/index-details/?seriesCode=hstech 。只对精确身份匹配的恒生科技指数点数接受币种字段缺失的研究候选，保留raw null及独立reference_currency，不接受USD等明确冲突币种/ETF/错误名称/交易所，不解除正式门槛；仍需独立收盘核验和交易日历。商品供应商名称分别Gold Feb 27、Silver Mar 27、Copper Mar 27、Brent Crude Oil Last Day Financial Futures；CME官方合约规格确认计价单位（黄金/白银USD/troy oz，铜USD/lb，BZ USD/bbl），但Yahoo连续映射、合约月份、当日收盘/结算语义尚未独立核实，不计算涨跌幅。参考 https://www.cmegroup.com/markets/metals/precious/gold/specs 、https://www.cmegroup.com/markets/metals/precious/silver/specs 、https://www.cmegroup.com/markets/metals/base/copper/specs 、https://www.cmegroup.com/cn-s/markets/energy/crude-oil/brent-crude-oil-last-day.html 。
本轮加入统计局年度表按年月日、星期、时刻解析（实际HTML结构仍待CI实测；年度计划并非最新调整证明），BLS月表候选按Eastern时区换算北京时间并过滤未来七天，加入Techmeme及Hacker News RSS候选探针、发布时间和观察时间过滤，不视作国际公众热点全覆盖或国内外宏观科技扫描完成。当前运行仍为研究快照，任何行情未取得独立会话及口径证据不标正式有效。实际历史重跑需要原截止前存档，CI现在的采集不能假称原早报热度。后续必须完成交易日历、期货合约、其余国内外日程及公众讨论覆盖，并从真实CI产物继续回归；不改main、正式定时任务。第四轮测试结果尚待核实。
