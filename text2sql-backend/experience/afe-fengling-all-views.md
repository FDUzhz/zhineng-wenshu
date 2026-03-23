# 蜂铃系统AI Agent视图文档

基于"一物一码营销系统AIAgent项目指标"创建的SQL视图完整文档。

---

## 一、会员分析 (行51-59)

### 1.1 会员基础分析视图 (v_aiagent_member_analysis)

**需求**: 历史累计的已注册会员数量

**维度**: 注册来源、渠道、所属经销商、分销商、门店、店员

```sql
SELECT * FROM v_aiagent_member_analysis;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| MemberId | int | 会员ID |
| CustomerId | int | 客户ID |
| Phone | varchar | 手机号(脱敏) |
| Name | varchar | 姓名(脱敏) |
| NickName | varchar | 昵称 |
| MemberStatic | int | 会员状态 |
| Sex | int | 性别 |
| BirthDate | datetime | 生日 |
| TotalPoints | int | 总积分 |
| UsePoints | int | 已用积分 |
| ClientCode | varchar | 渠道代码 |
| ClientId | int | 渠道ID |
| ClientName | varchar | 渠道名称 |
| StoreCode | varchar | 门店代码 |
| StoreId | int | 门店ID |
| StoreName | varchar | 门店名称 |
| PromoterUserId | int | 导购ID |
| PromoterName | varchar | 导购名称 |
| ProvinceCode | varchar | 省份代码 |
| PrivoinceName | varchar | 省份名称 |
| CityCode | varchar | 城市代码 |
| City | varchar | 城市名称 |
| SourceType | int | 注册来源类型 |
| ChannelSource | varchar | 渠道来源 |
| OpenId | varchar | 微信OpenId |
| CreatedTime | datetime | 注册时间 |

---

## 二、营销活动 (行60-73)

### 2.1 活动时间参与度分析 (v_aiagent_activity_participation)

**需求**: 针对单次或多次活动，从时间维度分析参与人次、参与人数、中奖人数、未中奖人数及由此转化的新注册会员数

**维度**: 时间、活动

```sql
SELECT * FROM v_aiagent_activity_participation;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| ActivityId | varchar | 活动ID |
| ActivityName | varchar | 活动名称 |
| CustomerId | int | 客户ID |
| BeginTime | datetime | 开始时间 |
| EndTime | datetime | 结束时间 |
| ActivityStatus | int | 活动状态 |
| TotalParticipateTimes | bigint | 参与人次 |
| TotalParticipatePersons | bigint | 参与人数 |
| TotalAwardTimes | bigint | 中奖人次 |
| AwardPersons | bigint | 中奖人数 |
| NoAwardPersons | bigint | 未中奖人数 |
| NewRegisterMembers | bigint | 转化新会员数 |

---

### 2.2 活动时段活跃度分析 (v_aiagent_activity_time_analysis)

**需求**: 不同时段的扫码频率

**维度**: 时间、活动

```sql
SELECT * FROM v_aiagent_activity_time_analysis;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| ActivityId | varchar | 活动ID |
| ActivityName | varchar | 活动名称 |
| CustomerId | int | 客户ID |
| ActivityDate | date | 活动日期 |
| ActivityHour | time | 活动小时 |
| HourOfDay | int | 小时(0-23) |
| ParticipateTimes | bigint | 参与人次 |
| ParticipatePersons | bigint | 参与人数 |
| AwardTimes | bigint | 中奖次数 |

---

### 2.3 活动地域分析 (v_aiagent_activity_region_analysis)

**需求**: 按地理维度（省、市、区）分析活动的参与人次、人数、中奖情况及新注册会员的分布

**维度**: 时间、活动、参与区域

```sql
SELECT * FROM v_aiagent_activity_region_analysis;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| ActivityId | varchar | 活动ID |
| ActivityName | varchar | 活动名称 |
| CustomerId | int | 客户ID |
| ProvinceName | varchar | 省份 |
| CityName | varchar | 城市 |
| DistrictName | varchar | 区县 |
| ParticipateTimes | bigint | 参与人次 |
| ParticipatePersons | bigint | 参与人数 |
| AwardTimes | bigint | 中奖次数 |
| NewRegisterMembers | bigint | 新会员数 |

---

### 2.4 活动产品分析 (v_aiagent_activity_product_analysis)

