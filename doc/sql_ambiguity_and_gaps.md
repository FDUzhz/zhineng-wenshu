# SQL 答案歧义与知识缺口汇总

> 来源：对比 `question_answer_for_test.md`（自写答案）与 `question_answer_for_test_GT.md`（标准答案）后整理
> 目的：记录所有需要向业务方补充确认的概念、术语、数据源和口径

---

## 一、概念/术语定义不明确

### Q-030 · 各经销商本月出库动销次数汇总

| 项目 | 内容 |
|------|------|
| **问题** | "出库动销"的确切定义是什么？ |
| **可能误解** | 可能理解为从仓库出库给经销商的次数（`lgs_outstoredetails`），也可能理解为经销商扫码动销次数（`afe_scanqrcode_record`），或经销商自己向下级出货的次数（`lgs_clientoutstoreorderdetails`） |
| **标准答案状态** | ⚠️ 待确认口径，SQL 待补充 |
| **建议补充** | 明确"出库动销"的数据源、统计粒度（次数/数量）、是否含窜货 |

---

### Q-030b · 本月各门店动销行为综合汇总

| 项目 | 内容 |
|------|------|
| **问题** | "动销行为"包含哪些组成部分？ |
| **可能误解** | 仅将 `afe_scanqrcode_record` 中 `IsChannelAwarded=0` 的扫码作为动销 |
| **标准答案** | 动销 = **四源合并**：①门店抽奖（`afe_activity_record` + `SuitableTarget='Store'`）②门店售出（`afe_scanqrcode_record` 全量扫码）③会员抽奖（`afe_activity_record` + `SuitableTarget='Customer'`）④会员积分（`mka_integraldetails` + `PointType=0`） |
| **建议补充** | 明确"动销行为"的标准口径定义，以及各来源是否需要去重合并；"综合汇总"按哪些维度输出（门店/经销商/省份/产品/分销商？） |

---

### Q-034 · 哪些经销商超过 90 天没有出库动销记录

| 项目 | 内容 |
|------|------|
| **问题** | "出库动销"在此语境中是指扫码动销还是仓库出库？ |
| **可能误解** | 可能用 `afe_scanqrcode_record` 的最后扫码时间判断，也可能用 `lgs_outstoredetails` / `lgs_clientoutstoreorderdetails` 的最后出库时间判断 |
| **标准答案状态** | ⚠️ 待确认口径，SQL 待补充 |
| **建议补充** | 明确判断依据（扫码记录 vs 出入库记录）、90天是否可配置 |

---

### Q-040 · 各分销商名下本月出库动销次数和会员数

| 项目 | 内容 |
|------|------|
| **问题** | 分销商的"出库动销次数"和"会员数"分别从哪个数据源取？ |
| **可能误解** | 出库动销可能来自 `lgs_clientoutstoreorderdetails`（经销商出库明细）或 `afe_scanqrcode_record`（扫码动销）；会员数可能来自 `mka_memberses.DistributorName` 或 `lgs_clients` 下级关联 |
| **标准答案状态** | ⚠️ 待确认口径，SQL 待补充 |
| **建议补充** | 明确分销商识别规则、动销数据源、会员归属口径 |

---

### Q-056 · 某活动的出库数量、实际售出数量和扫码率

| 项目 | 内容 |
|------|------|
| **问题** | "出库数量"的数据源是什么？"实际售出"如何定义？ |
| **可能误解** | 出库 → `lgs_outstoredetails`（仓库出库明细），售出 → `afe_scanqrcode_record`（消费者扫码） |
| **标准答案** | 出库 → 码包出库表（`afe_code_package` + `afe_code_package_detail`，`Status >= 2`），售出 → `afe_activity_record`（活动参与，排除返利） |
| **⚠️ 实测发现** | 标准答案引用的 `afe_code_package` / `afe_code_package_detail` 在 ClickHouse `fengling20191112` 中**不存在**。实际存在的是 `afe_activity_code_package`（字段：`ActivityId, CodePackageId, CreatedAt, CreatedBy, CustomerId`），且无对应的 `_detail` 明细表。此题的 ClickHouse 版 SQL 需重新确认数据源。 |
| **建议补充** | ClickHouse 中"活动码包出库数量"的对应表/字段；出库数量是否按码包维度；扫码率的分母 |

---

