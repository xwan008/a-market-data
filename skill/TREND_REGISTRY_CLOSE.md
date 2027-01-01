# 趋势榜收盘执行附录

按[主协议](TREND_REGISTRY_PROTOCOL.md)第1.2节依次执行。早间不加载本附录。所有步骤使用本轮固定的提交和 `RUN_DIR`。

## 一、独立发现与复核用数据

读取 `data/research/sector_discovery_model_input.jsonl` 首行和全部 `part_count` 分片。按 `columns/rows`、公共 `constants` 及 `raw` 还原，用 `industry_id` 关联 `id`。核对交易日、源审计 blob SHA、行业及逐日记录总数。

视图缺失、过期或不完整时从同提交原始行业审计重建，无法核验报 BLOCKED，不缩小范围。原始审计只供程序使用，冻结后才可用于模型核验。

~~~bash
python scripts/build_trend_model_input.py --audit data/research/sector_discovery_audit.json --output "$RUN_DIR/sector_discovery_model_input.jsonl"
~~~

`sector_discovery_audit.json` 的 `daily_structure` 为权威行情。按当轮映射和截至当轮的价格计算，与冻结的历史结论分开。前高前低计数只作线索。缺数据、覆盖不足或历史未验证须披露并补证。

**个股复核** 全量扫描后按需读取 `data/research/sector_member_daily.jsonl` 的表头及 `daily_structure_metadata.member_line` 指定行业行（从1计，最近5个交易日）。关键个股表现影响结论时，先按主协议选定样本和关键位，再调用只读程序。

~~~python
from scripts.trend_research_boundary import member_review
review = member_review(header, industry, trade_date, industry_code, codes)
~~~

`codes` 为六位证券代码列表。可传 `exclude` 剔除代码或 `levels={代码: (日期, "high")}`（可选 high/low/close）。逐日查看 `series`，引用 `facts[代码].quote` 或其比较结果，区分收盘超过、持平与盘中触及。对照 `sample` 和 `remaining` 的参与、突破、失守、超额和量比，分母各自有效。程序不判定核心股或突破。

`source` 用相对路径，仅该文件可附 `#L行号`。当日行号须匹配行业，历史保留原行号。盘中、缺失、错位、历史不足或关键位不明时，查同提交 `data/history_shards/*.json#stocks.history` 或当时可核验行情。量比未通过质量校验保留空值。

用 `TZ=Asia/Shanghai date -Iseconds` 记录 `scan_audit.independent_discovery_frozen_at`。`independent_discovery_by_direction` 按方向存核实的三级代码数组，方向内去重，跨方向可重合。无可核实代码填 `[]` 并按第1.3节说明，无发现填 `{}`。程序计数，查漏不得改写清单，按行业与来源核对。`source_latest_blob_sha` 填视图 Git blob SHA，重建时用已核验原始审计 SHA（首行 `source_blob`）。

### 冻结后查漏

按主协议第1.2节，程序查漏只读取同日有效的 v3 `crosscheck_shortlist`，按 `industry_code` 逐项复核。空清单不补位，缺失或校验不通过按辅助缺失披露。触发原因分为启动（LAUNCH）和延续（CONTINUATION）。二级行业与主题 core 同行去重并剔除自身后只作共振参考，related 只供研究。不手算权重、覆盖或排名。

推荐分数仅用于查漏排序。行情、相对强度、广度及有效样本按本节的全量行业数据逐窗口核实，正式确认引用 `daily_structure.series`。个股强势与连续性由模型按原规则复核。

`discovery_coverage_audit` 仅供核对二级分类、真实二级指数、商品及运价等外部价格和资料缺口，不生成或增补推荐名单。三级聚合不能冒充指数。外部价格无可靠来源或截止时点则标未覆盖，区分缺资料、否决和容量延期。

## 二、收盘草案

