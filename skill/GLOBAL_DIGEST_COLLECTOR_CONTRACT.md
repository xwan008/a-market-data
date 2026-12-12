# 全球日报采集执行契约

业务以[正式日报协议](./GLOBAL_TREND_RESEARCH_PROTOCOL.md)为准。

- Cloudflare 每天北京时间07:40、19:40触发公开仓库 main 的 global-digest-source-research.yml，模型07:45、19:45启动。原有信源、行情、日程、调度和市场口径保持不变。恒生、日经225、KOSPI优先Yahoo最近有效完成交易日的日K，东方财富日K备用；跳过未完成日K的空值，通过独立交易日校验选取有效历史日K，涨跌幅采用同源相邻交易日。
- Python 读取已有 RSS，清洗描述并限制每篇最多300字符，优先完整句段，标明来源描述、截断或仅标题。不主动抓取文章全文，不判断语义价值。禁止打印原文、上传公开artifact或提交含短材料的临时处理文件。
- 公开仓库 xwan008/a-market-data 的 research/global_digest_latest.json 仍为 schema_version=2 的元数据快照，不含RSS描述或短材料，保持原有接口。独立私有仓库 xwan008/global-digest-private 的 main/research/global_digest_latest.json 为 schema_version=3 的完整本期研究交接，包含相同结构化行情、热榜、日程、来源状态及当期候选的 research_material、related_news、material_coverage。两个快照使用相同edition、run_id、scheduled_at、prepared_at。私有仓库只存数据，不运行Actions，不接入公开Pages，不公开共享。
- 公开仓库工作流通过只授权目标私有仓库 Contents 读写的 GLOBAL_DIGEST_HANDOFF_TOKEN secret 执行私有交接。写入前验证目标仓库确为private，检查期次、300字符边界、材料计数及新旧期次顺序；写入后验证目标仍为private且字节一致。失败不回退到公开文本存储。清理runner上的临时材料。每期只更新同一个文件，不另建历史资讯库；Git提交历史仍可能保留旧版本，私有不等于消除版权或来源条款约束。仅限个人研究，勿公开转载原文，不接入明确禁止该类处理的来源。
- 模型实时读取公开main的正式协议及本契约后，调用 GitHub fetch_file（repository_full_name=xwan008/global-digest-private、ref=main、path=research/global_digest_latest.json），解析 result.content，核验 schema_version=3、edition.date/session、cutoff_at、prepared_at、material_coverage 及来源状态。无法读取本期私有包时报告执行未完成；公开schema2快照不能冒充短材料交接成功。不主动联网补查、不触发或轮询采集、不写入仓库。
- 按来源与六个资讯方向分批读取，一次完成筛选和事实提炼；同URL且同标题可合并展示但保留来源，不同主题共用入口URL不得合并。RSS内容是来源材料而非已核实事实。行情涨跌幅用change_pct；检查中国和国际日程、八方向完整性并披露缺口。无固定收录数、50篇正文预算、强制补查或多级筛选。
- 上线前需要创建并初始化指定私有仓库（main分支），关闭该仓库Actions并授权ChatGPT GitHub连接读取，配置上述secret；完成真实写入、读取及当期五栏日报端到端验证后再冻结。PR测试只做离线回归和真实RSS统计，不发布生产数据。来源使用条件仍适用；公开仓库禁止短材料泄漏。