**需求**: 按产品维度分析活动的参与人次、人数、中奖情况及新注册会员的分布

**维度**: 时间、活动、产品

```sql
SELECT * FROM v_aiagent_activity_product_analysis;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| ActivityId | varchar | 活动ID |
| ActivityName | varchar | 活动名称 |
| CustomerId | int | 客户ID |
| GoodsId | int | 产品ID |
| GoodsName | varchar | 产品名称 |
| GoodsCode | varchar | 产品代码 |
| ParticipateTimes | bigint | 参与人次 |
| ParticipatePersons | bigint | 参与人数 |
| AwardTimes | bigint | 中奖次数 |
| NewRegisterMembers | bigint | 新会员数 |

---

### 2.5 活动礼品分析 (v_aiagent_activity_gift_analysis)

**需求**: 各类型礼品（积分、红包、实物、优惠券、第三方券码）的领取状态（未领/已领/已兑）、实际发放数量及发放金额

**维度**: 时间、活动、礼品

```sql
SELECT * FROM v_aiagent_activity_gift_analysis;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| ActivityId | varchar | 活动ID |
| ActivityName | varchar | 活动名称 |
| CustomerId | int | 客户ID |
| GiftId | varchar | 礼品ID |
| GiftName | varchar | 礼品名称 |
| GiftType | int | 礼品类型 |
| GiftTypeName | varchar | 礼品类型名称 |
| IsVirtual | int | 是否虚拟(1=是) |
| GiftDenomination | decimal | 礼品面值 |
| GiftPrice | decimal | 礼品价格 |
| TotalAwardCount | bigint | 发放总数 |
| TotalDenomination | decimal | 总价值 |
| PendingCount | bigint | 待领取数量 |
| ReceivedCount | bigint | 已领取数量 |
| RedeemedCount | bigint | 已核销数量 |

---

### 2.6 活动渠道商分析 (v_aiagent_activity_channel_analysis)

**需求**: 按渠道商维度（省份、具体经销商/分销商）分析其下属门店或区域的活动参与次数、人数

**维度**: 时间、活动、渠道商、渠道商省份

```sql
SELECT * FROM v_aiagent_activity_channel_analysis;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| ActivityId | varchar | 活动ID |
| ActivityName | varchar | 活动名称 |
| CustomerId | int | 客户ID |
| ChannelId | int | 渠道ID |
| ChannelName | varchar | 渠道名称 |
| ChannelProvince | varchar | 渠道省份 |
| ChannelCity | varchar | 渠道城市 |
| ParticipateTimes | bigint | 参与次数 |
| ParticipatePersons | bigint | 参与人数 |
| StoreCount | bigint | 门店数量 |
| AwardTimes | bigint | 中奖次数 |
| NewRegisterMembers | bigint | 新会员数 |

---

## 三、会员扫码积分 (行74-84)

### 3.1 会员积分地域分析 (v_afe_member_points_region)

**需求**: 会员积分记录中，按地理维度（省、市、区）分析积分次数及积分人数，积分来源为产品积分

**维度**: 地域、时间

```sql
SELECT * FROM v_afe_member_points_region;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| Province | varchar | 省份(渠道所属) |
| City | varchar | 城市(渠道所属) |
| PointsDate | date | 积分日期 |
| Year | year | 年份 |
| Month | month | 月份 |
| PointsCount | bigint | 积分次数 |
| MemberCount | bigint | 积分人数 |
| TotalPoints | bigint | 总积分值 |

---

### 3.2 会员积分产品分析 (v_afe_member_points_product)

**需求**: 会员积分记录中，按产品维度分析积分次数及积分人数，积分来源为产品积分

**维度**: 产品、时间