完成研究后再填写 `draft_registry.json`。模型提交本轮真实判断，`scripts/trend_research_boundary.py` 把增量展开成原有完整账本。完整草案仍兼容。只有跨日正式收盘使用下列简写，同日修订必须使用完整草案。

### 分组与证据

正式账本 `schema_version=3`。每个 `trends[]` 分组用 `trend_name#first_seen_trade_date` 作为稳定的 `episode_id`，新分组首日为当日，附 `supporting_evidence`。分组不存市场状态、D阶段、状态历史或独立退出结论。

每个分组的 `confirmation_audit` 只记录当日研究依据。

- `asof_trade_date`＝当轮收盘日；
- `market_environment` 取 NORMAL / EVENT_LIQUIDITY_SHOCK / RISK_OFF / MIXED / UNCERTAIN。`market_environment_reason` 说明可复核归因，`market_environment_source` 记录实际来源。市场级资金流入不能独立确认产业。
- `driver_type` 取 INDUSTRIAL_GROWTH / CONTENT_COMMERCIALIZATION / COMMODITY / DEFENSIVE / OTHER，商品类型须与 `trend_basis=COMMODITY` 一致。
- `catalyst_kind` 取 EVENT / SUSTAINED_DRIVER / COMMODITY_SUPPLY / UNVERIFIED。`catalyst_fact` 分清事实和预期，`catalyst_source` 记录来源，`catalyst_available_at` 为带时区的 ISO 时间，不得晚于当日北京时间18:30。
- **商品跨时区审计**：`trend_basis=COMMODITY`时，`confirmation_audit.commodity_price_review`记录`reference_status`（AVAILABLE/UNAVAILABLE）、`completed_reference`（已完成时段的`instrument/trade_date/price_basis/source/available_at`，缺失为null并说明）、`current_session_status`（OPEN/SETTLED/CLOSED/HOLIDAY/UNAVAILABLE）、`current_quote`（`observed_at/price_basis/source/finding`，无则null）、`completed_price_structure`（`status/finding/source`及`completed_sessions`）、`independent_supply_driver`（`status/finding/source`）及传导缺口 `transmission_gap`。无基准价时解释 `reference_gap`。缺证如实记录，不另设商品裁决。
- `strongest_counter` 说明最强反证或真实缺口，`decision_reason` 解释当日判断。首次确认及当日改证按下文核验。

跨日草案的 `scan_audit.state_migration_gate` 按上轮有效分组逐一记录。仍有行业行（含当天期限终局）的写入 `reviews[]`，提前移除全部关联的写入 `exits[]`。新增分组无需上一轮记录。每项仅含 `episode_id`、`reason`及 `evidence[]`。程序绑定原账本日期、SHA 和自动归档清单。

证据含 `trade_date`、`source`、`finding`、`dimension`、`direction=SUPPORT/COUNTER`、`impact=NORMAL/STRUCTURAL/CRITICAL`。行业事实带 `industry_code`，多日证据注明实际 `window_trading_days`。下调产业等级需要当日重大产业、供需、催化或商品反证。

- 环境三字段统一放在 `scan_audit.market_context`。程序展开到各主题。若判断不同，省略公共对象，逐主题填。两处同时提供须一致。
- 已有主题默认省略 `supporting_evidence` 和 `contrary_evidence`，不要把精简工作集当作完整历史回写。程序按主题周期为省略的列表继承历史，按 `reviews[].evidence` 中的方向追加原始事实，完全相同的记录只追加一次。不同日期、来源或判断均保留。当前复核证据须含本轮新增事实，旧证据不充当新证据。新主题仍提供实际证据。
- 新行业按下文提供完整首日周期。存量行业默认在唯一的 `episodes[0]` 只交 `episode_id`、`state_history_append` 和当日变化的字段。追加事件为对象，默认由当日日期、上一有效状态、当前 `market_state`、`daily_review` 和 `market_reason` 生成。无额外内容填 `{}`，核心样本变化在该对象写 `core_codes`。不能同时提交 `state_history`。程序只按有效行业代码与原周期匹配，不承接已结束的周期。
- 尚未确认的行业按当日判断显式更新 `d123_stage`、`d123_decision` 与结论日期。首次确认须提交 `confirmation_evidence`。已确认行业继续沿用首次决议与证据。程序不替模型生成理由、决定去留或自动续期。