### Q-057 · 某活动的红包发放金额和礼品发放金额

| 项目 | 内容 |
|------|------|
| **问题** | 红包和礼品的分类字段是哪个？枚举值是什么？ |
| **可能误解** | 使用 `PrizeSubType`（INT 枚举：2=定额红包、3=随机红包 vs 1=外购实物、5=企业产品） |
| **标准答案** | 使用 `PrizeType`（String 类型：'1'=红包、'2'=礼品），且只统计 `Status=1`（已发放） |
| **⚠️ 实测发现** | 查询 ClickHouse `afe_activity_award` 实际数据，`PrizeType` 列的真实值为 **"Virtual"、"Material"、"ThirdPartyCoupon"**，并非标准答案中的 '1'/'2'。标准答案可能基于 MySQL 环境或不同客户的数据。`PrizeSubType`（INT）的枚举值在 ClickHouse schema 中有完整注释（1-16），在实际数据中更稳定。 |
| **建议补充** | 确认当前 ClickHouse 环境中红包/礼品的正确分类方式——是用 `PrizeType`（String）、`PrizeSubType`（Int）、还是两者组合？ |

---

### Q-063 · 某活动各门店的红包发放次数排行

| 项目 | 内容 |
|------|------|
| **问题** | 红包如何区分不同面额？ |
| **可能误解** | 按 `PrizeSubType` 筛选红包类型 |
| **标准答案** | 按**活动名称** `LIKE '%1元%' / '%2元%' / '%10元%'` 区分，说明红包面额体现在子活动命名中 |
| **建议补充** | 确认红包面额是否始终通过活动名称体现；是否存在结构化的面额字段；红包与礼品的分界线 |

---

### Q-S04 · 本月异常查询记录有多少？异常类型分布如何？

| 项目 | 内容 |
|------|------|
| **问题** | "异常查询"包含哪些 `QueryStatus` / `FQryStatus` 状态？ |
| **可能理解** | `QueryStatus IN (3,4,6)` + `IsSuspicious=1` |
| **标准答案** | `QueryStatus IN (3,4,6)` + `FQryStatus=2`（窜货）+ `IsSuspicious=1` |
| **建议补充** | 确认"异常查询"包含的完整状态码列表；`FQryStatus=2`（窜货）是否应归入异常查询 |

---

### Q-S05 · 当前处于冻结状态的防伪码

| 项目 | 内容 |
|------|------|
| **问题** | "当前冻结"是指所有历史冻结记录，还是最近一次查询状态为冻结的码？ |
| **可能误解** | 直接统计所有 `QueryStatus=3` 的记录，会把历史上曾被冻结但现已恢复的码也算入 |
| **建议补充** | 明确"当前"的时间窗口；是否需要取每个码的最近一条记录再判断状态 |

---

## 二、数据源选择歧义

---

### Q-W06/W09 · 经销商退货率 / 省份出库分布

| 项目 | 内容 |
|------|------|
| **可能误解** | 出库 = 仓库出库（`lgs_outstoredetails`） |
| **标准答案** | 出库 = 经销商出库（`lgs_clientoutstoreorderdetails`），退货 = `lgs_clientexitstoreorderdetails` |
| **建议补充** | "经销商出库"的精确定义——是从仓库发给经销商的出库（`lgs_outstoredetails`），还是经销商发给下级的出库（`lgs_clientoutstoreorderdetails`）？ |

---

### Q-W08 · 经销商本月库存净增量

| 项目 | 内容 |
|------|------|
| **可能误解公式** | `净增量 = MonthEndStock - StartStock` |
| **标准答案公式** | `净增量 = MonthInStoreNum - MonthOutStoreNum - MonthExitOutStoreNum` |
| **差异** | 可能误解公式基于期初期末差，标准答案基于流入流出明细 |
| **建议补充** | `lgs_clientstock` 各字段的计算口径说明；净增量是否需要包含调拨（`MonthAllocationInStoreNum - MonthAllocationOutStoreNum`）；两种公式在数据不一致时哪个为准 |

---

## 三、数据表/字段缺失

### 缺失表: `afe_activity_code_package` / `afe_code_package_detail`