```sql
SELECT * FROM v_afe_member_points_product;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| GoodsId | int | 产品ID |
| GoodsCode | varchar | 产品代码 |
| GoodsName | varchar | 产品名称 |
| PointsDate | date | 积分日期 |
| PointsCount | bigint | 积分次数 |
| MemberCount | bigint | 积分人数 |
| TotalPoints | bigint | 总积分值 |

---

### 3.3 会员积分渠道商分析 (v_afe_member_points_channel)

**需求**: 会员积分记录中，按出库渠道商维度，分析其下属门店或区域的积分参与次数、人数、复购情况。积分来源为产品积分

**维度**: 产品、出库门店、出库经/分销商、时间

```sql
SELECT * FROM v_afe_member_points_channel;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| ClientId | int | 渠道ID |
| ClientCode | varchar | 渠道代码 |
| ClientName | varchar | 渠道名称 |
| Province | varchar | 省份 |
| City | varchar | 城市 |
| DistributorId | int | 分销商ID |
| DistributorCode | varchar | 分销商代码 |
| DistributorName | varchar | 分销商名称 |
| StoreId | int | 门店ID |
| StoreCode | varchar | 门店代码 |
| StoreName | varchar | 门店名称 |
| PointsDate | date | 积分日期 |
| PointsCount | bigint | 积分次数 |
| MemberCount | bigint | 积分人数 |
| TotalPoints | bigint | 总积分值 |

---

## 四、门店扫码积分 (行85-95)

### 4.1 门店积分地域分析 (v_afe_store_points_region)

**需求**: 渠道/店长/店员积分记录中，按地理维度分析积分次数及积分人数，积分来源为扫码积分

**维度**: 地域、时间

```sql
SELECT * FROM v_afe_store_points_region;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| Province | varchar | 省份 |
| City | varchar | 城市 |
| PointsDate | date | 积分日期 |
| PointsCount | bigint | 积分次数 |
| MemberCount | bigint | 积分人数 |
| StoreCount | bigint | 门店数 |
| TotalPoints | bigint | 总积分值 |

---

### 4.2 门店积分产品分析 (v_afe_store_points_product)

**需求**: 渠道/店长/店员积分记录中，按产品维度分析积分次数及积分人数

**维度**: 产品、时间

```sql
SELECT * FROM v_afe_store_points_product;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| GoodsId | int | 产品ID |
| GoodsCode | varchar | 产品代码 |
| GoodsName | varchar | 产品名称 |
| PointsDate | date | 积分日期 |
| PointsCount | bigint | 积分次数 |
| MemberCount | bigint | 积分人数 |
| StoreCount | bigint | 门店数 |
| TotalPoints | bigint | 总积分值 |

---

### 4.3 门店积分渠道商分析 (v_afe_store_points_channel)

**需求**: 渠道/店长/店员积分记录中，按扫码门店的上级渠道商维度，分析其下属门店或区域的积分参与次数、人数

**维度**: 产品、所属门店、所属经/分销商、时间

```sql
SELECT * FROM v_afe_store_points_channel;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| ClientId | int | 渠道ID |
| ClientCode | varchar | 渠道代码 |
| ClientName | varchar | 渠道名称 |
| Province | varchar | 省份 |
| City | varchar | 城市 |
| DistributorId | int | 分销商ID |
| DistributorCode | varchar | 分销商代码 |
| DistributorName | varchar | 分销商名称 |
| StoreId | int | 门店ID |
| StoreCode | varchar | 门店代码 |
| StoreName | varchar | 门店名称 |
| PointsDate | date | 积分日期 |
| PointsCount | bigint | 积分次数 |
| MemberCount | bigint | 积分人数 |
| TotalPoints | bigint | 总积分值 |

---

## 五、会员积分商城 (行96)

### 5.1 会员礼品兑换分析 (v_aiagent_member_mall)

**需求**: 会员礼品订单中，礼品兑换情况，按照礼品统计兑换数量、库存、消耗积分、金额

**维度**: 时间、礼品类型（实物/虚拟）、领取状态、兑换方式（邮寄/自提）

```sql
SELECT * FROM v_aiagent_member_mall;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| OrderId | int | 订单ID |
| CustomerId | int | 客户ID |
| OrderCode | varchar | 订单编号 |
| BuyerId | int | 买家ID |
| BuyerName | varchar | 买家姓名(脱敏) |
| BuyerCellPhone | varchar | 买家手机(脱敏) |
| OrderStatus | int | 订单状态 |
| OrderPoints | int | 消耗积分 |
| OrderAmount | decimal | 订单金额 |
| ExchangeId | int | 兑换ID |
| ExchangeCode | varchar | 兑换码 |
| ExchangeName | varchar | 兑换礼品名称 |
| StoreId | int | 门店ID |
| StoreCode | varchar | 门店代码 |
| StoreName | varchar | 门店名称 |
| DeliveryType | int | 配送方式 |
| CreatedTime | datetime | 下单时间 |

---