新行业在 `industry_lifecycle.episodes` 只提交一个周期。`episode_id` 为 `industry_code#trigger_trade_date`。填 `trigger_trade_date`、`initial_discovery_basis`（ONE_DAY_SURGE / CONTINUING_STRUCTURE / SUSTAINED_FUNDAMENTAL / COMMODITY_STRUCTURE）、`trigger_evidence`、`state_history[]` 及上述三项首次验证字段。确认须同业当日 `SUPPORT` 包含 `MARKET_STRUCTURE`（STRUCTURAL/CRITICAL）、`MARKET_BREADTH` 与 `RELATIVE_STRENGTH`。同日纠错仅可核改当日首次确认的证据。无需各行业同步上涨。

### 证据与行情复核

来源限 HTTP(S) 或仓库 `data/`、`research/` 路径。同仓行情优先相对路径，GitHub 文件链接 `/blob/` 后填来源提交 SHA。说明须有实质内容，不限字数。

首次确认及当日改证使用完整行业样本。最近两个交易日每天至少3只有效收益样本且覆盖80%。1～2家仍可研究，不能首次确认。跨日期、全行业、核心组和剔除样本分句记录，历史报价句首标日期，累计标窗口。子样本涨跌家数须与行业相容。程序核对数字，模型核实成员与表现。

1. **报价与事实一致**。程序从 `data/research/sector_discovery_audit.json` 的 `daily_structure.series` 末两笔核对交易日衔接、样本、涨幅中位数、相对强度、上涨比例和前高前低家数。首次确认时自动在行业周期冻结 `confirmation_quote`，含来源、代码、日期、当日中位涨幅、相对市场强度、上涨家数及分母。模型分别解释三个维度，不必照抄数字。正文主动列明的报价仍核对，历史比较注明窗口。缺数、错日或冲突须纠正，不用解释覆盖错误。旧账本无结构化报价时沿用原报价校验。
2. **反证独立**。`strongest_counter` 说明实际不利事实或真实不确定性，不得复写 `decision_reason`。广度与相对强度较上一交易日同步下降时，在 `confirmation_evidence` 提供同日、同代码 `MARKET_BREADTH / COUNTER`，解释收窄及承接。若当日跑输市场，改用 `RELATIVE_STRENGTH / COUNTER` 并交代广度变化。直接引用上述行业审计文件时，程序用同一行业报价核验。其他来源须给出可核对的当日行业广度或相对值。核心组、剔除样本及旧日数据不能替代全行业事实。
3. **关键冲突须复审。** 当日跑输市场，或上述同步下降且行业中位数下跌，模型须解释反证为何未破坏延续性，并以独立、可核实的多交易日 SUPPORT 补证，填实际 `window_trading_days`。前者核对多日相对强度，后者核对多日市场结构（STRUCTURAL/CRITICAL），不得只给原快照增加窗口标签。无法补证则不确认。D2可继续候选，D3按原规则裁决。

`warnings` 提醒复核疑似把缺证、纯正向行情写成反证的表述，不阻断发布。核实发现错误则据实纠正。缺必要证据、错日、错数、错行业或改写历史仍阻断。

## 三、行业健康度与入选方向排序

迁移通过后，用 `scripts/trend_health.py` 计算。上一正式账本与健康度日期和末次观察必须匹配，不得重置。缺失窗口只用对应交易日冻结的同行业行情恢复。历史不足、样本小或必要行情不足时按程序显示待评估。健康度和保护状态不改变资格，前者仅按既定规则影响分数。比较限同一行业周期上次观察，任一端待评估则不可比。同日修订替换当日结果。