| 项目 | 内容 |
|------|------|
| **涉及题目** | Q-056 |
| **实际状态** | `afe_activity_code_package` **存在于 ClickHouse**（字段：`ActivityId, CodePackageId, CreatedAt, CreatedBy, CustomerId`），但之前的 33 表文档未收录。标准答案中引用的 `afe_code_package` 和 `afe_code_package_detail` **在 ClickHouse 中不存在**，可能源自 MySQL 环境。 |
| **影响** | 所有涉及"活动出库数量"的查询需要确认 ClickHouse 中对应的正确表名和字段 |
| **建议补充** | ① ClickHouse 中与码包出库对应的准确表名和结构；② 是否有码包明细级别的出库记录表；③ 标准答案中的 `Status >= 2`（已出库）在 ClickHouse 中的对应字段 |

---

### 缺失表: `afe_award_detail`

| 项目 | 内容 |
|------|------|
| **涉及题目** | Q-062 |
| **实际状态** | **存在于 ClickHouse**，有完整字段（`DetailId, ActivityId, AwardId, PrizeName, PrizeType, PrizeSubType, Quantity, Amount` 等共 31 列），但之前因无注释被 33 表文档遗漏 |
| **影响** | 已确认表结构可用，后续可纳入检索 |
| **建议补充** | `Quantity`（计划派发量）vs 实际发放量（`afe_activity_award` 汇总）的区分规则 |

---

### 字段混淆: `PrizeType` vs `PrizeSubType`

| 项目 | 内容 |
|------|------|
| **涉及题目** | Q-057, Q-044 |
| **`PrizeType`**（`afe_activity_award`） | String 类型，schema 注释为 "奖项类别: Lottery=抽奖, Presents=送礼..."，但**实际数据值为 "Virtual"、"Material"、"ThirdPartyCoupon"** |
| **`PrizeSubType`** | Int8 类型，schema 注释完整：1=外购实物, 2=定额红包, 3=随机红包, 5=企业产品, 6=流量, 7=话费, 8=优惠券, 9=积分...（16个值） |
| **`PrizeType`**（`mka_prizes`） | Int32 类型，奖品分类（不同的表，不同含义） |
| **建议补充** | ① `afe_activity_award.PrizeType` 的实际枚举值完整列表及与 schema 注释不一致的原因（schema 注释可能过期）；② 红包/礼品的可靠分类方式 |

---

## 四、ClickHouse 语法/版本问题

### Q-050 · CASE WHEN 聚合 Bug（ClickHouse 25.3）

| 项目 | 内容 |
|------|------|
| **问题** | `COUNT(CASE WHEN ... THEN 1 END)` 在 ClickHouse 25.3 中会被优化器重写为 `countIf(CAST(1, 'Nullable(UInt8)'), ...)`，触发 `THERE_IS_NO_COLUMN` 错误 |
| **正确写法** | 必须使用 ClickHouse 原生条件聚合函数：`sumIf()`、`countIf()`、`uniqExactIf()` |
| **影响范围** | 所有使用 `CASE WHEN` 做条件聚合的 SQL |
| **建议补充** | 确认是否全局使用 `sumIf/countIf/uniqExactIf` 替代 CASE WHEN 聚合 |

---

### Q-073 · JSON 数组展开

| 项目 | 内容 |
|------|------|
| **问题** | `mka_member_ownership_record.Content` 存储 JSON 数组，需 CROSS JOIN 展开 |
| **可能误解** | 用 `simpleJSONExtractString(Content, 'NewStoreId')` 直接提取 |
| **标准答案** | 用 `JSONExtractString(Content, concat('Contents[', n.idx, '].NewChannelValueName'))` 配合 `CROSS JOIN (SELECT 0 AS idx UNION ALL SELECT 1 ...)` 展开数组 |
| **建议补充** | ① Content 的标准 JSON 结构文档；② `Contents[].ChannelValueType` 各值的含义（当前知道 `'3'` = 门店）；③字段名的大小写规范 |

---

## 五、业务逻辑细节

### Q-015 · 首购后二次购买的判断

| 项目 | 内容 |
|------|------|
| **问题** | "二次购买"是否需要时间顺序检查？ |
| **可能写法** | `EXISTS` 子查询 + `action_time > first_buy_time` 确保后续购买 |
| **标准答案** | `LEFT JOIN (SELECT DISTINCT UserId ...)` 简单判存在，不检查时序 |
| **建议补充** | 是否只需要判断"首购会员中哪些人有过任何购买行为"而非严格"首购之后才发生的购买" |