## 六、渠道积分商城 (行97)

### 6.1 渠道礼品兑换分析 (v_aiagent_channel_mall)

**需求**: 渠道礼品订单中，礼品兑换情况，按照礼品统计兑换数量、库存、消耗积分

**维度**: 时间、礼品类型（实物/虚拟）、领取状态、兑换方式（邮寄/自提）

```sql
SELECT * FROM v_aiagent_channel_mall;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| OrderId | int | 订单ID |
| CustomerId | int | 客户ID |
| OrderCode | varchar | 订单编号 |
| BuyerId | int | 买家ID |
| BuyerName | varchar | 买家姓名(脱敏) |
| BuyerCellPhone | varchar | 买家手机(脱敏) |
| OrderStatus | int | 订单状态 |
| OrderPoints | int | 消耗积分 |
| OrderAmount | decimal | 订单金额 |
| ExchangeId | int | 兑换ID |
| ExpressName | varchar | 快递名称 |
| ExpressNo | varchar | 快递单号 |
| ExpressTime | datetime | 发货时间 |
| DeliveryType | int | 配送方式 |
| CreatedTime | datetime | 下单时间 |
| ClientId | int | 渠道ID |

---

## 七、渠道数字化 (行98-113)

### 7.1 渠道密度指数 (v_afe_channel_density)

**需求**: 某区域内已开通渠道数量 / 该区域潜在市场容量（如人口、门店总数）

**维度**: 省、市、区、业务员、时间

```sql
SELECT * FROM v_afe_channel_density;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| Province | varchar | 省份 |
| City | varchar | 城市 |
| District | varchar | 区县 |
| ChannelCount | bigint | 渠道数量 |
| StoreCount | bigint | 门店数量 |
| ChannelDensityIndex | decimal | 渠道密度指数 |
| TotalCount | bigint | 总数量 |

---

### 7.2 渠道开通/关闭数 (v_afe_channel_open_close)

**需求**: 指定周期内，新增/关户开通的经销商/分销商数量

**维度**: 品牌、区域、业务员、时间

```sql
SELECT * FROM v_afe_channel_open_close;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| Province | varchar | 省份 |
| City | varchar | 城市 |
| ApplyDate | date | 申请日期 |
| Year | year | 年份 |
| Month | month | 月份 |
| PendingCount | bigint | 待审核数量 |
| ProcessingCount | bigint | 审核中数量 |
| ApprovedCount | bigint | 已通过数量 |
| NewChannelCount | bigint | 新增渠道数量 |
| RejectedCount | bigint | 拒绝数量 |
| TotalCount | bigint | 总数 |

---

### 7.3 门店售出分析 (v_afe_store_sales_analysis)

**需求**: 根据门店、店员维度分析扫码售出的有效数据

**维度**: 业务员、所属经/分销商、所属门店、时间

```sql
SELECT * FROM v_afe_store_sales_analysis;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| ClientId | int | 渠道ID |
| ClientName | varchar | 渠道名称 |
| DistributorId | int | 分销商ID |
| StoreId | int | 门店ID |
| StoreCode | varchar | 门店代码 |
| StoreName | varchar | 门店名称 |
| Province | varchar | 省份 |
| City | varchar | 城市 |
| SalesDate | date | 售出日期 |
| SalesCount | bigint | 售出次数 |
| MemberCount | bigint | 会员数 |
| UniqueMemberCount | bigint | 独立会员数 |
| ProductCount | bigint | 产品数 |

---

### 7.4 门店核销记录 (v_afe_store_verification)

**需求**: 门店核销记录中，根据门店进行统计实际核销的礼品数量及代垫积分

**维度**: 业务员、所属经/分销商、核销门店、时间