按 `scripts/trend_priority.py` 复算既定五项指标、权重和健康扣分。用样本合格且窗口完整的行业作当日参照。仅按实际交接行业各分项中位数评分，每方向只扣一次，按未舍入的总分降序，同分沿用草案原序。保护状态不参与。保留主题与健康度原序，`priority_scores` 按主题周期记录。缺少必要排序行情、参照为空、身份或名次不符停止发布。健康阈值与排序参数均未经独立样本外验证。

## 四、校验、提交和回读

核对源提交的三份正式文件、当天行情、模型输入和程序版本。使用冻结的健康度历史。首次无可比行业观察记 `NOT_COMPARABLE`，不继承主题评级。新发布和修订只接受账本 v3、交接 v2 和 `scope=SW3` 的健康度。联合校验按来源 SHA 绑定的行情复算得分及名次。设 `REGISTRY_BLOB_SHA` 为源提交的账本 blob SHA，在仓库根目录执行。

~~~bash
set -eu
python scripts/trend_research_boundary.py \
  --previous research/trend_registry.json \
  --previous-handoff research/trend_handoff.json \
  --previous-blob-sha "$REGISTRY_BLOB_SHA" \
  --previous-health research/trend_health.json \
  --health-output "$RUN_DIR/proposed_health.json" \
  --draft "$RUN_DIR/draft_registry.json" \
  --output "$RUN_DIR/proposed_registry.json" \
  --handoff-output "$RUN_DIR/proposed_handoff.json"
python scripts/validate_trend_publication_pair.py \
  --registry "$RUN_DIR/proposed_registry.json" \
  --handoff "$RUN_DIR/proposed_handoff.json" \
  --health "$RUN_DIR/proposed_health.json" --close-input-root .
~~~

漏审、缺必要证据、缺终局审计、数据不全、两项校验任一未通过均停止发布。

1. **直接提交**。两条命令均成功且状态为 PASS 后，以第二条返回的交易日和三枚 `proposed_*_blob_sha` 为传输凭据。直接按原始字节创建 Git blob，逐一比较返回 SHA，可复用未变的同 SHA 对象。禁止手抄、重新序列化、从日志拼接或回显正式文件。全部匹配执行第3步。
2. **仅技术条件不足时暂存**。只有无法取得同版执行环境或无法完整传输已核验文件时，才按[修订与暂存附录](TREND_REGISTRY_RECOVERY.md)第4.2节办理。缺数据、校验失败或 SHA 不匹配必须停止。提交竞争或回执不明按第4步处理。
3. **原子提交**。比较源提交与最新 main 的三份源文件、行业行情及模型输入、组装、计算、校验程序、主协议及本轮使用的附录。相关内容变化须基于最新源重新核验。以最新 main 为唯一父提交和基础树，仅引用三枚已核验 blob 的 SHA，路径仅限 `research/trend_registry.json`、`research/trend_health.json`、`research/trend_handoff.json`。仅备用作业发布在提交消息末尾单列 `Trend-Stage: trend-publish/<本轮随机串> <暂存结果提交的40位SHA>`。不合并暂存分支，不提交草案或回执。
4. **更新 main 前**按候选提交 SHA 回读三文件的 Git blob SHA，须与传输前凭据或暂存回执逐项相同，核对父提交、实际变更路径和交易日。非强制、指定预期父 SHA 更新 main。遇到 SHA 竞争或回执不明，先核查远端是否已发布同一组三文件，已发布只做回读。确认未发布才重新执行第3、4步，至多重试两次，仍冲突或状态不明则报告阻断。禁止强推或发布后单独补写。更新后核验 main 已包含本轮发布、三份 blob 仍完全一致及同轮校验结果，全部通过才报告 READBACK_PASS。

回读成功后按主协议第4节生成报告。