---

### Q-053 · 首购与积分对比的 JOIN 方向

| 项目 | 内容 |
|------|------|
| **问题** | 以积分表还是首购表为主表？ |
| **可能写法** | FULL OUTER JOIN |
| **标准答案** | 积分表 LEFT JOIN 首购表（`CodeStoreName = StoreName`） |
| **建议补充** | 如果存在有首购但无积分参与的门店是否也需要展示？FULL OUTER JOIN 是否有必要性 |

---

### Q-061 · 扫码频次分布的分组粒度

| 项目 | 内容 |
|------|------|
| **问题** | 频次分组的粒度如何定义？ |
| **可能写法** | 1次/2次/3次/4-5次/6-10次/10次以上 |
| **标准答案** | 1-5次逐次分开 + 6-100次每10次一档 + 100次以上，共18档 |
| **建议补充** | 确认业务方需要使用的标准分档规则 |

---

### Q-P04 · 安全库存预警线

| 项目 | 内容 |
|------|------|
| **问题** | 安全库存阈值从哪里取？ |
| **当前做法** | 用固定参数 `?` 传入 |
| **可能误解** | 不同产品可能有不同的安全库存阈值，而非统一值 |
| **建议补充** | ①是否存在产品主数据表含 `SafetyStock` 字段；②安全库存阈值的配置来源（统一值 or 产品级别 or 经销商级别） |

---

## 六、汇总：建议优先向业务方确认

| 优先级 | 问题 | 涉及题目 |
|--------|------|----------|
| **P0** | "出库动销"的统一定义和数据源 | Q-030, Q-034, Q-040 |
| **P0** | ClickHouse 中活动码包出库的正确表/字段（`afe_activity_code_package` ≠ 标准答案的 `afe_code_package`） | Q-056 |
| **P0** | `afe_activity_award.PrizeType` 实际值（"Virtual"/"Material"/"ThirdPartyCoupon"）与 schema 注释及标准答案均不一致 | Q-057, Q-044 |
| **P1** | `afe_award_detail` 的 `Quantity` 计划量 vs 实际发放量的口径 | Q-062 |
| **P1** | "经销商出库"的数据源——仓库出库（`lgs_outstoredetails`）vs 经销商出库（`lgs_clientoutstoreorderdetails`） | Q-W06, Q-W09 |
| **P1** | `mka_member_ownership_record.Content` 的 JSON 结构文档 | Q-073 |
| **P1** | `lgs_clientstock` 净增量公式（期初期末差 vs 流入-流出）及是否含调拨 | Q-W08 |
| **P2** | "动销行为"的四源完整定义（门店抽奖 + 门店售出 + 会员抽奖 + 会员积分） | Q-030b |
| **P2** | "异常查询"的标准判定条件（含 `FQryStatus=2` 窜货？） | Q-S04 |
| **P2** | 安全库存阈值的配置来源 | Q-P04 |
| **P2** | 红包面额是否始终通过活动名称区分 | Q-063 |
| **P3** | 扫码频次分布的标准分档 | Q-061 |
| **P3** | 首购后"二次购买"是否需要严格时序检查 | Q-015 |
| **P3** | 首购/积分对比时应以哪个表为主表 | Q-053 |
| **P3** | "当前冻结"是全部历史还是最近一条状态 | Q-S05 |

---

## 附：已确认非缺口（原误认为缺失，实际已在知识库中）

| 误认为缺失 | 实际情况 |
|------------|----------|
| "门店/经销商"统计基数 | `business_terms_knowledge` CSV 明确："不要看到门店就默认使用 `bis_store`"，应从 `mka_memberses` / `afe_scanqrcode_record` 取 |
| 导购拉新规则 | CSV 已说明：`PromoterUserId`=归属导购，`PullNewPromoterId`=拉新导购，`PullNewState`=拉新状态 |
| 物流出入库 `ClientCode` vs `ParentCode` | CSV 已说明：收货单位用 `ClientCode`，上级经销商用 `ParentCode` |
| `lgs_clientstock` 用途 | CSV 明确："`lgs_clientstock` 是经销商库存月度汇总表"，含出入库退调拨各字段 |
| `afe_award_detail` 表结构 | ClickHouse 中存在（31列），之前因无注释被遗漏，现已补充 |