```sql
SELECT * FROM v_afe_store_verification;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| WriteoffId | varchar | 核销ID |
| ActivityId | varchar | 活动ID |
| AwardType | int | 奖项类型 |
| AwardName | varchar | 奖项名称 |
| CustomerId | int | 客户ID |
| MemberId | int | 会员ID |
| MemberName | varchar | 会员姓名 |
| MemberPhone | varchar | 会员手机 |
| StoreId | int | 门店ID |
| StoreCode | varchar | 门店代码 |
| StoreName | varchar | 门店名称 |
| DealerId | int | 经销商ID |
| DealerName | varchar | 经销商名称 |
| OperatorId | varchar | 操作员ID |
| OperatorName | varchar | 操作员姓名 |
| OperatorPhone | varchar | 操作员手机 |
| HandleStatus | int | 处理状态 |
| SourceDescription | varchar | 来源描述 |
| VerifyTime | datetime | 核销时间 |
| VerifyDate | date | 核销日期 |

---

### 7.5 异店记录 (v_afe_different_store_record)

**需求**: 会员在非归属门店扫码的记录（和会员开拓门店不一致）

**维度**: 时间、业务员、所属经/分销商

```sql
SELECT * FROM v_afe_different_store_record;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| RecordId | varchar | 记录ID |
| ActivityId | varchar | 活动ID |
| OpenId | varchar | 微信OpenId |
| UserId | int | 会员ID |
| NickName | varchar | 昵称 |
| Mobile | varchar | 手机号 |
| ScanStoreId | int | 扫码门店ID |
| ScanStoreCode | varchar | 扫码门店代码 |
| ScanStoreName | varchar | 扫码门店名称 |
| ScanClientId | int | 扫码渠道ID |
| ScanClientName | varchar | 扫码渠道名称 |
| HomeStoreId | int | 归属门店ID |
| HomeStoreCode | varchar | 归属门店代码 |
| HomeStoreName | varchar | 归属门店名称 |
| HomeClientId | int | 归属渠道ID |
| HomeClientName | varchar | 归属渠道名称 |
| IsDifferentStore | int | 是否异店(1=是) |
| ScanTime | datetime | 扫码时间 |
| ScanDate | date | 扫码日期 |

---

### 7.6 优质门店 (v_afe_excellent_store)

**需求**: 通过核销门店入库数据及售出、库存数据及会员开拓情况，定义优质门店

**维度**: 业务员、所属经/分销商、所属门店、时间

```sql
SELECT * FROM v_afe_excellent_store;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| StoreId | int | 门店ID |
| StoreCode | varchar | 门店代码 |
| StoreName | varchar | 门店名称 |
| ClientId | int | 渠道ID |
| ClientName | varchar | 渠道名称 |
| Province | varchar | 省份 |
| City | varchar | 城市 |
| WriteoffCount | bigint | 核销数量 |
| SalesCount | bigint | 售出数量 |
| StorePoints | int | 门店积分(库存) |
| MemberCount | bigint | 会员数量 |
| ExcellenceScore | decimal | 优质评分 |

---

### 7.7 异常门店 (v_afe_abnormal_store)

**需求**: 定义核心业务异常指标：
- 连续无动销时长：续N天（如90天）无任何入库、售出
- 库存零周转：特定周期内，库存量>0但出库量=0

**维度**: 业务员、所属经/分销商、所属门店

```sql
SELECT * FROM v_afe_abnormal_store;
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| StoreId | int | 门店ID |
| StoreCode | varchar | 门店代码 |
| StoreName | varchar | 门店名称 |
| ClientId | int | 渠道ID |
| ClientName | varchar | 渠道名称 |
| Province | varchar | 省份 |
| City | varchar | 城市 |
| StorePoints | int | 门店积分(库存) |
| UsedPoints | int | 已用积分 |
| LastSalesTime | datetime | 最后售出时间 |
| DaysWithoutSales | int | 无动销天数 |
| ZeroTurnover | int | 是否零周转(1=是) |
| AbnormalType | varchar | 异常类型 |

---

## 八、汇总视图

### 8.1 会员积分汇总 (v_afe_member_points_summary)

```sql
SELECT * FROM v_afe_member_points_summary;
```

### 8.2 门店积分汇总 (v_afe_store_points_summary)

```sql
SELECT * FROM v_afe_store_points_summary;
```

### 8.3 活动汇总 (v_aiagent_marketing_overview)

```sql
SELECT * FROM v_aiagent_marketing_overview;
```

---

## 附录: 数据权限说明

根据CSV中的权限定义，查询时需要根据用户角色过滤数据：

| 角色 | 数据范围 |
|------|----------|
| 品牌运营管理员 | 全公司数据 |
| 销售主管 | 所属部门负责区域的数据 |
| 业务员 | 负责经/分销商、门店的数据 |
| 经/分销商 | 负责门店的数据 |
| 店长 | 门店的数据 |
| 店员 | 自己的数据 |
