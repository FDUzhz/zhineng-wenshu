# veima_lgs 数据库 -- 视图数据字典

> **数据库**: veima_lgs  
> **服务器**: 60.204.136.45:3306  
> **视图总数**: 22  
> **生成日期**: 2026-03-06  
> **版本说明**: 所有视图已从 `xxx_view` 命名规范迁移至 `v_xxx` 命名规范，大多数视图新增了软删除过滤（`WHERE IsDeleted = 0`）

---

## 目录

| 序号 | 视图名称 | 业务模块 | 简要说明 |
|------|----------|----------|----------|
| 1 | [v_ast_instoreregister](#1-v_ast_instoreregister) | 标签管理 | 标签入库登记 |
| 2 | [v_ast_sendtagregister](#2-v_ast_sendtagregister) | 标签管理 | 发标登记 |
| 3 | [v_ast_sendtagstatistics](#3-v_ast_sendtagstatistics) | 标签管理 | 发标统计 |
| 4 | [v_ast_sendtagstock](#4-v_ast_sendtagstock) | 标签管理 | 发标库存月报 |
| 5 | [v_ast_tagapplyorderdetails](#5-v_ast_tagapplyorderdetails) | 标签管理 | 标签申请单明细 |
| 6 | [v_china_regions](#6-v_china_regions) | 基础数据 | 中国行政区划 |
| 7 | [v_client_allocationdetails](#7-v_client_allocationdetails) | 经销商管理 | 经销商调拨明细 |
| 8 | [v_client_exitstoredetails](#8-v_client_exitstoredetails) | 经销商管理 | 经销商退库明细 |
| 9 | [v_client_instoredetails](#9-v_client_instoredetails) | 经销商管理 | 经销商入库明细 |
| 10 | [v_client_outstoredetails](#10-v_client_outstoredetails) | 经销商管理 | 经销商出库明细 |
| 11 | [v_client_stock](#11-v_client_stock) | 经销商管理 | 经销商库存月报 |
| 12 | [v_depot_allocationdetails](#12-v_depot_allocationdetails) | 仓库管理 | 仓库调拨明细 |
| 13 | [v_depot_exitstoredetails](#13-v_depot_exitstoredetails) | 仓库管理 | 仓库退库明细 |
| 14 | [v_depot_instoredetails](#14-v_depot_instoredetails) | 仓库管理 | 仓库入库明细 |
| 15 | [v_depot_outstoredetails](#15-v_depot_outstoredetails) | 仓库管理 | 仓库出库明细 |
| 16 | [v_depot_stock](#16-v_depot_stock) | 仓库管理 | 仓库库存月报 |
| 17 | [v_exceptionqueryrecords](#17-v_exceptionqueryrecords) | 查询管理 | 异常查询记录 |
| 18 | [v_fakeqrecs](#18-v_fakeqrecs) | 防伪管理 | 防伪查询记录 |
| 19 | [v_fleeinggoodsrecords](#19-v_fleeinggoodsrecords) | 窜货管理 | 窜货记录 |
| 20 | [v_fleeinginoutrecords](#20-v_fleeinginoutrecords) | 窜货管理 | 窜货出入记录 |
| 21 | [v_store_instoredetails](#21-v_store_instoredetails) | 门店管理 | 门店入库明细 |
| 22 | [v_tracerecords](#22-v_tracerecords) | 溯源管理 | 溯源查询记录 |

---

## 一、标签管理模块

### 1. v_ast_instoreregister

- **中文名称**: 标签入库登记视图
- **业务说明**: 展示标签入库登记的基本信息，包括入库时间、标签信息、所属企业和一级码数量。过滤已删除记录。用于统计和查询标签入库情况。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `ast_instoreregister`
- **过滤条件**: `WHERE IsDeleted = 0`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | CreatedTime | datetime(6) | NO | - | 创建时间（入库时间） |
| 2 | tagCode | varchar(255) | YES | - | 标签编号 |
| 3 | tagName | varchar(255) | YES | - | 标签名称 |
| 4 | CustomerId | int(11) | NO | - | 企业ID（租户标识） |
| 5 | FirstLevelCodeNum | int(11) | YES | 0 | 一级码数量 |

**创建语句**:
```sql
CREATE VIEW `v_ast_instoreregister` AS
SELECT
    `ast_instoreregister`.`CreatedTime`        AS `CreatedTime`,
    `ast_instoreregister`.`TagCode`             AS `tagCode`,
    `ast_instoreregister`.`TagName`             AS `tagName`,
    `ast_instoreregister`.`CustomerId`          AS `CustomerId`,
    `ast_instoreregister`.`FirstLevelCodeNum`   AS `FirstLevelCodeNum`
FROM `ast_instoreregister`
WHERE `ast_instoreregister`.`IsDeleted` = 0;
```

---

### 2. v_ast_sendtagregister

- **中文名称**: 发标登记视图
- **业务说明**: 展示标签从企业发送到工厂的登记信息，包含工厂信息。过滤已删除记录。用于追踪标签的发送流向。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `ast_sendtagregister`
- **过滤条件**: `WHERE IsDeleted = 0`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | CreatedTime | datetime(6) | NO | - | 创建时间（发送时间） |
| 2 | TagCode | varchar(255) | YES | - | 标签编号 |
| 3 | TagName | varchar(255) | YES | - | 标签名称 |
| 4 | FactoryCode | varchar(255) | YES | - | 工厂编号 |
| 5 | FactoryName | varchar(255) | YES | - | 工厂名称 |
| 6 | CustomerId | int(11) | NO | - | 企业ID（租户标识） |
| 7 | FirstLevelCodeNum | int(11) | YES | 0 | 一级码数量 |

**创建语句**:
```sql
CREATE VIEW `v_ast_sendtagregister` AS
SELECT
    `ast_sendtagregister`.`CreatedTime`        AS `CreatedTime`,
    `ast_sendtagregister`.`TagCode`             AS `TagCode`,
    `ast_sendtagregister`.`TagName`             AS `TagName`,
    `ast_sendtagregister`.`FactoryCode`         AS `FactoryCode`,
    `ast_sendtagregister`.`FactoryName`         AS `FactoryName`,
    `ast_sendtagregister`.`CustomerId`          AS `CustomerId`,
    `ast_sendtagregister`.`FirstLevelCodeNum`   AS `FirstLevelCodeNum`
FROM `ast_sendtagregister`
WHERE `ast_sendtagregister`.`IsDeleted` = 0;
```

---

### 3. v_ast_sendtagstatistics

- **中文名称**: 发标统计视图 **[新增]**
- **业务说明**: 展示标签发送的统计汇总数据，包括入库数量、出库数量和剩余数量。关联标签信息表获取标签编号和名称。过滤已删除记录。用于标签发送量的统计分析。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `ast_sendtagstatistics` (a), `ast_tags` (c)
- **关联关系**: LEFT JOIN ast_tags c ON a.TagId = c.Id
- **过滤条件**: `WHERE a.IsDeleted = 0`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | CreatedTime | datetime | YES | - | 入库时间（账单日期） |
| 2 | TagCode | varchar(255) | YES | - | 标签编号 |
| 3 | TagName | varchar(255) | YES | - | 标签名称 |
| 4 | InStoreNumber | int(11) | YES | - | 入库数量 |
| 5 | OutStoreNumber | int(11) | YES | - | 出库数量 |
| 6 | RemainNumber | int(11) | YES | - | 剩余数量 |
| 7 | CustomerId | int(11) | NO | - | 企业ID（租户标识） |

**创建语句**:
```sql
CREATE VIEW `v_ast_sendtagstatistics` AS
SELECT
    a.`Billdate`        AS `CreatedTime`,
    c.`TagCode`         AS `TagCode`,
    c.`TagName`         AS `TagName`,
    a.`InStoreNumber`   AS `InStoreNumber`,
    a.`OutStoreNumber`  AS `OutStoreNumber`,
    a.`RemainNumber`    AS `RemainNumber`,
    a.`CustomerId`      AS `CustomerId`
FROM `ast_sendtagstatistics` a
    LEFT JOIN `ast_tags` c ON a.`TagId` = c.`Id`
WHERE a.`IsDeleted` = 0;
```

---

### 4. v_ast_sendtagstock

- **中文名称**: 发标库存月报视图 **[新增]**
- **业务说明**: 展示发标库存的月度报表，包含各工厂/标签的月初库存、发标登记数、使用数、报废数、期末库存和实际库存（手工调整后）。关联工厂和标签信息表。过滤已删除记录。用于月度标签库存盘点和统计分析。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `ast_sendtagstock` (a), `lgs_factorys` (b), `ast_tags` (c)
- **关联关系**:
  - LEFT JOIN lgs_factorys b ON a.FactoryId = b.Id
  - LEFT JOIN ast_tags c ON a.TagId = c.Id
- **过滤条件**: `WHERE a.IsDeleted = 0`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | YearMonth | varchar(50) | YES | - | 年月份 |
| 2 | FactoryCode | varchar(255) | YES | - | 工厂编号 |
| 3 | FactoryName | varchar(255) | YES | - | 工厂名称 |
| 4 | TagCode | varchar(255) | YES | - | 标签编号 |
| 5 | TagName | varchar(255) | YES | - | 标签名称 |
| 6 | MonthStartStock | int(11) | NO | 0 | 本月期初库存 |
| 7 | MonthSendTagRegisterNum | int(11) | NO | 0 | 发标登记数 |
| 8 | MonthUseNum | int(11) | NO | 0 | 本月使用数 |
| 9 | MonthScrapNum | int(11) | NO | 0 | 本月报废数 |
| 10 | MonthEndStock | int(11) | NO | 0 | 期末库存 |
| 11 | ChangedStock | int(11) | YES | 0 | 实际库存（手工调整） |
| 12 | CustomerId | int(11) | NO | - | 企业ID（租户标识） |

**创建语句**:
```sql
CREATE VIEW `v_ast_sendtagstock` AS
SELECT
    a.`YearMonth`              AS `YearMonth`,
    b.`FactoryCode`            AS `FactoryCode`,
    b.`FactoryName`            AS `FactoryName`,
    c.`TagCode`                AS `TagCode`,
    c.`TagName`                AS `TagName`,
    a.`MonthStartStock`        AS `MonthStartStock`,
    a.`MonthSendTagRegisterNum` AS `MonthSendTagRegisterNum`,
    a.`MonthUseNum`            AS `MonthUseNum`,
    a.`MonthScrapNum`          AS `MonthScrapNum`,
    a.`MonthEndStock`          AS `MonthEndStock`,
    a.`ChangedStock`           AS `ChangedStock`,
    a.`CustomerId`             AS `CustomerId`
FROM `ast_sendtagstock` a
    LEFT JOIN `lgs_factorys` b ON a.`FactoryId` = b.`Id`
    LEFT JOIN `ast_tags` c ON a.`TagId` = c.`Id`
WHERE a.`IsDeleted` = 0;
```

---

### 5. v_ast_tagapplyorderdetails

- **中文名称**: 标签申请单明细视图
- **业务说明**: 展示标签申请订单的详细信息，关联了申请单、标签、工厂和商品表。过滤申请明细和申请单的已删除记录。用于查看每笔标签申请的完整信息。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `ast_tagapplyorderdetails` (a), `ast_tagapplyorders` (b), `ast_tags` (c), `lgs_factorys` (d), `lgs_goods` (e)
- **关联关系**:
  - a INNER JOIN b ON a.ApplyOrderId = b.Id （申请明细关联申请单）
  - LEFT JOIN c ON a.TagId = c.Id （关联标签信息）
  - LEFT JOIN d ON b.FactoryId = d.Id （关联工厂信息）
  - LEFT JOIN e ON a.GoodsId = e.Id （关联商品信息）
- **过滤条件**: `WHERE a.IsDeleted = 0 AND b.IsDeleted = 0`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | CreatedTime | datetime(6) | NO | - | 创建时间（申请时间） |
| 2 | TagCode | varchar(255) | YES | - | 标签编号 |
| 3 | TagName | varchar(255) | YES | - | 标签名称 |
| 4 | FactoryCode | varchar(255) | YES | - | 工厂编号 |
| 5 | FactoryName | varchar(255) | YES | - | 工厂名称 |
| 6 | CustomerId | int(11) | NO | - | 企业ID（租户标识） |
| 7 | goodsCode | varchar(255) | YES | - | 商品编号 |
| 8 | GoodsName | varchar(300) | YES | - | 商品名称 |
| 9 | amount | int(15) | YES | - | 申请数量 |

**创建语句**:
```sql
CREATE VIEW `v_ast_tagapplyorderdetails` AS
SELECT
    a.`CreatedTime`    AS `CreatedTime`,
    c.`TagCode`        AS `TagCode`,
    c.`TagName`        AS `TagName`,
    d.`FactoryCode`    AS `FactoryCode`,
    d.`FactoryName`    AS `FactoryName`,
    a.`CustomerId`     AS `CustomerId`,
    e.`GoodsCode`      AS `goodsCode`,
    e.`GoodsName`      AS `GoodsName`,
    a.`Amount`         AS `amount`
FROM `ast_tagapplyorderdetails` a
    INNER JOIN `ast_tagapplyorders` b ON a.`ApplyOrderId` = b.`Id`
    LEFT JOIN `ast_tags` c ON a.`TagId` = c.`Id`
    LEFT JOIN `lgs_factorys` d ON b.`FactoryId` = d.`Id`
    LEFT JOIN `lgs_goods` e ON a.`GoodsId` = e.`Id`
WHERE a.`IsDeleted` = 0 AND b.`IsDeleted` = 0;
```

---

## 二、基础数据模块

### 6. v_china_regions

- **中文名称**: 中国行政区划视图 **[新增]**
- **业务说明**: 整合省、市、区三级行政区划数据，通过省份编号和城市编号逐级关联，形成完整的省-市-区三级联动数据。用于地址选择、区域分析等基础数据支撑。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `lgs_provinces` (a), `lgs_citys` (b), `lgs_areas` (c)
- **关联关系**:
  - LEFT JOIN lgs_citys b ON a.Code = LEFT(b.ProvinceCode, 2) （省份关联城市）
  - LEFT JOIN lgs_areas c ON b.Code = c.CityCode （城市关联区县）

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | ProvinceCode | varchar(255) | YES | - | 省份编号 |
| 2 | ProvinceName | varchar(255) | YES | - | 省份名称 |
| 3 | CityCode | varchar(255) | YES | - | 城市编号 |
| 4 | CityName | varchar(255) | YES | - | 城市名称 |
| 5 | DistrictCode | varchar(255) | YES | - | 区县编号 |
| 6 | DistrictName | varchar(255) | YES | - | 区县名称 |

**创建语句**:
```sql
CREATE VIEW `v_china_regions` AS
SELECT
    a.`Code` AS `ProvinceCode`,
    a.`Name` AS `ProvinceName`,
    b.`Code` AS `CityCode`,
    b.`Name` AS `CityName`,
    c.`Code` AS `DistrictCode`,
    c.`Name` AS `DistrictName`
FROM `lgs_provinces` a
    LEFT JOIN `lgs_citys` b ON a.`Code` = LEFT(b.`ProvinceCode`, 2)
    LEFT JOIN `lgs_areas` c ON b.`Code` = c.`CityCode`;
```

---

## 三、经销商管理模块

### 7. v_client_allocationdetails

- **中文名称**: 经销商调拨明细视图
- **业务说明**: 展示经销商之间的货物调拨明细，包含发货方和收货方经销商信息及其所在省份。过滤已删除记录。用于追踪经销商间的货物调配流向。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `lgs_clientallocationdetails` (a), `lgs_clients` (c/d)
- **关联关系**:
  - LEFT JOIN lgs_clients c ON (CustomerId, ClientCode) （关联收货经销商）
  - LEFT JOIN lgs_clients d ON (CustomerId, OutClientCode) （关联发货经销商）
- **过滤条件**: `WHERE a.IsDeleted = 0`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | GoodsCode | varchar(255) | YES | - | 商品编号 |
| 2 | GoodsName | varchar(300) | YES | - | 商品名称 |
| 3 | BatchCode | varchar(255) | YES | - | 批次号 |
| 4 | OutClientCode | varchar(255) | YES | - | 发货经销商编号 |
| 5 | OutClientName | varchar(255) | YES | - | 发货经销商名称 |
| 6 | ClientCode | varchar(255) | YES | - | 收货经销商编号 |
| 7 | ClientName | varchar(255) | YES | - | 收货经销商名称 |
| 8 | ClientProvinceName | longtext | YES | - | 收货经销商所在省份名称 |
| 9 | ClientProvinceCode | longtext | YES | - | 收货经销商所在省份编号 |
| 10 | OutClientProvinceName | longtext | YES | - | 发货经销商所在省份名称 |
| 11 | OutClientProvinceCode | longtext | YES | - | 发货经销商所在省份编号 |
| 12 | CreatedTime | datetime(6) | NO | - | 创建时间（调拨时间） |
| 13 | CustomerId | int(11) | NO | - | 企业ID（租户标识） |
| 14 | firstLevelCodeNum | int(11) | NO | - | 一级码数量（调拨数量） |

---

### 8. v_client_exitstoredetails

- **中文名称**: 经销商退库明细视图
- **业务说明**: 展示经销商退库操作的明细信息，关联退库订单主表和明细表，补充经销商和分销商的省份信息。过滤主表和明细表的已删除记录。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `lgs_clientexitstoreorders` (a), `lgs_clientexitstoreorderdetails` (b), `lgs_clients` (c/d)
- **关联关系**:
  - a INNER JOIN b ON a.Id = b.ClientExitStoreOrderId
  - LEFT JOIN lgs_clients c ON (CustomerId, ParentCode)
  - LEFT JOIN lgs_clients d ON (CustomerId, ClientCode)
- **过滤条件**: `WHERE a.IsDeleted = 0 AND b.IsDeleted = 0`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | GoodsCode | varchar(255) | YES | - | 商品编号 |
| 2 | GoodsName | varchar(300) | YES | - | 商品名称 |
| 3 | BatchCode | varchar(255) | YES | - | 批次号 |
| 4 | ClientCode | varchar(255) | YES | - | 经销商编号（上级） |
| 5 | ClientName | varchar(255) | YES | - | 经销商名称（上级） |
| 6 | DistributorCode | varchar(255) | YES | - | 分销商编号 |
| 7 | DistributorName | varchar(255) | YES | - | 分销商名称 |
| 8 | ClientProvinceName | longtext | YES | - | 经销商所在省份名称 |
| 9 | ClientProvinceCode | longtext | YES | - | 经销商所在省份编号 |
| 10 | DistributorProvinceName | longtext | YES | - | 分销商所在省份名称 |
| 11 | DistributorProvinceCode | longtext | YES | - | 分销商所在省份编号 |
| 12 | CreatedTime | datetime(6) | NO | - | 创建时间（退库时间） |
| 13 | CustomerId | int(11) | NO | - | 企业ID（租户标识） |
| 14 | firstLevelCodeNum | int(11) | NO | - | 一级码数量（退库数量） |

---

### 9. v_client_instoredetails

- **中文名称**: 经销商入库明细视图
- **业务说明**: 展示经销商入库操作的明细信息。包含 CASE WHEN 逻辑，当经销商有上级（ParentId > 0）时取上级经销商信息，否则取自身信息。过滤主表和明细表的已删除记录。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `lgs_client_instoreorders` (a), `lgs_client_instoreorderdetails` (b), `lgs_clients` (c/d)
- **关联关系**:
  - a INNER JOIN b ON a.Id = b.ClientInStoreOrderId
  - LEFT JOIN lgs_clients c ON (CustomerId, ClientCode) （关联当前经销商）
  - LEFT JOIN lgs_clients d ON (CustomerId, c.ParentId = d.Id) （关联上级经销商）
- **特殊逻辑**: CASE WHEN c.ParentId > 0 THEN 取上级(d)信息 ELSE 取自身(c)信息
- **过滤条件**: `WHERE a.IsDeleted = 0 AND b.IsDeleted = 0`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | GoodsCode | varchar(255) | YES | - | 商品编号 |
| 2 | GoodsName | varchar(300) | YES | - | 商品名称 |
| 3 | BatchCode | varchar(255) | YES | - | 批次号 |
| 4 | ClientCode | varchar(200) | YES | - | 经销商编号（有上级时取上级编号） |
| 5 | ClientName | varchar(200) | YES | - | 经销商名称（有上级时取上级名称） |
| 6 | DistributorCode | varchar(200) | YES | - | 分销商编号 |
| 7 | DistributorName | varchar(200) | YES | - | 分销商名称 |
| 8 | ClientProvince | longtext | YES | - | 经销商省份名称 |
| 9 | ClientProvinceCode | longtext | YES | - | 经销商省份编号 |
| 10 | DistributorProvinceCode | longtext | YES | - | 分销商省份编号 |
| 11 | DistributorProvinceName | longtext | YES | - | 分销商省份名称 |
| 12 | CreatedTime | datetime(6) | NO | - | 创建时间（入库时间） |
| 13 | CustomerId | int(11) | NO | - | 企业ID（租户标识） |
| 14 | firstLevelCodeNum | int(11) | NO | - | 一级码数量（入库数量） |

> **注意**: 字段 DistributorProvinceCode（序号10）实际映射的是 `c.Province`（省份名称），DistributorProvinceName（序号11）实际映射的是 `c.ProvinceCode`（省份编号），源视图定义中字段名与实际含义存在交叉。

---

### 10. v_client_outstoredetails

- **中文名称**: 经销商出库明细视图
- **业务说明**: 展示经销商出库操作的明细信息，关联出库订单主表和明细表，补充经销商和分销商的省份信息。过滤主表和明细表的已删除记录。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `lgs_clientoutstoreorders` (a), `lgs_clientoutstoreorderdetails` (b), `lgs_clients` (c/d)
- **关联关系**:
  - a INNER JOIN b ON a.Id = b.ClientOutStoreOrderId
  - LEFT JOIN lgs_clients c ON (CustomerId, ParentCode)
  - LEFT JOIN lgs_clients d ON (CustomerId, ClientCode)
- **过滤条件**: `WHERE a.IsDeleted = 0 AND b.IsDeleted = 0`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | GoodsCode | varchar(255) | YES | - | 商品编号 |
| 2 | GoodsName | varchar(300) | YES | - | 商品名称 |
| 3 | BatchCode | varchar(255) | YES | - | 批次号 |
| 4 | ClientCode | varchar(255) | YES | - | 经销商编号（上级） |
| 5 | ClientName | varchar(255) | YES | - | 经销商名称（上级） |
| 6 | DistributorCode | varchar(255) | YES | - | 分销商编号 |
| 7 | DistributorName | varchar(255) | YES | - | 分销商名称 |
| 8 | ClientProvinceName | longtext | YES | - | 经销商所在省份名称 |
| 9 | ClientProvinceCode | longtext | YES | - | 经销商所在省份编号 |
| 10 | DistributorProvinceName | longtext | YES | - | 分销商所在省份名称 |
| 11 | DistributorProvinceCode | longtext | YES | - | 分销商所在省份编号 |
| 12 | CreatedTime | datetime(6) | NO | - | 创建时间（出库时间） |
| 13 | CustomerId | int(11) | NO | - | 企业ID（租户标识） |
| 14 | firstLevelCodeNum | int(11) | NO | - | 一级码数量（出库数量） |

---

### 11. v_client_stock

- **中文名称**: 经销商库存月报视图 **[新增]**
- **业务说明**: 展示经销商的月度库存报表，包含期初库存、当月入库/出库/退库/调拨数量、期末库存和实际库存（手工调整后），以及商品分类信息和经销商层级标识。用于经销商库存盘点和月度统计分析。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `lgs_clientstock` (a), `lgs_clients` (b)
- **关联关系**: LEFT JOIN lgs_clients b ON (ClientCode, CustomerId)
- **过滤条件**: `WHERE a.IsDeleted = 0`
- **特殊逻辑**: `IsClient` 字段通过 `ISNULL(b.ParentId) OR b.ParentId = 0` 判断是否为一级经销商

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | yearMonth | longtext | YES | - | 年月份 |
| 2 | ClientCode | varchar(200) | YES | - | 经销商编号 |
| 3 | ClientName | varchar(200) | YES | - | 经销商名称 |
| 4 | GoodsCode | varchar(255) | YES | - | 商品编号 |
| 5 | GoodsName | varchar(300) | YES | - | 商品名称 |
| 6 | StartStock | int(11) | NO | - | 期初库存 |
| 7 | MonthInStoreNum | int(11) | NO | - | 当月入库数量 |
| 8 | monthOutStoreNum | int(11) | NO | - | 当月出库数量 |
| 9 | MonthExitStoreNum | int(11) | NO | - | 当月退库数量 |
| 10 | MonthallocationStoreNum | int(11) | NO | - | 当月调拨数量 |
| 11 | MonthEndStock | int(11) | NO | - | 期末库存 |
| 12 | ChangedStock | longtext | YES | - | 实际库存（手工调整） |
| 13 | GoodsClassCode | longtext | YES | - | 商品分类编号 |
| 14 | GoodsClassName | longtext | YES | - | 商品分类名称 |
| 15 | MonthExitInStoreNum | int(11) | YES | - | 经销商退入库存 |
| 16 | MonthExitOutStoreNum | int(11) | YES | - | 经销商退出库存 |
| 17 | MonthAllocationInStoreNum | int(11) | YES | - | 经销商调入库存 |
| 18 | MonthAllocationOutStoreNum | int(11) | YES | - | 经销商调出库存 |
| 19 | CustomerId | int(11) | NO | - | 企业ID（租户标识） |
| 20 | IsClient | int(1) | YES | - | 是否为一级经销商（1=是，0=分销商） |

**创建语句**:
```sql
CREATE VIEW `v_client_stock` AS
SELECT
    a.`YeahMonth`                  AS `yearMonth`,
    b.`ClientCode`                 AS `ClientCode`,
    b.`ClientName`                 AS `ClientName`,
    a.`GoodsCode`                  AS `GoodsCode`,
    a.`GoodsName`                  AS `GoodsName`,
    a.`StartStock`                 AS `StartStock`,
    a.`MonthInStoreNum`            AS `MonthInStoreNum`,
    a.`MonthOutStoreNum`           AS `monthOutStoreNum`,
    a.`MonthExitStoreNum`          AS `MonthExitStoreNum`,
    a.`MonthAllocationStoreNum`    AS `MonthallocationStoreNum`,
    a.`MonthEndStock`              AS `MonthEndStock`,
    a.`ChangedStock`               AS `ChangedStock`,
    a.`GoodsClassCode`             AS `GoodsClassCode`,
    a.`GoodsClassName`             AS `GoodsClassName`,
    a.`MonthExitInStoreNum`        AS `MonthExitInStoreNum`,
    a.`MonthExitOutStoreNum`       AS `MonthExitOutStoreNum`,
    a.`MonthAllocationInStoreNum`  AS `MonthAllocationInStoreNum`,
    a.`MonthAllocationOutStoreNum` AS `MonthAllocationOutStoreNum`,
    a.`CustomerId`                 AS `CustomerId`,
    (ISNULL(b.`ParentId`) OR b.`ParentId` = 0) AS `IsClient`
FROM `lgs_clientstock` a
    LEFT JOIN `lgs_clients` b ON a.`ClientCode` = b.`ClientCode` AND a.`CustomerId` = b.`CustomerId`
WHERE a.`IsDeleted` = 0;
```

---

## 四、仓库管理模块

### 12. v_depot_allocationdetails

- **中文名称**: 仓库调拨明细视图
- **业务说明**: 展示仓库之间的货物调拨明细，包含发出仓和接收仓信息。过滤已删除记录。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `lgs_allocationdetails`
- **过滤条件**: `WHERE IsDeleted = 0`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | GoodsCode | varchar(255) | YES | - | 商品编号 |
| 2 | GoodsName | varchar(300) | YES | - | 商品名称 |
| 3 | BatchCode | varchar(255) | YES | - | 批次号 |
| 4 | DepotCode | varchar(255) | YES | - | 接收仓库编号 |
| 5 | DepotName | varchar(255) | YES | - | 接收仓库名称 |
| 6 | OutDepotCode | varchar(255) | YES | - | 发出仓库编号 |
| 7 | OutDepotName | varchar(255) | YES | - | 发出仓库名称 |
| 8 | CreatedTime | datetime(6) | NO | - | 创建时间（调拨时间） |
| 9 | CustomerId | int(11) | NO | - | 企业ID（租户标识） |
| 10 | firstLevelCodeNum | int(11) | YES | - | 一级码数量 |
| 11 | SecondLevelCodeNum | int(11) | YES | - | 二级码数量 |

---

### 13. v_depot_exitstoredetails

- **中文名称**: 仓库退库明细视图
- **业务说明**: 展示仓库退库的明细信息。过滤已删除记录。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `lgs_exitstoredetails`
- **过滤条件**: `WHERE IsDeleted = 0`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | GoodsCode | varchar(255) | YES | - | 商品编号 |
| 2 | GoodsName | varchar(300) | YES | - | 商品名称 |
| 3 | BatchCode | varchar(255) | YES | - | 批次号 |
| 4 | DepotCode | varchar(255) | YES | - | 仓库编号 |
| 5 | DepotName | varchar(255) | YES | - | 仓库名称 |
| 6 | CreatedTime | datetime(6) | NO | - | 创建时间（退库时间） |
| 7 | CustomerId | int(11) | NO | - | 客户ID（租户标识） |
| 8 | firstLevelCodeNum | int(11) | YES | - | 一级码数量 |
| 9 | SecondLevelCodeNum | int(11) | YES | - | 二级码数量 |

---

### 14. v_depot_instoredetails

- **中文名称**: 仓库入库明细视图
- **业务说明**: 展示仓库入库的明细信息。过滤已删除记录。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `lgs_instoredetails`
- **过滤条件**: `WHERE IsDeleted = 0`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | GoodsCode | varchar(255) | YES | - | 商品编号 |
| 2 | GoodsName | varchar(300) | YES | - | 商品名称 |
| 3 | BatchCode | varchar(255) | YES | - | 批次号 |
| 4 | DepotCode | varchar(255) | YES | - | 仓库编号 |
| 5 | DepotName | varchar(255) | YES | - | 仓库名称 |
| 6 | CreatedTime | datetime | NO | 0000-00-00 00:00:00 | 创建时间（入库时间） |
| 7 | CustomerId | int(11) | NO | 0 | 企业ID（租户标识） |
| 8 | firstLevelCodeNum | int(11) | YES | - | 一级码数量 |
| 9 | SecondLevelCodeNum | int(11) | YES | - | 二级码数量 |

---

### 15. v_depot_outstoredetails

- **中文名称**: 仓库出库明细视图
- **业务说明**: 展示仓库出库的明细信息。过滤已删除记录。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `lgs_outstoredetails`
- **过滤条件**: `WHERE IsDeleted = 0`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | GoodsCode | varchar(255) | YES | - | 商品编号 |
| 2 | GoodsName | varchar(300) | YES | - | 商品名称 |
| 3 | BatchCode | varchar(255) | YES | - | 批次号 |
| 4 | DepotCode | varchar(255) | YES | - | 仓库编号 |
| 5 | DepotName | varchar(255) | YES | - | 仓库名称 |
| 6 | CreatedTime | datetime(6) | NO | - | 创建时间（出库时间） |
| 7 | CustomerId | int(11) | NO | - | 客户ID（租户标识） |
| 8 | firstLevelCodeNum | int(11) | YES | - | 一级码数量 |
| 9 | SecondLevelCodeNum | int(11) | YES | - | 二级码数量 |

---

### 16. v_depot_stock

- **中文名称**: 仓库库存月报视图 **[新增]**
- **业务说明**: 展示仓库的月度库存报表，包含期初库存、当月入库/出库/退库/调拨数量、期末库存和实际库存。过滤已删除记录。用于仓库月度库存盘点。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `lgs_depotstock`
- **过滤条件**: `WHERE IsDeleted = 0`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | YearMonth | longtext | YES | - | 年月份 |
| 2 | DepotCode | longtext | YES | - | 仓库编号 |
| 3 | DepotName | longtext | YES | - | 仓库名称 |
| 4 | GoodsCode | varchar(255) | YES | - | 商品编号 |
| 5 | GoodsName | varchar(300) | YES | - | 商品名称 |
| 6 | StartStock | int(11) | NO | - | 期初库存 |
| 7 | MonthInStoreNum | int(11) | NO | - | 当月入库数量 |
| 8 | monthOutStoreNum | int(11) | NO | - | 当月出库数量 |
| 9 | MonthExitStoreNum | int(11) | NO | - | 当月退库数量 |
| 10 | MonthallocationStoreNum | int(11) | NO | - | 当月调拨数量 |
| 11 | MonthEndStock | int(11) | NO | - | 期末库存 |
| 12 | ChangedStock | longtext | YES | - | 实际库存（手工调整） |
| 13 | CustomerId | int(11) | NO | - | 企业ID（租户标识） |

**创建语句**:
```sql
CREATE VIEW `v_depot_stock` AS
SELECT
    `lgs_depotstock`.`YeahMonth`              AS `YearMonth`,
    `lgs_depotstock`.`DepotCode`              AS `DepotCode`,
    `lgs_depotstock`.`DepotName`              AS `DepotName`,
    `lgs_depotstock`.`GoodsCode`              AS `GoodsCode`,
    `lgs_depotstock`.`GoodsName`              AS `GoodsName`,
    `lgs_depotstock`.`StartStock`             AS `StartStock`,
    `lgs_depotstock`.`MonthInStoreNum`        AS `MonthInStoreNum`,
    `lgs_depotstock`.`MonthOutStoreNum`       AS `monthOutStoreNum`,
    `lgs_depotstock`.`MonthExitStoreNum`      AS `MonthExitStoreNum`,
    `lgs_depotstock`.`MonthAllocationStoreNum` AS `MonthallocationStoreNum`,
    `lgs_depotstock`.`MonthEndStock`          AS `MonthEndStock`,
    `lgs_depotstock`.`ChangedStock`           AS `ChangedStock`,
    `lgs_depotstock`.`CustomerId`             AS `CustomerId`
FROM `lgs_depotstock`
WHERE `lgs_depotstock`.`IsDeleted` = 0;
```

---

## 五、查询与防伪管理模块

### 17. v_exceptionqueryrecords

- **中文名称**: 异常查询记录视图
- **业务说明**: 展示异常扫码查询的记录信息，包含查询的码值、对应商品和异常类型。用于监控和分析异常扫码行为。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `lgs_exceptionqueryrecords`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | Code | varchar(255) | YES | - | 当前查询码 |
| 2 | GoodsCode | varchar(255) | YES | - | 产品编号 |
| 3 | GoodsName | varchar(300) | YES | - | 产品名称 |
| 4 | CreatedTime | datetime | YES | - | 扫码时间 |
| 5 | ExceptionQueryReasonType | int(11) | YES | - | 异常类型（枚举值） |

**创建语句**:
```sql
CREATE VIEW `v_exceptionqueryrecords` AS
SELECT
    `lgs_exceptionqueryrecords`.`CurrentCode`               AS `Code`,
    `lgs_exceptionqueryrecords`.`GoodsCode`                 AS `GoodsCode`,
    `lgs_exceptionqueryrecords`.`GoodsName`                 AS `GoodsName`,
    `lgs_exceptionqueryrecords`.`ScanCodeTime`              AS `CreatedTime`,
    `lgs_exceptionqueryrecords`.`ExcetpionQueryReasonType`  AS `ExceptionQueryReasonType`
FROM `lgs_exceptionqueryrecords`;
```

---

### 18. v_fakeqrecs

- **中文名称**: 防伪查询记录视图
- **业务说明**: 展示防伪查询（验真）的记录信息，包含防伪码、查询地址、查询状态和关联的经销商及商品。用于统计分析防伪查询数据。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `lgs_fakeqrecs`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | fantifakebar | varchar(50) | YES | - | 防伪码 |
| 2 | fqryAddress | varchar(200) | YES | - | 查询地址 |
| 3 | FqryAreaCode | varchar(20) | YES | - | 查询区域编号 |
| 4 | QueryStatus | int(11) | NO | 0 | 查询状态（0=默认） |
| 5 | ClientCode | varchar(200) | YES | - | 经销商编号 |
| 6 | ClientName | varchar(100) | YES | - | 经销商名称 |
| 7 | GoodsCode | varchar(255) | YES | - | 商品编号 |
| 8 | GoodsName | varchar(300) | YES | - | 商品名称 |
| 9 | CreatedTime | datetime(6) | NO | - | 查询时间 |
| 10 | CustomerId | int(11) | NO | 0 | 企业ID（租户标识） |

---

## 六、窜货管理模块

### 19. v_fleeinggoodsrecords

- **中文名称**: 窜货记录视图
- **业务说明**: 展示窜货检测记录，包含扫码的地理位置（省/市/区）、扫码来源类型、商品信息和出库经销商信息。通过关联 lgs_clients 补充经销商注册地信息，用于对比扫码地与经销商归属地以判断窜货行为。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `lgs_fleeinggoodsrecords` (a), `lgs_clients` (b)
- **关联关系**: LEFT JOIN lgs_clients b ON CONVERT(a.ClientCode USING utf8mb4) = CONVERT(b.ClientCode USING utf8mb4) AND a.CustomerId = b.CustomerId
- **特殊逻辑**: 使用 `CONVERT ... USING utf8mb4` 进行字符集兼容匹配

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | CreatedTime | datetime | YES | - | 扫码时间 |
| 2 | ProvinceName | varchar(255) | YES | - | 扫码地省份名称 |
| 3 | ProvinceCode | varchar(255) | YES | - | 扫码地省份编号 |
| 4 | CityName | varchar(255) | YES | - | 扫码地城市名称 |
| 5 | CityCode | varchar(255) | YES | - | 扫码地城市编号 |
| 6 | DistrictCode | varchar(255) | YES | - | 扫码地区县编号 |
| 7 | DistrictName | varchar(255) | YES | - | 扫码地区县名称 |
| 8 | ClientCode | varchar(255) | YES | - | 出库经销商编号 |
| 9 | ClientName | varchar(255) | YES | - | 出库经销商名称 |
| 10 | GoodsCode | varchar(255) | YES | - | 产品编号 |
| 11 | GoodsName | varchar(300) | YES | - | 产品名称 |
| 12 | ScanCodeSourceTypes | varchar(11) | YES | - | 扫码来源类型（枚举，逗号分隔：防伪查询/溯源查询/会员产品积分/会员扫码抽奖/店员协助积分/店员扫码售出/渠道扫码积分） |
| 13 | CustomerId | int(11) | NO | - | 企业ID（租户标识） |
| 14 | ClientProvinceName | longtext | YES | - | 经销商注册省份名称 |
| 15 | ClientProvinceCode | longtext | YES | - | 经销商注册省份编号 |
| 16 | ClientCityName | longtext | YES | - | 经销商注册城市名称 |
| 17 | ClientCityCode | longtext | YES | - | 经销商注册城市编号 |
| 18 | ClientDistrictName | longtext | YES | - | 经销商注册区县名称 |
| 19 | ClientDistrictCode | longtext | YES | - | 经销商注册区县编号 |

---

### 20. v_fleeinginoutrecords

- **中文名称**: 窜货出入记录视图 **[新增]**
- **业务说明**: 展示窜货出入库记录信息，包含经销商信息、窜货类型和经销商代理区域。关联 lgs_clients 获取经销商编号和名称。用于分析窜货涉及的经销商及其代理区域范围。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `lgs_fleeinginoutrecords` (a), `lgs_clients` (b)
- **关联关系**: LEFT JOIN lgs_clients b ON a.ClientId = b.Id

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | ClientCode | varchar(200) | YES | - | 经销商编号 |
| 2 | ClientName | varchar(200) | YES | - | 经销商名称 |
| 3 | fleeingGoodsType | int(11) | YES | - | 窜货类型 |
| 4 | ClientAgentAreaCodes | varchar(4000) | YES | - | 经销商代理区域编号 |
| 5 | ClientAgentAreaNames | varchar(4000) | YES | - | 经销商代理区域名称 |

**创建语句**:
```sql
CREATE VIEW `v_fleeinginoutrecords` AS
SELECT
    b.`ClientCode`            AS `ClientCode`,
    b.`ClientName`            AS `ClientName`,
    a.`FleeingGoodsType`      AS `fleeingGoodsType`,
    a.`ClientAgentAreaCodes`  AS `ClientAgentAreaCodes`,
    a.`ClientAgentAreaNames`  AS `ClientAgentAreaNames`
FROM `lgs_fleeinginoutrecords` a
    LEFT JOIN `lgs_clients` b ON a.`ClientId` = b.`Id`;
```

---

## 七、门店管理模块

### 21. v_store_instoredetails

- **中文名称**: 门店入库明细视图
- **业务说明**: 展示门店入库的明细信息，包含商品信息、经销商/分销商/门店的层级关系及省份信息。过滤已删除记录。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `lgs_storeinstoredetails` (a), `lgs_clients` (c/d)
- **关联关系**:
  - LEFT JOIN lgs_clients c ON (CustomerId, ClientCode) （关联经销商）
  - LEFT JOIN lgs_clients d ON (CustomerId, DistributorCode) （关联分销商）
- **过滤条件**: `WHERE a.IsDeleted = 0`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | GoodsCode | varchar(255) | YES | - | 商品编号 |
| 2 | GoodsName | varchar(300) | YES | - | 商品名称 |
| 3 | BatchCode | varchar(255) | YES | - | 批次号 |
| 4 | ClientCode | varchar(255) | YES | - | 经销商编号 |
| 5 | ClientName | varchar(255) | YES | - | 经销商名称 |
| 6 | DistributorCode | varchar(255) | YES | - | 分销商编号 |
| 7 | DistributorName | varchar(255) | YES | - | 分销商名称 |
| 8 | StoreCode | varchar(255) | YES | - | 门店编号 |
| 9 | StoreName | varchar(255) | YES | - | 门店名称 |
| 10 | CreatedTime | datetime(6) | NO | - | 创建时间（入库时间） |
| 11 | CustomerId | int(11) | NO | - | 客户ID（租户标识） |
| 12 | ClientProvinceName | longtext | YES | - | 经销商所在省份名称 |
| 13 | ClientProvinceCode | longtext | YES | - | 经销商所在省份编号 |
| 14 | DistributorProvinceName | longtext | YES | - | 分销商所在省份名称 |
| 15 | DistributorProvinceCode | longtext | YES | - | 分销商所在省份编号 |

---

## 八、溯源管理模块

### 22. v_tracerecords

- **中文名称**: 溯源查询记录视图
- **业务说明**: 展示产品溯源查询的记录信息，包含商品信息、出库经销商和扫码地理位置。用于产品溯源追踪和消费者扫码数据分析。
- **定义者**: root@% | **安全类型**: DEFINER | **可更新**: YES
- **依赖表**: `lgs_tracerecords`

| 序号 | 字段名 | 数据类型 | 可空 | 默认值 | 中文说明 |
|------|--------|----------|------|--------|----------|
| 1 | CreatedTime | datetime(6) | NO | - | 创建时间（溯源查询时间） |
| 2 | GoodsCode | varchar(255) | YES | - | 产品编号 |
| 3 | GoodsName | varchar(300) | YES | - | 产品名称 |
| 4 | ClientCode | varchar(255) | YES | - | 出库经销商编号 |
| 5 | ClientName | varchar(255) | YES | - | 出库经销商名称 |
| 6 | ProvinceName | varchar(255) | YES | - | 省份名称 |
| 7 | ProvinceCode | varchar(255) | YES | - | 省份编号 |
| 8 | CityName | varchar(255) | YES | - | 城市名称 |
| 9 | CityCode | varchar(255) | YES | - | 城市编号 |
| 10 | districtCode | varchar(255) | YES | - | 区县编号 |
| 11 | districtName | varchar(255) | YES | - | 区县名称 |
| 12 | CustomerId | int(11) | NO | - | 企业ID（租户标识） |

---

## 附录一：视图依赖关系总表

| 视图名称 | 依赖的基础表 | 关联类型 |
|----------|-------------|----------|
| v_ast_instoreregister | ast_instoreregister | 直接映射 + 过滤 |
| v_ast_sendtagregister | ast_sendtagregister | 直接映射 + 过滤 |
| v_ast_sendtagstatistics | ast_sendtagstatistics, ast_tags | LEFT JOIN + 过滤 |
| v_ast_sendtagstock | ast_sendtagstock, lgs_factorys, ast_tags | 多表LEFT JOIN + 过滤 |
| v_ast_tagapplyorderdetails | ast_tagapplyorderdetails, ast_tagapplyorders, ast_tags, lgs_factorys, lgs_goods | 多表JOIN + 过滤 |
| v_china_regions | lgs_provinces, lgs_citys, lgs_areas | 多表LEFT JOIN |
| v_client_allocationdetails | lgs_clientallocationdetails, lgs_clients | LEFT JOIN + 过滤 |
| v_client_exitstoredetails | lgs_clientexitstoreorders, lgs_clientexitstoreorderdetails, lgs_clients | INNER JOIN + LEFT JOIN + 过滤 |
| v_client_instoredetails | lgs_client_instoreorders, lgs_client_instoreorderdetails, lgs_clients | INNER JOIN + LEFT JOIN + 过滤 |
| v_client_outstoredetails | lgs_clientoutstoreorders, lgs_clientoutstoreorderdetails, lgs_clients | INNER JOIN + LEFT JOIN + 过滤 |
| v_client_stock | lgs_clientstock, lgs_clients | LEFT JOIN + 过滤 |
| v_depot_allocationdetails | lgs_allocationdetails | 直接映射 + 过滤 |
| v_depot_exitstoredetails | lgs_exitstoredetails | 直接映射 + 过滤 |
| v_depot_instoredetails | lgs_instoredetails | 直接映射 + 过滤 |
| v_depot_outstoredetails | lgs_outstoredetails | 直接映射 + 过滤 |
| v_depot_stock | lgs_depotstock | 直接映射 + 过滤 |
| v_exceptionqueryrecords | lgs_exceptionqueryrecords | 直接映射 |
| v_fakeqrecs | lgs_fakeqrecs | 直接映射 |
| v_fleeinggoodsrecords | lgs_fleeinggoodsrecords, lgs_clients | LEFT JOIN |
| v_fleeinginoutrecords | lgs_fleeinginoutrecords, lgs_clients | LEFT JOIN |
| v_store_instoredetails | lgs_storeinstoredetails, lgs_clients | LEFT JOIN + 过滤 |
| v_tracerecords | lgs_tracerecords | 直接映射 |

---

## 附录二：高频引用表统计

| 被引用表 | 引用次数 | 引用该表的视图 |
|----------|----------|---------------|
| lgs_clients | 9 | v_client_allocationdetails, v_client_exitstoredetails, v_client_instoredetails, v_client_outstoredetails, v_client_stock, v_fleeinggoodsrecords, v_fleeinginoutrecords, v_store_instoredetails (x2) |
| ast_tags | 3 | v_ast_sendtagstatistics, v_ast_sendtagstock, v_ast_tagapplyorderdetails |
| lgs_factorys | 2 | v_ast_sendtagstock, v_ast_tagapplyorderdetails |
| ast_tagapplyorderdetails | 1 | v_ast_tagapplyorderdetails |
| ast_tagapplyorders | 1 | v_ast_tagapplyorderdetails |
| lgs_goods | 1 | v_ast_tagapplyorderdetails |
| lgs_provinces | 1 | v_china_regions |
| lgs_citys | 1 | v_china_regions |
| lgs_areas | 1 | v_china_regions |

> `lgs_clients` 是系统核心表，被 9 个视图引用，主要用于补充经销商/分销商信息和省市区地址。
> `ast_tags` 被 3 个视图引用，主要用于关联标签编号和名称。

---

## 附录三：与旧版本的变更对照

| 变更类型 | 旧视图名 | 新视图名 | 变更说明 |
|----------|----------|----------|----------|
| 重命名 | ast_instoreregister_view | v_ast_instoreregister | 命名规范统一，增加 IsDeleted=0 过滤 |
| 重命名 | ast_sendtagregister_view | v_ast_sendtagregister | 命名规范统一，TagCode/TagName 大小写修正，增加过滤 |
| 重命名 | ast_tagapplyorderdetails_view | v_ast_tagapplyorderdetails | 命名规范统一，增加 a/b 双表 IsDeleted 过滤 |
| 重命名 | client_allocationdetails_view | v_client_allocationdetails | 命名规范统一，增加 IsDeleted=0 过滤 |
| 重命名 | client_exitstoredetails_view | v_client_exitstoredetails | 命名规范统一，增加 a/b 双表 IsDeleted 过滤 |
| 重命名 | client_instoredetails_veiw | v_client_instoredetails | 修正拼写错误 veiw→正确命名，增加过滤 |
| 重命名 | client_outstoredetails_view | v_client_outstoredetails | 命名规范统一，增加 a/b 双表 IsDeleted 过滤 |
| 重命名 | depot_allocationdetails_view | v_depot_allocationdetails | 命名规范统一，增加 IsDeleted=0 过滤 |
| 重命名 | depot_exitstoredetails_view | v_depot_exitstoredetails | 命名规范统一，增加 IsDeleted=0 过滤 |
| 重命名 | depot_instoredetails_view | v_depot_instoredetails | 命名规范统一，增加 IsDeleted=0 过滤 |
| 重命名 | depot_outstoredetails_view | v_depot_outstoredetails | 命名规范统一，增加 IsDeleted=0 过滤 |
| 重命名 | exceptionqueryrecords_view | v_exceptionqueryrecords | 命名规范统一，修正字段名 ExcetpionQueryReasonType→ExceptionQueryReasonType |
| 重命名 | fakeqrecs_view | v_fakeqrecs | 命名规范统一 |
| 重命名 | fleeinggoodsrecords_view | v_fleeinggoodsrecords | 命名规范统一 |
| 重命名 | store_instoredetails_view | v_store_instoredetails | 命名规范统一，增加 IsDeleted=0 过滤 |
| 重命名 | tracerecords_view | v_tracerecords | 命名规范统一 |
| **新增** | - | v_ast_sendtagstatistics | 发标统计视图 |
| **新增** | - | v_ast_sendtagstock | 发标库存月报视图 |
| **新增** | - | v_china_regions | 中国行政区划视图 |
| **新增** | - | v_client_stock | 经销商库存月报视图 |
| **新增** | - | v_depot_stock | 仓库库存月报视图 |
| **新增** | - | v_fleeinginoutrecords | 窜货出入记录视图 |

---

## 附录四：已知问题与建议

| 类型 | 问题描述 | 涉及视图 | 建议 |
|------|----------|----------|------|
| 字段名交叉 | DistributorProvinceCode 映射的是 c.Province（名称），DistributorProvinceName 映射的是 c.ProvinceCode（编号） | v_client_instoredetails | 交换字段别名使其与实际含义一致 |
| 字段命名不统一 | 大小写不一致：如 `tagCode` vs `TagCode`, `districtCode` vs `DistrictCode`, `monthOutStoreNum` vs `MonthInStoreNum` | 多个视图 | 统一为 PascalCase 命名规范 |
| 字符集 | 使用 `CONVERT USING utf8mb4` 进行 JOIN | v_fleeinggoodsrecords | 建议统一基础表字符集，避免运行时转换开销 |
| 源表字段拼写 | 源表字段 `YeahMonth` 应为 `YearMonth` | v_client_stock, v_depot_stock | 修正源表字段名 |
