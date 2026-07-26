# 问题及 SQL 用例

> 数据库：MySQL 5.7 | 多租户按 `CustomerId` 隔离，其值统一赋值为42
> 所有 SQL 中 `?` 为参数占位符

---

## 问题分类总览

| 章节 | 系列 | 问题范围 | 数量 |
|------|------|----------|------|
| 一、会员类问题 | M 系列 | Q-001 ～ Q-025、Q-077 | 26 题 |
| 二、门店动销类问题 | C 系列 | Q-026 ～ Q-040（含 Q-030b） | 14 题 |
| 三、会员活动类问题 | K 系列 | Q-041 ～ Q-055 | 15 题 |
| 四、活动复盘类问题 | A 系列 | Q-056 ～ Q-063 | 8 题 |
| 五、渠道分布与门店开拓类问题 | D 系列 | Q-065 ～ Q-075 | 10 题 |
| 六、防窜货类问题 | F 系列 | Q-F01 ～ Q-F04 | 4 题 |
| 七、（已合并至八） | — | — | — |
| 八、仓库出入调退类问题 | W 系列 | Q-W01 ～ Q-W10 | 10 题 |
| 九、产品库存类问题 | P 系列 | Q-P01 ～ Q-P07 | 7 题 |
| 十、防伪码查询类问题 | S 系列 | Q-S01 ～ Q-S06 | 6 题 |
| **合计** | | | **100 题** |

---

## 一、会员类问题（M 系列）

---

### Q-001 · 平台目前共有多少注册会员？

**对应指标**: M-001 注册会员数

```sql
SELECT COUNT(DISTINCT m.Id) AS 注册会员数
FROM mka_memberses m
WHERE m.CustomerId = ?;
```

---

### Q-002 · 本月新增了多少会员？

**对应指标**: M-002 新增会员数

```sql
SELECT COUNT(DISTINCT m.Id) AS 本月新增会员数
FROM mka_memberses m
WHERE m.CustomerId = ?
  AND m.CreatedTime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND m.CreatedTime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH);
```

---

### Q-003 · 上个月新增了多少会员？与上上月相比增长了多少？

**对应指标**: M-002 新增会员数（环比）

```sql
SELECT
    COUNT(DISTINCT CASE
        WHEN m.CreatedTime >= DATE_FORMAT(DATE_SUB(NOW(), INTERVAL 1 MONTH), '%Y-%m-01')
         AND m.CreatedTime <  DATE_FORMAT(NOW(), '%Y-%m-01')
        THEN m.Id END) AS 上月新增,
    COUNT(DISTINCT CASE
        WHEN m.CreatedTime >= DATE_FORMAT(DATE_SUB(NOW(), INTERVAL 2 MONTH), '%Y-%m-01')
         AND m.CreatedTime <  DATE_FORMAT(DATE_SUB(NOW(), INTERVAL 1 MONTH), '%Y-%m-01')
        THEN m.Id END) AS 上上月新增
FROM mka_memberses m
WHERE m.CustomerId = ?;
-- 环比增长率在应用层计算：(上月 - 上上月) / 上上月 * 100
```

---

### Q-004 · 各经销商名下分别有多少注册会员？

**对应指标**: M-001 按渠道拆分

```sql
SELECT
    m.ClientName AS 经销商,
    COUNT(DISTINCT m.Id) AS 注册会员数
FROM mka_memberses m
WHERE m.CustomerId = ?
GROUP BY m.ClientName
ORDER BY 注册会员数 DESC;
```

---

### Q-005 · 各门店本月新增会员数排行是怎样的？

**对应指标**: M-002 门店维度

```sql
SELECT
    m.StoreId,
    m.StoreName AS 门店,
    m.ClientName AS 所属经销商,
    COUNT(DISTINCT m.Id) AS 本月新增会员数
FROM mka_memberses m
WHERE m.CustomerId = ?
  AND m.CreatedTime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND m.CreatedTime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY m.StoreId, m.StoreName, m.ClientName
ORDER BY 本月新增会员数 DESC;
```

---

### Q-006 · 本月活跃会员数是多少？活跃率是多少？

**对应指标**: M-003 活跃会员数 + 活跃率

```sql
SELECT
    active.活跃会员数,
    total.注册会员数,
    ROUND(active.活跃会员数 / total.注册会员数 * 100, 2) AS 活跃率
FROM (
    SELECT COUNT(DISTINCT u.UserId) AS 活跃会员数
    FROM (
        SELECT sr.UserId
        FROM afe_scanqrcode_record sr
        WHERE sr.CustomerId = ?
          AND sr.CreatedAt >= DATE_FORMAT(NOW(), '%Y-%m-01')
          AND sr.UserId > 0
        UNION
        SELECT d.UserId
        FROM mka_integraldetails d
        WHERE d.CustomerId = ?
          AND d.CreatedTime >= DATE_FORMAT(NOW(), '%Y-%m-01')
          AND d.UserId > 0
          AND d.PointType = 0
          AND d.IsDeleted = 0
    ) u
) AS active,
(
    SELECT COUNT(DISTINCT m.Id) AS 注册会员数
    FROM mka_memberses m
    WHERE m.CustomerId = ?
) AS total;
```

---

### Q-007 · 近 30 天活跃会员数趋势如何（按天统计）？

**对应指标**: M-003 按日粒度

```sql
SELECT
    DATE(u.action_time) AS 日期,
    COUNT(DISTINCT u.UserId) AS 日活跃会员数
FROM (
    SELECT sr.UserId, sr.CreatedAt AS action_time
    FROM afe_scanqrcode_record sr
    WHERE sr.CustomerId = ?
      AND sr.CreatedAt >= DATE_SUB(NOW(), INTERVAL 30 DAY)
      AND sr.UserId > 0
    UNION ALL
    SELECT d.UserId, d.CreatedTime AS action_time
    FROM mka_integraldetails d
    WHERE d.CustomerId = ?
      AND d.CreatedTime >= DATE_SUB(NOW(), INTERVAL 30 DAY)
      AND d.UserId > 0
      AND d.PointType = 0
      AND d.IsDeleted = 0
) u
GROUP BY DATE(u.action_time)
ORDER BY 日期;
```

---

### Q-008 · 当前流失会员数是多少？流失率是多少？

**对应指标**: M-004 流失会员数（默认 90 天阈值）

```sql
SELECT
    lost.流失会员数,
    total.注册会员数,
    ROUND(lost.流失会员数 / total.注册会员数 * 100, 2) AS 流失率
FROM (
    SELECT COUNT(DISTINCT m.Id) AS 流失会员数
    FROM mka_memberses m
    LEFT JOIN (
        SELECT sr.UserId, MAX(sr.CreatedAt) AS last_active
        FROM afe_scanqrcode_record sr
        WHERE sr.CustomerId = ?
        GROUP BY sr.UserId
    ) latest ON m.Id = latest.UserId
    WHERE m.CustomerId = ?
      AND (latest.last_active IS NULL OR latest.last_active < DATE_SUB(NOW(), INTERVAL 90 DAY))
) AS lost,
(
    SELECT COUNT(DISTINCT m2.Id) AS 注册会员数
    FROM mka_memberses m2
    WHERE m2.CustomerId = ?
) AS total;
```

---

### Q-009 · 各经销商的流失会员数分别是多少？

**对应指标**: M-004 按渠道拆分

```sql
SELECT
    m.ClientName AS 经销商,
    COUNT(DISTINCT m.Id) AS 流失会员数
FROM mka_memberses m
LEFT JOIN (
    SELECT sr.UserId, MAX(sr.CreatedAt) AS last_active
    FROM afe_scanqrcode_record sr
    WHERE sr.CustomerId = ?
    GROUP BY sr.UserId
) latest ON m.Id = latest.UserId
WHERE m.CustomerId = ?
  AND (latest.last_active IS NULL OR latest.last_active < DATE_SUB(NOW(), INTERVAL 90 DAY))
GROUP BY m.ClientName
ORDER BY 流失会员数 DESC;
```

---

### Q-010 · 本月复购会员数是多少？复购率是多少？

**对应指标**: M-005 复购会员数

```sql
SELECT COUNT(DISTINCT member_id) AS 复购会员数
FROM (
    SELECT member_id, COUNT(*) AS total_buy
    FROM (
        SELECT d.UserId AS member_id
        FROM mka_integraldetails d
        WHERE d.CustomerId = ?
          AND d.PointType = 0
          AND d.CreatedTime >= DATE_FORMAT(NOW(), '%Y-%m-01')
        UNION ALL
        SELECT r.ParticipantId AS member_id
        FROM afe_activity_record r
        INNER JOIN afe_activity a ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
        WHERE r.CustomerId = ?
          AND a.SuitableTarget = 'Customer'
          AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
          AND r.CreatedAt >= DATE_FORMAT(NOW(), '%Y-%m-01')
          AND r.ParticipantId > 0
    ) all_actions
    GROUP BY member_id
    HAVING COUNT(*) >= 2
) t;
```

---

### Q-011 · 本月首购会员数是多少？

**对应指标**: M-006 首购会员数

```sql
SELECT COUNT(DISTINCT f.MemberId) AS 首购会员数
FROM (
    SELECT MemberId, MIN(CreatedAt) AS first_buy_time
    FROM fls_firstbuy_member
    WHERE CustomerId = ?
    GROUP BY MemberId
) f
WHERE f.first_buy_time >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND f.first_buy_time < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH);
```

---

### Q-012 · 各门店本月首购会员数排行？

**对应指标**: M-006 按门店拆分

```sql
SELECT
    f_info.CodeStoreName AS 首购门店,
    f_info.CodeClientName AS 所属经销商,
    COUNT(DISTINCT f_info.MemberId) AS 首购会员数
FROM (
    SELECT f.MemberId, f.CodeClientName, f.CodeStoreName
    FROM fls_firstbuy_member f
    INNER JOIN (
        SELECT MemberId, MIN(CreatedAt) AS first_time
        FROM fls_firstbuy_member
        WHERE CustomerId = ?
        GROUP BY MemberId
    ) dedup ON f.MemberId = dedup.MemberId AND f.CreatedAt = dedup.first_time
    WHERE f.CustomerId = ?
      AND f.CreatedAt >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND f.CreatedAt < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
) f_info
GROUP BY f_info.CodeStoreName, f_info.CodeClientName
ORDER BY 首购会员数 DESC;
```

---

### Q-013 · 本月首购会员最多购买的是哪些产品？

**对应指标**: M-006 按首购产品拆分

```sql
SELECT
    f.GoodsCode AS 产品编码,
    f.GoodsName AS 产品名称,
    COUNT(DISTINCT f.MemberId) AS 首购会员数
FROM (
    SELECT MemberId, GoodsCode, GoodsName, MIN(CreatedAt) AS first_buy_time
    FROM fls_firstbuy_member
    WHERE CustomerId = ?
    GROUP BY MemberId, GoodsCode, GoodsName
) f
WHERE f.first_buy_time >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND f.first_buy_time < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY f.GoodsCode, f.GoodsName
ORDER BY 首购会员数 DESC;
```

---

### Q-015 · 帮我统计下近3个月的首购会员，后续产生二次购买行为的是多少？

**对应指标**: M-006 首购会员二次购买转化

```sql
-- 近3个月首购会员（first_buy_time 在近3个月内）
-- 二次购买：首购后在 mka_integraldetails(PointType=0) 或 afe_activity_record 中再次出现
SELECT
    COUNT(DISTINCT f.MemberId) AS 近3月首购会员数,
    COUNT(DISTINCT rebuy.MemberId) AS 产生二次购买会员数,
    ROUND(COUNT(DISTINCT rebuy.MemberId) / COUNT(DISTINCT f.MemberId) * 100, 2) AS 二次购买转化率
FROM (
    SELECT MemberId, MIN(CreatedAt) AS first_buy_time
    FROM fls_firstbuy_member
    WHERE CustomerId = ?
      AND CreatedAt >= DATE_FORMAT(DATE_SUB(NOW(), INTERVAL 3 MONTH), '%Y-%m-01')
    GROUP BY MemberId
) f
LEFT JOIN (
    SELECT DISTINCT UserId AS MemberId
    FROM mka_integraldetails
    WHERE CustomerId = ?
      AND PointType = 0
      AND IsDeleted = 0
    UNION
    SELECT DISTINCT r.ParticipantId AS MemberId
    FROM afe_activity_record r
    INNER JOIN afe_activity a ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
    WHERE r.CustomerId = ?
      AND a.SuitableTarget = 'Customer'
      AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
      AND r.ParticipantId > 0
) rebuy ON rebuy.MemberId = f.MemberId
-- 二次购买需发生在首购之后（应用层可进一步过滤 action_time > first_buy_time）
;
```

---

### Q-016 · 各标签下分别有多少会员？占总会员比例是多少？

**对应指标**: M-009 会员标签分布

```sql
SELECT
    t.TagName AS 标签名称,
    t.TagCode AS 标签类型,
    COUNT(DISTINCT mt.TargetId) AS 会员数量,
    ROUND(
        COUNT(DISTINCT mt.TargetId)
        / (SELECT COUNT(DISTINCT Id) FROM mka_memberses WHERE CustomerId = ?) * 100
    , 2) AS 占注册会员比例
FROM fls_member_tag mt
INNER JOIN fls_tag t ON t.TagId = mt.TagId
WHERE t.CustomerId = ?
  AND mt.TargetType = 1
GROUP BY t.TagName, t.TagCode
ORDER BY 会员数量 DESC;
```

---

### Q-018 · 查询某个会员的基本信息和当前可用积分？

**对应指标**: M-001 + 积分余额

```sql
SELECT
    m.Id AS 会员ID,
    m.Phone AS 手机号,
    m.Name AS 姓名,
    m.ClientName AS 归属经销商,
    m.StoreName AS 归属门店,
    m.TotalPoints AS 累计积分,
    m.UsePoints AS 已用积分,
    (m.TotalPoints - m.UsePoints) AS 可用积分,
    m.CreatedTime AS 注册时间
FROM mka_memberses m
WHERE m.CustomerId = ?
  AND m.Id = ?;
```

---

### Q-019 · 近 7 天每天新增会员数趋势？

**对应指标**: M-002 按日粒度

```sql
SELECT
    DATE(m.CreatedTime) AS 日期,
    COUNT(DISTINCT m.Id) AS 新增会员数
FROM mka_memberses m
WHERE m.CustomerId = ?
  AND m.CreatedTime >= DATE_SUB(NOW(), INTERVAL 7 DAY)
GROUP BY DATE(m.CreatedTime)
ORDER BY 日期;
```

---

### Q-021 · 本月各门店的积分参与次数和参与人数分别是多少？（积分类型：产品积分 or 所有类型）

**对应指标**: K-005 积分参与次数（门店维度，可按积分类型筛选）

```sql
-- PointType = 0 为产品积分；如需所有类型，去掉 AND d.PointType = 0
SELECT
    d.StoreName AS 门店,
    d.ClientName AS 所属经销商,
    COUNT(*) AS 积分参与次数,
    COUNT(DISTINCT d.UserId) AS 积分参与人数,
    SUM(d.Points) AS 积分总量
FROM mka_integraldetails d
WHERE d.CustomerId = ?
  AND d.PointType = 0          -- 产品积分；如需所有类型请删除此行
  AND d.IsDeleted = 0
  AND d.CreatedTime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND d.CreatedTime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY d.StoreName, d.ClientName
ORDER BY 积分参与次数 DESC;
```

---

### Q-022 · 哪些会员发生过异店扫码行为？近 30 天有多少次？

```sql
SELECT
    r.MemberId AS 会员ID,
    r.MemberPhone AS 手机号,
    r.MemberStoreName AS 归属门店,
    r.StoreName AS 扫码门店,
    COUNT(*) AS 异店扫码次数
FROM mka_member_different_store_record r
WHERE r.CustomerId = ?
  AND r.ScanCodeTime >= DATE_SUB(NOW(), INTERVAL 30 DAY)
GROUP BY r.MemberId, r.MemberPhone, r.MemberStoreName, r.StoreName
ORDER BY 异店扫码次数 DESC;
```

---

### Q-023 · 本月新增会员中，首购产品 TOP5 是哪些？

**对应指标**: M-002 + M-006 联合分析

```sql
SELECT
    f_dedup.GoodsCode AS 首购产品编码,
    f_dedup.GoodsName AS 首购产品名称,
    COUNT(DISTINCT m.Id) AS 会员数
FROM mka_memberses m
INNER JOIN (
    SELECT MemberId, GoodsCode, GoodsName, MIN(CreatedAt) AS first_buy_time
    FROM fls_firstbuy_member
    WHERE CustomerId = ?
    GROUP BY MemberId, GoodsCode, GoodsName
) f_dedup ON f_dedup.MemberId = m.Id
WHERE m.CustomerId = ?
  AND m.CreatedTime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND m.CreatedTime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY f_dedup.GoodsCode, f_dedup.GoodsName
ORDER BY 会员数 DESC
LIMIT 5;
```

---

### Q-077 · 按门店统计近 6 个月新增会员数排行？

```sql
SELECT
    m.StoreId AS 门店ID,
    m.StoreName AS 门店名称,
    m.ClientName AS 所属经销商,
    COUNT(DISTINCT m.Id) AS 近6月新增会员数
FROM mka_memberses m
WHERE m.CustomerId = ?
  AND m.CreatedTime >= DATE_FORMAT(DATE_SUB(NOW(), INTERVAL 6 MONTH), '%Y-%m-01')
  AND m.StoreId IS NOT NULL
  AND m.StoreId > 0
GROUP BY m.StoreId, m.StoreName, m.ClientName
ORDER BY 近6月新增会员数 DESC;
```

---

### Q-024 · 各省份的注册会员数分布？

```sql
SELECT
    m.PrivoinceName AS 省份,
    COUNT(DISTINCT m.Id) AS 注册会员数
FROM mka_memberses m
WHERE m.CustomerId = ?
  AND m.PrivoinceName IS NOT NULL
GROUP BY m.PrivoinceName
ORDER BY 注册会员数 DESC;
```

---

### Q-025 · 导购名下各有多少会员？导购拉新排行？

```sql
SELECT
    m.PromoterUserId AS 导购ID,
    m.PromoterName AS 导购姓名,
    m.StoreName AS 所属门店,
    COUNT(DISTINCT m.Id) AS 名下会员数
FROM mka_memberses m
WHERE m.CustomerId = ?
  AND m.PromoterUserId IS NOT NULL
GROUP BY m.PromoterUserId, m.PromoterName, m.StoreName
ORDER BY 名下会员数 DESC;
```

---

## 二、门店动销类问题（C 系列）

---

### Q-026 · 本月各门店的会员积分参与次数和参与人数分别是多少？

**对应指标**: K-005 积分参与次数（门店维度）

> **口径说明**：统计会员扫码积分行为（`mka_integraldetails`，`PointType = 0`）。不含出库动销（经销商出库行为暂无对应表）。

```sql
SELECT
    d.StoreName AS 门店,
    d.ClientName AS 所属经销商,
    COUNT(*) AS 积分参与次数,
    COUNT(DISTINCT d.UserId) AS 积分参与人数,
    SUM(d.Points) AS 积分总量
FROM mka_integraldetails d
WHERE d.CustomerId = ?
  AND d.PointType = 0
  AND d.CreatedTime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND d.CreatedTime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY d.StoreName, d.ClientName
ORDER BY 积分参与次数 DESC;
```

---

### Q-027 · 各门店近 3 个月每月的会员积分参与次数趋势？

**对应指标**: K-005 积分参与次数（月度趋势）

> **口径说明**：统计会员扫码积分行为（`PointType = 0`）。不含出库动销。

```sql
SELECT
    DATE_FORMAT(d.CreatedTime, '%Y-%m') AS 月份,
    d.StoreName AS 门店,
    d.ClientName AS 所属经销商,
    COUNT(*) AS 积分参与次数,
    COUNT(DISTINCT d.UserId) AS 积分参与人数
FROM mka_integraldetails d
WHERE d.CustomerId = ?
  AND d.PointType = 0
  AND d.CreatedTime >= DATE_FORMAT(DATE_SUB(NOW(), INTERVAL 3 MONTH), '%Y-%m-01')
GROUP BY DATE_FORMAT(d.CreatedTime, '%Y-%m'), d.StoreName, d.ClientName
ORDER BY 月份, 积分参与次数 DESC;
```

---

### Q-028 · 本月各产品的会员积分扫码次数排行？

**对应指标**: K-005 积分参与次数（产品维度）

> **口径说明**：统计会员扫码积分行为（`PointType = 0`）。不含出库动销。

```sql
SELECT
    d.GoodsCode AS 产品编码,
    d.GoodsName AS 产品名称,
    COUNT(*) AS 动销次数,
    COUNT(DISTINCT d.UserId) AS 参与会员数,
    SUM(d.Points) AS 发放积分总量
FROM mka_integraldetails d
WHERE d.CustomerId = ?
  AND d.PointType = 0
  AND d.CreatedTime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND d.CreatedTime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY d.GoodsCode, d.GoodsName
ORDER BY 动销次数 DESC;
```

---

### Q-029 · 某门店本月每天的会员积分参与次数趋势？

**对应指标**: K-005 积分参与次数（日粒度，门店维度）

> **口径说明**：统计会员扫码积分行为（`PointType = 0`）。不含出库动销。

```sql
SELECT
    DATE(d.CreatedTime) AS 日期,
    COUNT(*) AS 动销次数,
    COUNT(DISTINCT d.UserId) AS 参与会员数
FROM mka_integraldetails d
WHERE d.CustomerId = ?
  AND d.StoreId = ?
  AND d.PointType = 0
  AND d.CreatedTime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND d.CreatedTime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY DATE(d.CreatedTime)
ORDER BY 日期;
```

---

### Q-030 · 各经销商本月出库动销次数汇总？

**对应指标**: 渠道出库动销（经销商维度）

> ⚠️ **待确认口径**：经销商出库动销暂无对应数据表，SQL 待补充。
> 请确认出库行为对应的表名及过滤条件后补充 SQL。

```sql
-- 待补充：需确认经销商出库动销对应的数据表
```

---

### Q-030b · 本月各门店动销行为综合汇总（门店/经销商/省份维度）？

**对应指标**: 门店动销全口径（门店维度）

> **口径说明**：按门店归属，分别统计四类行为次数：门店抽奖（`SuitableTarget = 'Store'`）、门店售出（`afe_scanqrcode_record`）、会员抽奖（`SuitableTarget = 'Customer'`）、会员积分（`mka_integraldetails`）。

```sql
SELECT
    t.StoreId,
    t.StoreName AS 门店,
    t.ClientName AS 所属经销商,
    t.Province AS 省份,
    SUM(t.门店抽奖次数) AS 门店抽奖次数,
    SUM(t.门店售出次数) AS 门店售出次数,
    SUM(t.会员抽奖次数) AS 会员抽奖次数,
    SUM(t.会员积分次数) AS 会员积分次数,
    SUM(t.门店抽奖次数 + t.门店售出次数 + t.会员抽奖次数 + t.会员积分次数) AS 总动销次数
FROM (
    -- 门店抽奖（渠道活动，SuitableTarget = 'Store'）
    SELECT r.StoreId, r.StoreName, r.ClientName, r.Province,
           COUNT(*) AS 门店抽奖次数, 0 AS 门店售出次数, 0 AS 会员抽奖次数, 0 AS 会员积分次数
    FROM afe_activity_record r
    INNER JOIN afe_activity a ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
    WHERE r.CustomerId = ?
      AND a.SuitableTarget = 'Store'
      AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
      AND r.StoreId IS NOT NULL
      AND r.CreatedAt >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND r.CreatedAt < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
    GROUP BY r.StoreId, r.StoreName, r.ClientName, r.Province

    UNION ALL

    -- 门店售出（返码扫码行为）
    SELECT sr.StoreId, sr.StoreName, sr.ClientName, sr.Province,
           0, COUNT(*), 0, 0
    FROM afe_scanqrcode_record sr
    WHERE sr.CustomerId = ?
      AND sr.StoreId IS NOT NULL AND sr.StoreId > 0
      AND sr.CreatedAt >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND sr.CreatedAt < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
    GROUP BY sr.StoreId, sr.StoreName, sr.ClientName, sr.Province

    UNION ALL

    -- 会员抽奖（消费者活动，归属门店）
    SELECT r.StoreId, r.StoreName, r.ClientName, r.Province,
           0, 0, COUNT(*), 0
    FROM afe_activity_record r
    INNER JOIN afe_activity a ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
    WHERE r.CustomerId = ?
      AND a.SuitableTarget = 'Customer'
      AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
      AND r.StoreId IS NOT NULL
      AND r.CreatedAt >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND r.CreatedAt < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
    GROUP BY r.StoreId, r.StoreName, r.ClientName, r.Province

    UNION ALL

    -- 会员积分（归属门店）
    SELECT d.StoreId, d.StoreName, d.ClientName, NULL AS Province,
           0, 0, 0, COUNT(*)
    FROM mka_integraldetails d
    WHERE d.CustomerId = ?
      AND d.PointType = 0
      AND d.StoreId IS NOT NULL
      AND d.CreatedTime >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND d.CreatedTime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
    GROUP BY d.StoreId, d.StoreName, d.ClientName
) t
GROUP BY t.StoreId, t.StoreName, t.ClientName, t.Province
ORDER BY 总动销次数 DESC;
```

> **注意**：`mka_integraldetails` 无 `Province` 字段，该行为的省份列为 NULL。如需补全，可 JOIN `mka_memberses` 按 `StoreId` 取省份。

---

### Q-031 · 本月有扫码动销记录的门店数是多少？占全部门店比例？

**对应指标**: C-001 渠道动销率（门店维度）

```sql
SELECT
    COUNT(DISTINCT sr.StoreId) AS 动销门店数,
    COUNT(DISTINCT sr.ClientId) AS 动销经销商数
FROM afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.IsChannelAwarded = 0
  AND sr.CreatedAt >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND sr.CreatedAt < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH);
-- 动销率 = 动销门店数 / 全部门店数（需对接门店配置表）
```

---

### Q-034 · 哪些经销商超过 90 天没有出库动销记录？

**对应指标**: C-007 异常渠道商（R1 无动销）

> ⚠️ **待确认口径**：经销商出库动销（渠道售出行为）暂无对应数据表，SQL 待补充。
> 当前已知表 `afe_scanqrcode_record` 记录的是会员扫码行为，不区分出库场景；`mka_channelintegraldetails` 字段不足以支撑此查询。
> 请确认出库行为对应的表名及过滤条件后补充 SQL。

```sql
-- 待补充：需确认经销商出库动销对应的数据表
```

---

### Q-035 · 各省份本月扫码次数分布？

**对应指标**: C-004 渠道覆盖率（地域维度）

```sql
SELECT
    sr.Province AS 省份,
    COUNT(*) AS 扫码次数,
    COUNT(DISTINCT sr.ClientId) AS 活跃经销商数,
    COUNT(DISTINCT sr.StoreId) AS 活跃门店数,
    COUNT(DISTINCT sr.UserId) AS 扫码会员数
FROM afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.CreatedAt >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND sr.CreatedAt < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
  AND sr.Province IS NOT NULL
GROUP BY sr.Province
ORDER BY 扫码次数 DESC;
```

---

### Q-036 · 本月各产品的扫码次数排行？

**对应指标**: C-001 动销率（产品维度）

```sql
SELECT
    sr.GoodsId,
    sr.GoodsName AS 产品名称,
    COUNT(*) AS 扫码次数,
    COUNT(DISTINCT sr.UserId) AS 扫码会员数,
    COUNT(DISTINCT sr.StoreId) AS 覆盖门店数
FROM afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.CreatedAt >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND sr.CreatedAt < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
  AND sr.GoodsId IS NOT NULL
GROUP BY sr.GoodsId, sr.GoodsName
ORDER BY 扫码次数 DESC;
```

---

### Q-076 · 近一年各门店每月新增会员趋势？

```sql
SELECT
    DATE_FORMAT(m.CreatedTime, '%Y-%m') AS 月份,
    m.StoreId AS 门店ID,
    m.StoreName AS 门店名称,
    m.ClientName AS 所属经销商,
    COUNT(DISTINCT m.Id) AS 新增会员数
FROM mka_memberses m
WHERE m.CustomerId = ?
  AND m.CreatedTime >= DATE_FORMAT(DATE_SUB(NOW(), INTERVAL 12 MONTH), '%Y-%m-01')
  AND m.StoreId IS NOT NULL
  AND m.StoreId > 0
GROUP BY DATE_FORMAT(m.CreatedTime, '%Y-%m'), m.StoreId, m.StoreName, m.ClientName
ORDER BY 月份, 新增会员数 DESC;
```

---

### Q-037 · 近 6 个月每月扫码总次数趋势？

**对应指标**: S-001 防伪查询总次数（月度趋势）

```sql
SELECT
    DATE_FORMAT(sr.CreatedAt, '%Y-%m') AS 月份,
    COUNT(*) AS 扫码总次数,
    COUNT(DISTINCT sr.Qrcode) AS 被查询码数,
    COUNT(DISTINCT sr.UserId) AS 查询会员数
FROM afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.CreatedAt >= DATE_FORMAT(DATE_SUB(NOW(), INTERVAL 6 MONTH), '%Y-%m-01')
GROUP BY DATE_FORMAT(sr.CreatedAt, '%Y-%m')
ORDER BY 月份;
```

---

### Q-039 · 本月各经销商的会员开拓数（名下新增会员）是多少？

**对应指标**: M-002 按经销商维度

```sql
SELECT
    m.ClientName AS 经销商,
    COUNT(DISTINCT m.Id) AS 本月新增会员数
FROM mka_memberses m
WHERE m.CustomerId = ?
  AND m.CreatedTime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND m.CreatedTime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY m.ClientName
ORDER BY 本月新增会员数 DESC;
```

---

### Q-040 · 各分销商名下本月出库动销次数和会员数？

**对应指标**: 渠道出库动销（分销商维度）

> ⚠️ **待确认口径**：分销商出库动销暂无对应数据表，SQL 待补充。
> `mka_channelintegraldetails` 有 `ChannelType = 2`（分销商）字段，但缺少 `StoreName`、`GoodsName` 等维度，且不确认是否对应出库行为。
> 请确认出库动销对应的表名及过滤条件后补充 SQL。

```sql
-- 待补充：需确认分销商出库动销对应的数据表
```

---

## 三、会员活动类问题（K 系列）

---

### Q-041 · 某活动的参与次数、参与人次、参与人数分别是多少？

**对应指标**: K-001 活动参与次数 + K-002 活动参与人数

```sql
SELECT
    a.ActivityName AS 活动名称,
    COUNT(r.RecordId) AS 参与次数,
    COUNT(r.ParticipantId) AS 参与人次,
    COUNT(DISTINCT r.ParticipantId) AS 参与人数
FROM afe_activity a
INNER JOIN afe_activity_record r
    ON r.ActivityId = a.ActivityId AND r.CustomerId = a.CustomerId
WHERE a.CustomerId = ?
  AND a.ActivityId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
GROUP BY a.ActivityName;
```

---

### Q-042 · 本月所有消费者活动的参与人数排行？

**对应指标**: K-002 活动参与人数（多活动对比）

```sql
SELECT
    a.ActivityId,
    a.ActivityName AS 活动名称,
    a.BeginTime AS 开始时间,
    a.EndTime AS 结束时间,
    COUNT(DISTINCT r.ParticipantId) AS 参与人数,
    COUNT(r.RecordId) AS 参与人次
FROM afe_activity a
INNER JOIN afe_activity_record r
    ON r.ActivityId = a.ActivityId AND r.CustomerId = a.CustomerId
WHERE a.CustomerId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
  AND r.CreatedAt >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND r.CreatedAt < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY a.ActivityId, a.ActivityName, a.BeginTime, a.EndTime
ORDER BY 参与人数 DESC;
```

---

### Q-043 · 某活动带来了多少新注册会员（活动拉新数）？

**对应指标**: K-003 活动拉新会员数

```sql
SELECT COUNT(DISTINCT r.ParticipantId) AS 活动拉新会员数
FROM afe_activity_record r
INNER JOIN afe_activity a
    ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
INNER JOIN mka_memberses m
    ON m.Id = r.ParticipantId AND m.CustomerId = r.CustomerId
WHERE r.CustomerId = ?
  AND r.ActivityId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
  AND m.CreatedTime BETWEEN a.BeginTime AND a.EndTime;
-- 活动拉新率 = 活动拉新会员数 / 参与人数（应用层计算）
```

---

### Q-044 · 某活动各礼品的领取率是多少？

**对应指标**: K-004 礼品领取率

```sql
SELECT
    aa.PrizeName AS 礼品名称,
    aa.PrizeType AS 礼品类型,
    COUNT(*) AS 发放总量,
    SUM(CASE WHEN aa.Status = 1 THEN 1 ELSE 0 END) AS 已领取数量,
    SUM(CASE WHEN aa.Status = 0 THEN 1 ELSE 0 END) AS 未领取数量,
    SUM(aa.Amount) AS 发放总金额,
    ROUND(SUM(CASE WHEN aa.Status = 1 THEN 1 ELSE 0 END) / COUNT(*) * 100, 2) AS 领取率
FROM afe_activity_award aa
WHERE aa.CustomerId = ?
  AND aa.ActivityId = ?
GROUP BY aa.PrizeName, aa.PrizeType
ORDER BY 发放总量 DESC;
```

---

### Q-045 · 某活动参与的高峰时段是哪些小时？

**对应指标**: K-006 活动时段活跃度

```sql
SELECT
    DATE_FORMAT(r.CreatedAt, '%Y-%m-%d %H:00') AS 时段,
    COUNT(r.RecordId) AS 参与人次,
    COUNT(DISTINCT r.ParticipantId) AS 参与人数
FROM afe_activity_record r
INNER JOIN afe_activity a
    ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
WHERE r.CustomerId = ?
  AND r.ActivityId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
GROUP BY DATE_FORMAT(r.CreatedAt, '%Y-%m-%d %H:00')
ORDER BY 时段;
```

---

### Q-046 · 某活动参与人数的省市分布是怎样的？

**对应指标**: K-007 活动地域分析

```sql
SELECT
    r.Province AS 省,
    r.City AS 市,
    COUNT(r.RecordId) AS 参与人次,
    COUNT(DISTINCT r.ParticipantId) AS 参与人数,
    COUNT(DISTINCT CASE WHEN aw.Status = 1 THEN aw.RecordId END) AS 中奖次数,
    SUM(aw.Amount) AS 发放金额
FROM afe_activity_record r
INNER JOIN afe_activity a
    ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
LEFT JOIN afe_activity_award aw
    ON aw.RecordId = r.RecordId AND aw.CustomerId = r.CustomerId
WHERE r.CustomerId = ?
  AND r.ActivityId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
GROUP BY r.Province, r.City
ORDER BY 参与人次 DESC;
```

---

### Q-047 · 某活动各经销商/门店的参与情况和中奖情况？

**对应指标**: K-008 活动渠道商分析

```sql
SELECT
    r.ClientName AS 经销商,
    r.StoreName AS 门店,
    COUNT(r.RecordId) AS 参与人次,
    COUNT(DISTINCT r.ParticipantId) AS 参与人数,
    COUNT(DISTINCT CASE WHEN aw.Status = 1 THEN aw.RecordId END) AS 中奖次数
FROM afe_activity_record r
INNER JOIN afe_activity a
    ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
LEFT JOIN afe_activity_award aw
    ON aw.RecordId = r.RecordId AND aw.CustomerId = r.CustomerId
WHERE r.CustomerId = ?
  AND r.ActivityId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
GROUP BY r.ClientName, r.StoreName
ORDER BY 参与人次 DESC;
```

---

### Q-048 · 本月各活动的礼品发放总金额是多少？

**对应指标**: K-004 礼品领取率（金额维度）

```sql
SELECT
    a.ActivityName AS 活动名称,
    COUNT(DISTINCT r.ParticipantId) AS 参与人数,
    SUM(aw.Amount) AS 发放总金额,
    SUM(CASE WHEN aw.Status = 1 THEN aw.Amount ELSE 0 END) AS 已领取金额,
    ROUND(SUM(CASE WHEN aw.Status = 1 THEN aw.Amount ELSE 0 END) / SUM(aw.Amount) * 100, 2) AS 金额领取率
FROM afe_activity a
INNER JOIN afe_activity_record r
    ON r.ActivityId = a.ActivityId AND r.CustomerId = a.CustomerId
LEFT JOIN afe_activity_award aw
    ON aw.RecordId = r.RecordId AND aw.CustomerId = r.CustomerId
WHERE a.CustomerId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
  AND r.CreatedAt >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND r.CreatedAt < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY a.ActivityId, a.ActivityName
ORDER BY 发放总金额 DESC;
```

---

### Q-049 · 本月积分兑换次数和消耗积分总量是多少？

**对应指标**: K-005 积分支出分析

```sql
SELECT
    COUNT(*) AS 积分兑换次数,
    SUM(ABS(d.Points)) AS 消耗积分总量,
    COUNT(DISTINCT d.UserId) AS 兑换会员数
FROM mka_integraldetails d
WHERE d.CustomerId = ?
  AND d.PointType = 1
  AND d.CreatedTime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND d.CreatedTime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH);
```

---

### Q-050 · 本月积分收入和支出的对比（积分流水汇总）？

**对应指标**: K-005 积分收支对比

```sql
SELECT
    SUM(CASE WHEN d.PointType = 0 THEN d.Points ELSE 0 END) AS 积分收入总量,
    SUM(CASE WHEN d.PointType = 1 THEN ABS(d.Points) ELSE 0 END) AS 积分支出总量,
    COUNT(CASE WHEN d.PointType = 0 THEN 1 END) AS 收入次数,
    COUNT(CASE WHEN d.PointType = 1 THEN 1 END) AS 支出次数,
    COUNT(DISTINCT CASE WHEN d.PointType = 0 THEN d.UserId END) AS 获得积分会员数,
    COUNT(DISTINCT CASE WHEN d.PointType = 1 THEN d.UserId END) AS 消耗积分会员数
FROM mka_integraldetails d
WHERE d.CustomerId = ?
  AND d.CreatedTime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND d.CreatedTime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH);
```

---

### Q-051 · 积分余额最高的 TOP20 会员是哪些？

**对应指标**: M-001 + 积分余额排行

```sql
SELECT
    m.Id AS 会员ID,
    m.Phone AS 手机号,
    m.Name AS 姓名,
    m.ClientName AS 归属经销商,
    m.StoreName AS 归属门店,
    m.TotalPoints AS 累计积分,
    m.UsePoints AS 已用积分,
    (m.TotalPoints - m.UsePoints) AS 可用积分
FROM mka_memberses m
WHERE m.CustomerId = ?
ORDER BY (m.TotalPoints - m.UsePoints) DESC
LIMIT 20;
```

---

### Q-052 · 本月积分获得最多的 TOP10 会员？

**对应指标**: K-005 积分参与次数（会员维度）

```sql
SELECT
    d.UserId AS 会员ID,
    d.MemberPhone AS 手机号,
    SUM(d.Points) AS 本月获得积分,
    COUNT(*) AS 积分次数
FROM mka_integraldetails d
WHERE d.CustomerId = ?
  AND d.PointType = 0
  AND d.CreatedTime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND d.CreatedTime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY d.UserId, d.MemberPhone
ORDER BY 本月获得积分 DESC
LIMIT 10;
```

---

### Q-053 · 本月各门店的首购会员数和积分参与人数对比？

**对应指标**: M-006 + K-005 联合分析

```sql
SELECT
    d.StoreName AS 门店,
    d.ClientName AS 所属经销商,
    COUNT(DISTINCT d.UserId) AS 积分参与人数,
    COUNT(DISTINCT f.MemberId) AS 首购会员数
FROM mka_integraldetails d
LEFT JOIN (
    SELECT f2.MemberId, f2.CodeStoreName
    FROM fls_firstbuy_member f2
    INNER JOIN (
        SELECT MemberId, MIN(CreatedAt) AS first_time
        FROM fls_firstbuy_member
        WHERE CustomerId = ?
        GROUP BY MemberId
    ) dedup ON f2.MemberId = dedup.MemberId AND f2.CreatedAt = dedup.first_time
    WHERE f2.CustomerId = ?
      AND f2.CreatedAt >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND f2.CreatedAt < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
) f ON f.CodeStoreName = d.StoreName
WHERE d.CustomerId = ?
  AND d.PointType = 0
  AND d.CreatedTime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND d.CreatedTime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY d.StoreName, d.ClientName
ORDER BY 积分参与人数 DESC;
```

---

### Q-054 · 某活动参与会员中，有多少是本次活动前从未参与过任何活动的新会员？

**对应指标**: K-003 活动拉新（历史维度）

```sql
SELECT COUNT(DISTINCT r.ParticipantId) AS 首次参与活动会员数
FROM afe_activity_record r
INNER JOIN afe_activity a
    ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
WHERE r.CustomerId = ?
  AND r.ActivityId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
  AND r.ParticipantId NOT IN (
      SELECT DISTINCT r2.ParticipantId
      FROM afe_activity_record r2
      INNER JOIN afe_activity a2
          ON a2.ActivityId = r2.ActivityId AND a2.CustomerId = r2.CustomerId
      WHERE r2.CustomerId = ?
        AND a2.SuitableTarget = 'Customer'
        AND (r2.IsRebate = 0 OR r2.IsRebate IS NULL)
        AND r2.CreatedAt < (SELECT BeginTime FROM afe_activity WHERE ActivityId = ? AND CustomerId = ?)
        AND r2.ParticipantId > 0
  );
```

---

### Q-055 · 本月各活动的人均参与次数是多少？

**对应指标**: K-001 + K-002 衍生指标

```sql
SELECT
    a.ActivityName AS 活动名称,
    COUNT(r.RecordId) AS 参与总次数,
    COUNT(DISTINCT r.ParticipantId) AS 参与人数,
    ROUND(COUNT(r.RecordId) / COUNT(DISTINCT r.ParticipantId), 2) AS 人均参与次数
FROM afe_activity a
INNER JOIN afe_activity_record r
    ON r.ActivityId = a.ActivityId AND r.CustomerId = a.CustomerId
WHERE a.CustomerId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
  AND r.CreatedAt >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND r.CreatedAt < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY a.ActivityId, a.ActivityName
ORDER BY 人均参与次数 DESC;
```

---

## 四、活动复盘类问题（A 系列）

---

### Q-056 · 某活动的出库数量、实际售出数量和扫码率分别是多少？
> ⚠️ **跨库限制**：出库数量（`afe_code_package_detail`/`afe_code_package`）的码包出库实为微码（veima_lgs）能力，与蜂铃为独立数据库实例，无法跨库 JOIN 计算扫码率。以下 SQL 中出库部分不可执行，实际售出部分（`afe_activity_record`）可正常使用。

**对应指标**: A-001 出库数量 + A-002 实际售出数量 + A-003 扫码率

```sql
SELECT
    pkg.出库数量,
    scan.实际售出数量,
    ROUND(scan.实际售出数量 / pkg.出库数量 * 100, 2) AS 扫码率
FROM (
    SELECT COUNT(*) AS 出库数量
    FROM afe_code_package_detail cpd
    INNER JOIN afe_code_package cp ON cp.PackageId = cpd.PackageId AND cp.CustomerId = cpd.CustomerId
    WHERE cpd.CustomerId = ?
      AND cp.ActivityId = ?
      AND cpd.Status >= 2  -- 已出库
) pkg,
(
    SELECT COUNT(DISTINCT r.RecordId) AS 实际售出数量
    FROM afe_activity_record r
    WHERE r.CustomerId = ?
      AND r.ActivityId = ?
      AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
) scan;
```

---

### Q-057 · 某活动的红包发放金额和礼品发放金额分别是多少？

**对应指标**: A-004 红包发放金额 + A-005 礼品发放金额

```sql
SELECT
    SUM(CASE WHEN aa.PrizeType = '1' THEN aa.Amount ELSE 0 END) AS 红包发放金额,
    SUM(CASE WHEN aa.PrizeType = '2' THEN aa.Amount ELSE 0 END) AS 礼品发放金额,
    SUM(aa.Amount) AS 总发放金额
FROM afe_activity_award aa
WHERE aa.CustomerId = ?
  AND aa.ActivityId = ?
  AND aa.Status = 1;  -- 已发放
```

---

### Q-058 · 某活动参与的门店数和参与用户数分别是多少？

**对应指标**: A-006 参与门店数 + A-007 参与用户数

```sql
SELECT
    COUNT(DISTINCT r.StoreId) AS 参与门店数,
    COUNT(DISTINCT r.ParticipantId) AS 参与用户数
FROM afe_activity_record r
WHERE r.CustomerId = ?
  AND r.ActivityId = ?
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
  AND r.ParticipantId > 0;
```

---

### Q-059 · 某活动扫码地区分布（省市维度），地区前10top榜单？

**对应指标**: A-008 扫码地区分布（Top 10）

```sql
SELECT
    r.Province AS 省份,
    r.City AS 城市,
    COUNT(r.RecordId) AS 参与次数,
    COUNT(DISTINCT r.ParticipantId) AS 参与人数,
    ROUND(COUNT(r.RecordId) / SUM(COUNT(r.RecordId)) OVER() * 100, 2) AS 占比
FROM afe_activity_record r
WHERE r.CustomerId = ?
  AND r.ActivityId = ?
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
  AND r.Province IS NOT NULL
GROUP BY r.Province, r.City
ORDER BY 参与次数 DESC
LIMIT 10;
```

---

### Q-061 · 某活动的扫码频次分布（参与1次/2次/3次…的用户数）？

**对应指标**: A-010 扫码频次分析（活动整体维度，非子活动）

```sql
SELECT
    freq.参与次数区间,
    COUNT(*) AS 用户数
FROM (
    SELECT
        r.ParticipantId,
        COUNT(r.RecordId) AS cnt,
        CASE
            WHEN COUNT(r.RecordId) = 1  THEN '参与1次'
            WHEN COUNT(r.RecordId) = 2  THEN '参与2次'
            WHEN COUNT(r.RecordId) = 3  THEN '参与3次'
            WHEN COUNT(r.RecordId) = 4  THEN '参与4次'
            WHEN COUNT(r.RecordId) = 5  THEN '参与5次'
            WHEN COUNT(r.RecordId) BETWEEN 6  AND 10  THEN '6到10次'
            WHEN COUNT(r.RecordId) BETWEEN 11 AND 20  THEN '11到20次'
            WHEN COUNT(r.RecordId) BETWEEN 21 AND 30  THEN '21到30次'
            WHEN COUNT(r.RecordId) BETWEEN 31 AND 40  THEN '31到40次'
            WHEN COUNT(r.RecordId) BETWEEN 41 AND 50  THEN '41到50次'
            WHEN COUNT(r.RecordId) BETWEEN 51 AND 60  THEN '51到60次'
            WHEN COUNT(r.RecordId) BETWEEN 61 AND 70  THEN '61到70次'
            WHEN COUNT(r.RecordId) BETWEEN 71 AND 80  THEN '71到80次'
            WHEN COUNT(r.RecordId) BETWEEN 81 AND 90  THEN '81到90次'
            WHEN COUNT(r.RecordId) BETWEEN 91 AND 100 THEN '91到100次'
            ELSE '100次以上'
        END AS 参与次数区间
    FROM afe_activity_record r
    WHERE r.CustomerId = ?
      AND r.ActivityId = ?
      AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
      AND r.ParticipantId > 0
    GROUP BY r.ParticipantId
) freq
GROUP BY freq.参与次数区间
ORDER BY MIN(freq.cnt);
```

---

### Q-062 · 某活动各奖项的派发总量、已派发数量、奖品余量及中奖率？

**对应指标**: A-011 奖品派发情况

```sql
SELECT
    a.ActivityName AS 子活动名称,
    ad.PrizeName AS 奖项名称,
    ad.PrizeType AS 奖品类型,
    ad.Quantity AS 派发总量,
    COUNT(CASE WHEN aa.Status = 1 THEN 1 END) AS 已派发数量,
    ad.Quantity - COUNT(CASE WHEN aa.Status = 1 THEN 1 END) AS 奖品余量,
    ROUND(ad.Quantity / total_rec.参与次数 * 100, 4) AS 中奖率,
    ROUND(COUNT(CASE WHEN aa.Status = 1 THEN 1 END) / total_rec.参与次数 * 100, 4) AS 实际中奖率
FROM afe_award_detail ad
INNER JOIN afe_activity a ON a.ActivityId = ad.ActivityId AND a.CustomerId = ad.CustomerId
LEFT JOIN afe_activity_award aa
    ON aa.PrizeName = ad.PrizeName AND aa.ActivityId = ad.ActivityId AND aa.CustomerId = ad.CustomerId
INNER JOIN (
    SELECT r.ActivityId, COUNT(r.RecordId) AS 参与次数
    FROM afe_activity_record r
    WHERE r.CustomerId = ?
      AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
    GROUP BY r.ActivityId
) total_rec ON total_rec.ActivityId = ad.ActivityId
WHERE ad.CustomerId = ?
  AND a.ActivityId = ?
GROUP BY a.ActivityName, ad.PrizeName, ad.PrizeType, ad.Quantity, total_rec.参与次数
ORDER BY a.ActivityName, ad.PrizeType;
```

---

### Q-063 · 某活动各门店的红包发放次数排行（门店 Top N）？
> ⚠️ **跨库限制**：出库件数（`afe_code_package_detail`/`afe_code_package`）实为微码（veima_lgs）能力，与蜂铃为独立数据库实例，无法跨库计算扫码率。以下 SQL 已移除出库子查询和 `ParentActivityId`（该字段在 `afe_activity` 中不存在），仅保留活动扫码统计。

**对应指标**: A-012 门店红包发放分析

```sql
SELECT
    r.StoreId,
    r.StoreName AS 门店,
    r.ClientName AS 所属经销商,
    COUNT(CASE WHEN a.ActivityName LIKE '%1元%' THEN 1 END) AS 一元红包次数,
    COUNT(CASE WHEN a.ActivityName LIKE '%2元%' THEN 1 END) AS 两元红包次数,
    COUNT(CASE WHEN a.ActivityName LIKE '%10元%' THEN 1 END) AS 十元红包次数,
    COUNT(r.RecordId) AS 总计
FROM afe_activity_record r
INNER JOIN afe_activity a ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
WHERE r.CustomerId = ?
  AND a.ActivityId = ?
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
GROUP BY r.StoreId, r.StoreName, r.ClientName
ORDER BY 总计 DESC;
```

---

## 五、渠道分布与门店开拓类问题（D 系列）

---

### Q-065 · 各省份下分别有多少家经销商？

**口径说明**: 以 `mka_memberses` 中 `ClientCode` 去重统计，省份取 `PrivoinceName`。

```sql
SELECT
    m.PrivoinceName AS 省份,
    COUNT(DISTINCT m.ClientCode) AS 经销商数
FROM mka_memberses m
WHERE m.CustomerId = ?
  AND m.PrivoinceName IS NOT NULL
  AND m.ClientCode IS NOT NULL
GROUP BY m.PrivoinceName
ORDER BY 经销商数 DESC;
```

---

### Q-066 · 各城市下分别有多少家门店？

```sql
SELECT
    m.PrivoinceName AS 省份,
    m.City AS 城市,
    COUNT(DISTINCT m.StoreId) AS 门店数
FROM mka_memberses m
WHERE m.CustomerId = ?
  AND m.City IS NOT NULL
  AND m.StoreId IS NOT NULL
  AND m.StoreId > 0
GROUP BY m.PrivoinceName, m.City
ORDER BY 门店数 DESC;
```

---

### Q-067 · 各区域（省/市）的会员注册量分布如何？

```sql
SELECT
    m.PrivoinceName AS 省份,
    m.City AS 城市,
    COUNT(DISTINCT m.Id) AS 注册会员数
FROM mka_memberses m
WHERE m.CustomerId = ?
  AND m.PrivoinceName IS NOT NULL
GROUP BY m.PrivoinceName, m.City
ORDER BY 注册会员数 DESC;
```

---

### Q-068 · 各经销商名下分别有多少家门店？

```sql
SELECT
    m.ClientCode AS 经销商编码,
    m.ClientName AS 经销商,
    COUNT(DISTINCT m.StoreId) AS 门店数
FROM mka_memberses m
WHERE m.CustomerId = ?
  AND m.ClientCode IS NOT NULL
  AND m.StoreId IS NOT NULL
  AND m.StoreId > 0
GROUP BY m.ClientCode, m.ClientName
ORDER BY 门店数 DESC;
```

---

### Q-069 · 各经销商名下分别有多少注册会员？

**对应指标**: M-001 按渠道拆分（含经销商编码）

```sql
SELECT
    m.ClientCode AS 经销商编码,
    m.ClientName AS 经销商,
    COUNT(DISTINCT m.Id) AS 注册会员数
FROM mka_memberses m
WHERE m.CustomerId = ?
  AND m.ClientCode IS NOT NULL
GROUP BY m.ClientCode, m.ClientName
ORDER BY 注册会员数 DESC;
```

---

### Q-070 · 各经销商下属门店中，哪些门店至今没有任何会员注册？

**口径说明**: 反查 `mka_memberses` 中从未出现的 `StoreId`。需要有独立门店表作为基准；若无，则只能统计"有会员但为0"的情况，此处以扫码记录表中出现过但会员表中无记录的门店为口径。

```sql
-- 在扫码记录中出现过、但会员表中无任何会员归属的门店
SELECT DISTINCT
    sr.StoreId AS 门店ID,
    sr.StoreName AS 门店名称,
    sr.ClientName AS 所属经销商
FROM afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.StoreId IS NOT NULL
  AND sr.StoreId > 0
  AND sr.StoreId NOT IN (
      SELECT DISTINCT StoreId
      FROM mka_memberses
      WHERE CustomerId = ?
        AND StoreId IS NOT NULL
        AND StoreId > 0
  )
ORDER BY sr.ClientName, sr.StoreName;
```

---

### Q-071 · 各经销商下属门店的平均会员数？排名前 10 / 后 10 的门店？

```sql
-- 门店会员数排行（前10）
SELECT
    m.ClientName AS 经销商,
    m.StoreId AS 门店ID,
    m.StoreName AS 门店名称,
    COUNT(DISTINCT m.Id) AS 会员数
FROM mka_memberses m
WHERE m.CustomerId = ?
  AND m.StoreId IS NOT NULL
  AND m.StoreId > 0
GROUP BY m.ClientName, m.StoreId, m.StoreName
ORDER BY 会员数 DESC
LIMIT 10;

-- 后10（会员数最少的门店）
SELECT
    m.ClientName AS 经销商,
    m.StoreId AS 门店ID,
    m.StoreName AS 门店名称,
    COUNT(DISTINCT m.Id) AS 会员数
FROM mka_memberses m
WHERE m.CustomerId = ?
  AND m.StoreId IS NOT NULL
  AND m.StoreId > 0
GROUP BY m.ClientName, m.StoreId, m.StoreName
ORDER BY 会员数 ASC
LIMIT 10;

-- 各经销商下门店平均会员数
SELECT
    ClientName AS 经销商,
    COUNT(DISTINCT StoreId) AS 门店数,
    COUNT(DISTINCT Id) AS 总会员数,
    ROUND(COUNT(DISTINCT Id) / COUNT(DISTINCT StoreId), 1) AS 门店平均会员数
FROM mka_memberses
WHERE CustomerId = ?
  AND StoreId IS NOT NULL
  AND StoreId > 0
GROUP BY ClientName
ORDER BY 门店平均会员数 DESC;
```

---

### Q-072 · 近 90 天内有/无扫码行为的门店各有多少？

```sql
SELECT
    SUM(CASE WHEN last_scan.last_scan_time >= DATE_SUB(NOW(), INTERVAL 90 DAY) THEN 1 ELSE 0 END) AS 活跃门店数,
    SUM(CASE WHEN last_scan.last_scan_time < DATE_SUB(NOW(), INTERVAL 90 DAY) OR last_scan.last_scan_time IS NULL THEN 1 ELSE 0 END) AS 不活跃门店数,
    COUNT(*) AS 总门店数
FROM (
    SELECT DISTINCT StoreId
    FROM mka_memberses
    WHERE CustomerId = ?
      AND StoreId IS NOT NULL
      AND StoreId > 0
) all_stores
LEFT JOIN (
    SELECT StoreId, MAX(CreatedAt) AS last_scan_time
    FROM afe_scanqrcode_record
    WHERE CustomerId = ?
      AND StoreId IS NOT NULL
    GROUP BY StoreId
) last_scan ON last_scan.StoreId = all_stores.StoreId;
```

**扩展：列出各门店最近扫码时间及活跃状态**

```sql
SELECT
    m_store.StoreId AS 门店ID,
    m_store.StoreName AS 门店名称,
    m_store.ClientName AS 所属经销商,
    last_scan.last_scan_time AS 最近扫码时间,
    CASE
        WHEN last_scan.last_scan_time >= DATE_SUB(NOW(), INTERVAL 90 DAY) THEN '活跃'
        WHEN last_scan.last_scan_time IS NULL THEN '从未扫码'
        ELSE '不活跃'
    END AS 活跃状态
FROM (
    SELECT DISTINCT StoreId, StoreName, ClientName
    FROM mka_memberses
    WHERE CustomerId = ?
      AND StoreId IS NOT NULL
      AND StoreId > 0
) m_store
LEFT JOIN (
    SELECT StoreId, MAX(CreatedAt) AS last_scan_time
    FROM afe_scanqrcode_record
    WHERE CustomerId = ?
    GROUP BY StoreId
) last_scan ON last_scan.StoreId = m_store.StoreId
ORDER BY last_scan.last_scan_time DESC;
```

---

### Q-073 · 哪些门店存在会员归属变更记录？变更频次最高的门店是哪些？

```sql
SELECT
    COALESCE(
        JSON_UNQUOTE(JSON_EXTRACT(r.Content, CONCAT('$.Contents[', n.idx, '].NewChannelValueName'))),
        JSON_UNQUOTE(JSON_EXTRACT(r.Content, CONCAT('$.contents[', n.idx, '].newChannelValueName')))
    ) AS 迁入门店,
    COALESCE(
        JSON_UNQUOTE(JSON_EXTRACT(r.Content, CONCAT('$.Contents[', n.idx, '].OldChannelValueName'))),
        JSON_UNQUOTE(JSON_EXTRACT(r.Content, CONCAT('$.contents[', n.idx, '].oldChannelValueName')))
    ) AS 迁出门店,
    COUNT(*) AS 变更次数
FROM mka_member_ownership_record r
CROSS JOIN (
    SELECT 0 AS idx UNION SELECT 1 UNION SELECT 2 UNION SELECT 3
    UNION SELECT 4 UNION SELECT 5 UNION SELECT 6 UNION SELECT 7
    UNION SELECT 8 UNION SELECT 9
) n
WHERE r.CustomerId = ?
  AND r.Content IS NOT NULL
  AND r.Content != '[]'
  AND COALESCE(
        JSON_EXTRACT(r.Content, CONCAT('$.Contents[', n.idx, '].ChannelValueType')),
        JSON_EXTRACT(r.Content, CONCAT('$.contents[', n.idx, '].channelValueType'))
      ) = 3
  AND (JSON_EXTRACT(r.Content, CONCAT('$.Contents[', n.idx, ']')) IS NOT NULL
       OR JSON_EXTRACT(r.Content, CONCAT('$.contents[', n.idx, ']')) IS NOT NULL)
GROUP BY 迁入门店, 迁出门店
ORDER BY 变更次数 DESC
LIMIT 20;
```
---

### Q-075 · 各经销商下门店新增情况，哪个经销商新增门店数最多？

**口径说明**: 门店新增时间 = 该 StoreId 下最早一条会员注册时间（MIN(CreatedTime)），排除 StoreId 为空的会员。

```sql
-- 各经销商本月新增门店数排行
SELECT
    store_first.ClientName AS 经销商,
    COUNT(*) AS 本月新增门店数
FROM (
    SELECT
        StoreId,
        ClientName,
        MIN(CreatedTime) AS first_appear_time
    FROM mka_memberses
    WHERE CustomerId = ?
      AND StoreId IS NOT NULL
      AND StoreId > 0
    GROUP BY StoreId, ClientName
) store_first
WHERE store_first.first_appear_time >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND store_first.first_appear_time < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY store_first.ClientName
ORDER BY 本月新增门店数 DESC;
```

**扩展：查看各经销商下具体新增了哪些门店**

```sql
SELECT
    store_first.ClientName AS 经销商,
    store_first.StoreId AS 门店ID,
    m.StoreName AS 门店名称,
    store_first.first_appear_time AS 门店首次出现时间
FROM (
    SELECT
        StoreId,
        ClientName,
        MIN(CreatedTime) AS first_appear_time
    FROM mka_memberses
    WHERE CustomerId = ?
      AND StoreId IS NOT NULL
      AND StoreId > 0
    GROUP BY StoreId, ClientName
) store_first
INNER JOIN mka_memberses m
    ON m.StoreId = store_first.StoreId
    AND m.CustomerId = ?
    AND m.CreatedTime = store_first.first_appear_time
WHERE store_first.first_appear_time >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND store_first.first_appear_time < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
ORDER BY store_first.ClientName, store_first.first_appear_time;
```

**注意**: 若系统有独立门店配置表（如 `fms_store`），建议改用该表的 `CreatedAt` 字段，口径更准确。当前口径依赖会员注册行为，若某门店已存在但尚无会员注册则不会被统计。

---

## 六、防窜货类问题（F 系列）

---

### Q-F01 · 本月各经销商的窜货次数排行？

**对应指标**: C-005 窜出次数

```sql
SELECT
    sr.ClientId,
    sr.ClientName AS 经销商,
    sr.ClientProvinceName AS 经销商省份,
    COUNT(*) AS 窜出次数,
    COUNT(DISTINCT sr.GoodsId) AS 涉及产品数,
    COUNT(DISTINCT sr.Qrcode) AS 涉及码数
FROM afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.IsFleeing = 1
  AND sr.CreatedAt >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND sr.CreatedAt < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY sr.ClientId, sr.ClientName, sr.ClientProvinceName
ORDER BY 窜出次数 DESC;
```

---

### Q-F02 · 本月各门店扫码次数排行（含窜货标记）？

**对应指标**: C-001 + C-005 联合分析

```sql
SELECT
    sr.StoreId,
    sr.StoreName AS 门店,
    sr.ClientName AS 所属经销商,
    COUNT(*) AS 扫码总次数,
    SUM(sr.IsFleeing) AS 窜货次数,
    COUNT(DISTINCT sr.UserId) AS 扫码会员数,
    COUNT(DISTINCT sr.GoodsId) AS 动销产品数
FROM afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.CreatedAt >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND sr.CreatedAt < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY sr.StoreId, sr.StoreName, sr.ClientName
ORDER BY 扫码总次数 DESC;
```

---

### Q-F03 · 本月窜货扫码涉及哪些产品？各产品窜货次数是多少？

**对应指标**: S-002 异常查询次数（产品维度）

```sql
SELECT
    sr.GoodsId,
    sr.GoodsName AS 产品名称,
    COUNT(*) AS 窜货次数,
    COUNT(DISTINCT sr.Qrcode) AS 涉及码数,
    COUNT(DISTINCT sr.ClientId) AS 涉及经销商数
FROM afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.IsFleeing = 1
  AND sr.CreatedAt >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND sr.CreatedAt < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY sr.GoodsId, sr.GoodsName
ORDER BY 窜货次数 DESC;
```

---

### Q-F04 · 各门店的窜货发生情况？异店扫码记录最多的门店是哪些？

```sql
-- 方式一：基于 mka_member_different_store_record（异店扫码记录表）
SELECT
    r.StoreId AS 扫码门店ID,
    r.StoreName AS 扫码门店,
    COUNT(*) AS 异店扫码次数,
    COUNT(DISTINCT r.MemberId) AS 涉及会员数
FROM mka_member_different_store_record r
WHERE r.CustomerId = ?
GROUP BY r.StoreId, r.StoreName
ORDER BY 异店扫码次数 DESC
LIMIT 20;

-- 方式二：基于 afe_scanqrcode_record.IsFleeing（窜货标记）
SELECT
    sr.StoreId AS 门店ID,
    sr.StoreName AS 门店名称,
    sr.ClientName AS 所属经销商,
    COUNT(*) AS 窜货扫码次数,
    COUNT(DISTINCT sr.UserId) AS 涉及会员数
FROM afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.IsFleeing = 1
  AND sr.StoreId IS NOT NULL
GROUP BY sr.StoreId, sr.StoreName, sr.ClientName
ORDER BY 窜货扫码次数 DESC
LIMIT 20;
```

---

## 八、仓库出入调退类问题（W 系列）

> 数据源：微码数据库（veima_lgs）
> 经销商维度使用 `lgs_client*` 系列明细表，仓库维度使用 `lgs_*` 系列明细表
> 经销商主表 `lgs_clients`：ParentId=0 为经销商，ParentId>0 为分销商

### 表映射

| 业务 | 经销商层（Q-W01/W02 等） | 仓库层（Q-W03/W04 等） |
|------|-------------------------|------------------------|
| 入库 | `lgs_client_instoreorderdetails` | `lgs_instoredetails` |
| 出库 | `lgs_clientoutstoreorderdetails` | `lgs_outstoredetails` |
| 调拨 | `lgs_clientallocationdetails`（OutClient→Client） | `lgs_allocationdetails`（OutDepot→Depot） |
| 退库 | `lgs_clientexitstoreorderdetails` | `lgs_exitstoredetails` |
| 库存汇总 | `lgs_clientstock`（经销商库存，按月） | `lgs_depotstock`（仓库库存，按月） |

---

### Q-W01 · 各经销商本月入库、出库、调拨、退货数量汇总？

**行维度**：经销商、所属省份
**指标列**：入库数量、出库数量、调拨数量、退货数量

> 经销商 = `lgs_clients` WHERE `ParentId = 0`

```sql
SELECT
    t.ClientCode AS 经销商编码,
    t.ClientName AS 经销商,
    t.Province AS 所属省份,
    SUM(t.入库数量) AS 入库数量,
    SUM(t.出库数量) AS 出库数量,
    SUM(t.调拨数量) AS 调拨数量,
    SUM(t.退货数量) AS 退货数量
FROM (
    -- 入库
    SELECT c.ClientCode, c.ClientName, c.Province,
           SUM(d.FactNum) AS 入库数量, 0 AS 出库数量, 0 AS 调拨数量, 0 AS 退货数量
    FROM lgs_clients c
    INNER JOIN lgs_client_instoreorderdetails d
        ON d.ClientCode = c.ClientCode AND d.CustomerId = c.CustomerId
    WHERE c.CustomerId = ? AND c.ParentId = 0 AND d.IsDeleted = 0
      AND d.BillDate >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND d.BillDate < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
    GROUP BY c.ClientCode, c.ClientName, c.Province

    UNION ALL

    -- 出库
    SELECT c.ClientCode, c.ClientName, c.Province,
           0, SUM(d.FactNum), 0, 0
    FROM lgs_clients c
    INNER JOIN lgs_clientoutstoreorderdetails d
        ON d.ClientCode = c.ClientCode AND d.CustomerId = c.CustomerId
    WHERE c.CustomerId = ? AND c.ParentId = 0 AND d.IsDeleted = 0
      AND d.BillDate >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND d.BillDate < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
    GROUP BY c.ClientCode, c.ClientName, c.Province

    UNION ALL

    -- 调拨（经销商作为发货方）
    SELECT c.ClientCode, c.ClientName, c.Province,
           0, 0, SUM(d.FactNum), 0
    FROM lgs_clients c
    INNER JOIN lgs_clientallocationdetails d
        ON d.OutClientCode = c.ClientCode AND d.CustomerId = c.CustomerId
    WHERE c.CustomerId = ? AND c.ParentId = 0 AND d.IsDeleted = 0
      AND d.BillDate >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND d.BillDate < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
    GROUP BY c.ClientCode, c.ClientName, c.Province

    UNION ALL

    -- 退库
    SELECT c.ClientCode, c.ClientName, c.Province,
           0, 0, 0, SUM(d.FactNum)
    FROM lgs_clients c
    INNER JOIN lgs_clientexitstoreorderdetails d
        ON d.ClientCode = c.ClientCode AND d.CustomerId = c.CustomerId
    WHERE c.CustomerId = ? AND c.ParentId = 0 AND d.IsDeleted = 0
      AND d.BillDate >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND d.BillDate < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
    GROUP BY c.ClientCode, c.ClientName, c.Province
) t
GROUP BY t.ClientCode, t.ClientName, t.Province
ORDER BY 入库数量 DESC;
```

---

### Q-W02 · 各分销商本月入库、出库、调拨、退货数量汇总？

**行维度**：分销商、所属省份、上级经销商
**指标列**：入库数量、出库数量、调拨数量、退货数量

> 分销商 = `lgs_clients` WHERE `ParentId > 0`

```sql
SELECT
    t.ClientCode AS 分销商编码,
    t.ClientName AS 分销商,
    t.ParentName AS 上级经销商,
    t.Province AS 所属省份,
    SUM(t.入库数量) AS 入库数量,
    SUM(t.出库数量) AS 出库数量,
    SUM(t.调拨数量) AS 调拨数量,
    SUM(t.退货数量) AS 退货数量
FROM (
    -- 入库
    SELECT c.ClientCode, c.ClientName, par.ClientName AS ParentName, c.Province,
           SUM(d.FactNum) AS 入库数量, 0 AS 出库数量, 0 AS 调拨数量, 0 AS 退货数量
    FROM lgs_clients c
    LEFT JOIN lgs_clients par ON par.Id = c.ParentId AND par.CustomerId = c.CustomerId
    INNER JOIN lgs_client_instoreorderdetails d
        ON d.ClientCode = c.ClientCode AND d.CustomerId = c.CustomerId
    WHERE c.CustomerId = ? AND c.ParentId > 0 AND d.IsDeleted = 0
      AND d.BillDate >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND d.BillDate < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
    GROUP BY c.ClientCode, c.ClientName, par.ClientName, c.Province

    UNION ALL

    -- 出库
    SELECT c.ClientCode, c.ClientName, par.ClientName, c.Province,
           0, SUM(d.FactNum), 0, 0
    FROM lgs_clients c
    LEFT JOIN lgs_clients par ON par.Id = c.ParentId AND par.CustomerId = c.CustomerId
    INNER JOIN lgs_clientoutstoreorderdetails d
        ON d.ClientCode = c.ClientCode AND d.CustomerId = c.CustomerId
    WHERE c.CustomerId = ? AND c.ParentId > 0 AND d.IsDeleted = 0
      AND d.BillDate >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND d.BillDate < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
    GROUP BY c.ClientCode, c.ClientName, par.ClientName, c.Province

    UNION ALL

    -- 调拨（分销商作为发货方）
    SELECT c.ClientCode, c.ClientName, par.ClientName, c.Province,
           0, 0, SUM(d.FactNum), 0
    FROM lgs_clients c
    LEFT JOIN lgs_clients par ON par.Id = c.ParentId AND par.CustomerId = c.CustomerId
    INNER JOIN lgs_clientallocationdetails d
        ON d.OutClientCode = c.ClientCode AND d.CustomerId = c.CustomerId
    WHERE c.CustomerId = ? AND c.ParentId > 0 AND d.IsDeleted = 0
      AND d.BillDate >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND d.BillDate < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
    GROUP BY c.ClientCode, c.ClientName, par.ClientName, c.Province

    UNION ALL

    -- 退库
    SELECT c.ClientCode, c.ClientName, par.ClientName, c.Province,
           0, 0, 0, SUM(d.FactNum)
    FROM lgs_clients c
    LEFT JOIN lgs_clients par ON par.Id = c.ParentId AND par.CustomerId = c.CustomerId
    INNER JOIN lgs_clientexitstoreorderdetails d
        ON d.ClientCode = c.ClientCode AND d.CustomerId = c.CustomerId
    WHERE c.CustomerId = ? AND c.ParentId > 0 AND d.IsDeleted = 0
      AND d.BillDate >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND d.BillDate < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
    GROUP BY c.ClientCode, c.ClientName, par.ClientName, c.Province
) t
GROUP BY t.ClientCode, t.ClientName, t.ParentName, t.Province
ORDER BY 入库数量 DESC;
```

---

### Q-W03 · 本月各仓库的出库总量排行？

```sql
SELECT
    d.DepotCode AS 仓库编码,
    d.DepotName AS 仓库名称,
    SUM(d.FactNum) AS 出库总量,
    COUNT(DISTINCT d.GoodsCode) AS 涉及产品数,
    COUNT(DISTINCT d.ClientCode) AS 涉及经销商数
FROM lgs_outstoredetails d
WHERE d.CustomerId = ?
  AND d.IsDeleted = 0
  AND d.BillDate >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND d.BillDate < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY d.DepotCode, d.DepotName
ORDER BY 出库总量 DESC;
```

---

### Q-W04 · 本月各仓库的调拨次数和调拨数量？调拨方向如何？

```sql
SELECT
    d.OutDepotCode AS 发出仓库编码,
    d.OutDepotName AS 发出仓库,
    d.DepotCode AS 发往仓库编码,
    d.DepotName AS 发往仓库,
    COUNT(*) AS 调拨次数,
    SUM(d.FactNum) AS 调拨数量,
    COUNT(DISTINCT d.GoodsCode) AS 涉及产品数
FROM lgs_allocationdetails d
WHERE d.CustomerId = ?
  AND d.IsDeleted = 0
  AND d.BillDate >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND d.BillDate < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY d.OutDepotCode, d.OutDepotName, d.DepotCode, d.DepotName
ORDER BY 调拨数量 DESC;
```

---

### Q-W05 · 本月各经销商的退货次数和退货数量排行？

```sql
SELECT
    d.ClientCode AS 经销商编码,
    d.ClientName AS 经销商,
    c.Province AS 所属省份,
    COUNT(*) AS 退货次数,
    SUM(d.FactNum) AS 退货数量,
    COUNT(DISTINCT d.GoodsCode) AS 涉及产品数
FROM lgs_clientexitstoreorderdetails d
INNER JOIN lgs_clients c
    ON c.ClientCode = d.ClientCode AND c.CustomerId = d.CustomerId AND c.ParentId = 0
WHERE d.CustomerId = ?
  AND d.IsDeleted = 0
  AND d.BillDate >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND d.BillDate < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY d.ClientCode, d.ClientName, c.Province
ORDER BY 退货数量 DESC;
```

---

### Q-W06 · 各经销商的退货率排行？

```sql
SELECT
    out_data.ClientCode AS 经销商编码,
    out_data.ClientName AS 经销商,
    c.Province AS 所属省份,
    COALESCE(out_data.出库数量, 0) AS 出库数量,
    COALESCE(exit_data.退货数量, 0) AS 退货数量,
    ROUND(
        COALESCE(exit_data.退货数量, 0) / NULLIF(out_data.出库数量, 0) * 100, 2
    ) AS 退货率
FROM (
    SELECT d.ClientCode, d.ClientName, SUM(d.FactNum) AS 出库数量
    FROM lgs_clientoutstoreorderdetails d
    WHERE d.CustomerId = ? AND d.IsDeleted = 0
      AND d.BillDate >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND d.BillDate < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
    GROUP BY d.ClientCode, d.ClientName
) out_data
LEFT JOIN (
    SELECT d.ClientCode, SUM(d.FactNum) AS 退货数量
    FROM lgs_clientexitstoreorderdetails d
    WHERE d.CustomerId = ? AND d.IsDeleted = 0
      AND d.BillDate >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND d.BillDate < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
    GROUP BY d.ClientCode
) exit_data ON exit_data.ClientCode = out_data.ClientCode
INNER JOIN lgs_clients c
    ON c.ClientCode = out_data.ClientCode AND c.CustomerId = ? AND c.ParentId = 0
ORDER BY 退货率 DESC;
```

---

### Q-W07 · 哪些经销商超过 30 天没有出库记录（滞销预警）？

```sql
SELECT
    c.ClientCode AS 经销商编码,
    c.ClientName AS 经销商,
    c.Province AS 所属省份,
    MAX(d.BillDate) AS 最后出库时间,
    DATEDIFF(NOW(), MAX(d.BillDate)) AS 已停滞天数
FROM lgs_clients c
LEFT JOIN lgs_clientoutstoreorderdetails d
    ON d.ClientCode = c.ClientCode AND d.CustomerId = c.CustomerId AND d.IsDeleted = 0
WHERE c.CustomerId = ? AND c.ParentId = 0
GROUP BY c.ClientCode, c.ClientName, c.Province
HAVING 最后出库时间 IS NULL OR 最后出库时间 < DATE_SUB(NOW(), INTERVAL 30 DAY)
ORDER BY 已停滞天数 DESC;
```

---

### Q-W08 · 哪些经销商本月库存净增量最高？

```sql
SELECT
    s.ClientCode AS 经销商编码,
    s.ClientName AS 经销商,
    s.MonthInStoreNum AS 本月入库,
    s.MonthOutStoreNum AS 本月出库,
    s.MonthExitOutStoreNum AS 本月退库,
    (s.MonthInStoreNum - s.MonthOutStoreNum - s.MonthExitOutStoreNum) AS 净增量
FROM lgs_clientstock s
INNER JOIN lgs_clients c
    ON c.ClientCode = s.ClientCode AND c.CustomerId = s.CustomerId AND c.ParentId = 0
WHERE s.CustomerId = ?
  AND s.YeahMonth = DATE_FORMAT(NOW(), '%Y%m')
ORDER BY 净增量 DESC;
```

---

### Q-W09 · 各省份经销商的出库总量分布？

```sql
SELECT
    c.Province AS 省份,
    COUNT(DISTINCT d.ClientCode) AS 经销商数,
    SUM(d.FactNum) AS 出库总量,
    COUNT(DISTINCT d.GoodsCode) AS 涉及产品数
FROM lgs_clientoutstoreorderdetails d
INNER JOIN lgs_clients c
    ON c.ClientCode = d.ClientCode AND c.CustomerId = d.CustomerId AND c.ParentId = 0
WHERE d.CustomerId = ?
  AND d.IsDeleted = 0
  AND d.BillDate >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND d.BillDate < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
  AND c.Province IS NOT NULL
GROUP BY c.Province
ORDER BY 出库总量 DESC;
```

---

### Q-W10 · 某经销商下各分销商的出库占比？

```sql
SELECT
    c.ClientCode AS 分销商编码,
    c.ClientName AS 分销商,
    COALESCE(od.出库数量, 0) AS 出库数量,
    ROUND(
        COALESCE(od.出库数量, 0) / NULLIF(total.total_qty, 0) * 100, 2
    ) AS 出库占比
FROM lgs_clients c
CROSS JOIN (
    SELECT SUM(d.FactNum) AS total_qty
    FROM lgs_clientoutstoreorderdetails d
    INNER JOIN lgs_clients pc
        ON pc.ClientCode = d.ClientCode AND pc.CustomerId = d.CustomerId
    WHERE d.CustomerId = ?
      AND (d.ClientCode = ? OR pc.ParentId = (SELECT Id FROM lgs_clients WHERE ClientCode = ? AND CustomerId = ?))
      AND d.IsDeleted = 0
      AND d.BillDate >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND d.BillDate < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
) total
LEFT JOIN (
    SELECT d.ClientCode, SUM(d.FactNum) AS 出库数量
    FROM lgs_clientoutstoreorderdetails d
    WHERE d.CustomerId = ? AND d.IsDeleted = 0
      AND d.BillDate >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND d.BillDate < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
    GROUP BY d.ClientCode
) od ON od.ClientCode = c.ClientCode
WHERE c.CustomerId = ?
  AND c.ParentId = (SELECT Id FROM lgs_clients WHERE ClientCode = ? AND CustomerId = ?)
ORDER BY 出库数量 DESC;
```

---

## 九、产品库存类问题（P 系列）

> 数据源：`lgs_clientstock`（经销商月度库存汇总表）
> `YeahMonth` 格式为 `YYYYMM`，如 `202605`

---

### Q-P01 · 当前各产品的库存数量是多少？库存最多/最少的产品 TOP10？

```sql
-- 库存最多 TOP10
SELECT
    s.GoodsCode AS 产品编码,
    s.GoodsName AS 产品名称,
    s.GoodsClassCode AS 产品分类编码,
    s.GoodsClassName AS 产品分类,
    SUM(s.MonthEndStock) AS 库存总量
FROM lgs_clientstock s
WHERE s.CustomerId = ?
  AND s.YeahMonth = DATE_FORMAT(NOW(), '%Y%m')
GROUP BY s.GoodsCode, s.GoodsName, s.GoodsClassCode, s.GoodsClassName
ORDER BY 库存总量 DESC
LIMIT 10;

-- 库存最少 TOP10（有库存的）
SELECT
    s.GoodsCode AS 产品编码,
    s.GoodsName AS 产品名称,
    SUM(s.MonthEndStock) AS 库存总量
FROM lgs_clientstock s
WHERE s.CustomerId = ?
  AND s.YeahMonth = DATE_FORMAT(NOW(), '%Y%m')
  AND s.MonthEndStock > 0
GROUP BY s.GoodsCode, s.GoodsName
ORDER BY 库存总量 ASC
LIMIT 10;
```

---

### Q-P02 · 各经销商名下各产品的当前库存数量？

**行维度**：经销商、产品
**指标列**：当前库存数量

```sql
SELECT
    s.ClientCode AS 经销商编码,
    s.ClientName AS 经销商,
    s.GoodsCode AS 产品编码,
    s.GoodsName AS 产品名称,
    s.StartStock AS 期初库存,
    s.MonthInStoreNum AS 本月入库,
    s.MonthOutStoreNum AS 本月出库,
    s.MonthExitOutStoreNum AS 本月退库,
    s.MonthAllocationInStoreNum AS 本月调入,
    s.MonthAllocationOutStoreNum AS 本月调出,
    s.MonthEndStock AS 期末库存
FROM lgs_clientstock s
WHERE s.CustomerId = ?
  AND s.YeahMonth = DATE_FORMAT(NOW(), '%Y%m')
ORDER BY s.ClientName, s.MonthEndStock DESC;
```

---

### Q-P03 · 各产品本月入库、出库、调拨、退货数量汇总？

**行维度**：产品名称、产品编码
**指标列**：入库数量、出库数量、调拨数量、退货数量、期末库存

```sql
SELECT
    s.GoodsCode AS 产品编码,
    s.GoodsName AS 产品名称,
    s.GoodsClassCode AS 产品分类编码,
    s.GoodsClassName AS 产品分类,
    SUM(s.MonthInStoreNum) AS 入库数量,
    SUM(s.MonthOutStoreNum) AS 出库数量,
    SUM(s.MonthAllocationOutStoreNum) AS 调出数量,
    SUM(s.MonthAllocationInStoreNum) AS 调入数量,
    SUM(s.MonthExitOutStoreNum) AS 退库数量,
    SUM(s.MonthEndStock) AS 期末库存
FROM lgs_clientstock s
WHERE s.CustomerId = ?
  AND s.YeahMonth = DATE_FORMAT(NOW(), '%Y%m')
GROUP BY s.GoodsCode, s.GoodsName, s.GoodsClassCode, s.GoodsClassName
ORDER BY 入库数量 DESC;
```

---

### Q-P04 · 哪些产品库存低于安全库存预警线？

> 安全库存阈值通过参数 `?` 传入

```sql
SELECT
    s.GoodsCode AS 产品编码,
    s.GoodsName AS 产品名称,
    s.ClientCode AS 经销商编码,
    s.ClientName AS 经销商,
    s.MonthEndStock AS 当前库存,
    ? AS 安全库存线,
    (? - s.MonthEndStock) AS 缺口数量
FROM lgs_clientstock s
WHERE s.CustomerId = ?
  AND s.YeahMonth = DATE_FORMAT(NOW(), '%Y%m')
  AND s.MonthEndStock < ?
ORDER BY 缺口数量 DESC;
```

---

### Q-P05 · 某产品在各经销商处的库存分布情况？

```sql
SELECT
    s.ClientCode AS 经销商编码,
    s.ClientName AS 经销商,
    c.Province AS 所属省份,
    s.StartStock AS 期初库存,
    s.MonthInStoreNum AS 本月入库,
    s.MonthOutStoreNum AS 本月出库,
    s.MonthEndStock AS 期末库存,
    ROUND(
        s.MonthEndStock / NULLIF(SUM(s.MonthEndStock) OVER(), 0) * 100, 2
    ) AS 库存占比
FROM lgs_clientstock s
INNER JOIN lgs_clients c
    ON c.ClientCode = s.ClientCode AND c.CustomerId = s.CustomerId AND c.ParentId = 0
WHERE s.CustomerId = ?
  AND s.YeahMonth = DATE_FORMAT(NOW(), '%Y%m')
  AND s.GoodsCode = ?
ORDER BY s.MonthEndStock DESC;
```

---

### Q-P06 · 各产品的库存周转率排行？

> 周转率 = 出库数量 / 平均库存；平均库存 = (期初 + 期末) / 2

```sql
SELECT
    s.GoodsCode AS 产品编码,
    s.GoodsName AS 产品名称,
    s.GoodsClassCode AS 产品分类,
    SUM(s.MonthOutStoreNum) AS 出库总量,
    ROUND((SUM(s.StartStock) + SUM(s.MonthEndStock)) / 2, 1) AS 平均库存,
    ROUND(
        SUM(s.MonthOutStoreNum) / NULLIF((SUM(s.StartStock) + SUM(s.MonthEndStock)) / 2, 0), 4
    ) AS 库存周转率
FROM lgs_clientstock s
WHERE s.CustomerId = ?
  AND s.YeahMonth = DATE_FORMAT(NOW(), '%Y%m')
GROUP BY s.GoodsCode, s.GoodsName, s.GoodsClassCode
ORDER BY 库存周转率 DESC;
```

---

### Q-P07 · 近 3 个月各产品的库存变化趋势（按月）？

```sql
SELECT
    s.YeahMonth AS 月份,
    s.GoodsCode AS 产品编码,
    s.GoodsName AS 产品名称,
    SUM(s.StartStock) AS 期初库存,
    SUM(s.MonthInStoreNum) AS 入库数量,
    SUM(s.MonthOutStoreNum) AS 出库数量,
    SUM(s.MonthEndStock) AS 期末库存
FROM lgs_clientstock s
WHERE s.CustomerId = ?
  AND s.YeahMonth >= DATE_FORMAT(DATE_SUB(NOW(), INTERVAL 3 MONTH), '%Y%m')
GROUP BY s.YeahMonth, s.GoodsCode, s.GoodsName
ORDER BY s.GoodsCode, s.YeahMonth;
```

---

## 十、防伪码查询类问题（S 系列）

> 数据源：`lgs_fakeqrecs`（防伪码查询明细表，每次查询一条记录）
> 枚举说明：
> - `FQryStatus`：1=未窜货，2=窜货，3=未知
> - `QueryStatus`：1=首次，2=多次，3=冻结，4=错误查询，6=未激活

---

### Q-S01 · 本月各产品的防伪码查询次数排行？

**行维度**：产品名称、产品编码
**指标列**：查询总次数、查询人次

```sql
SELECT
    q.FGoodsCode AS 产品编码,
    q.FGoodsName AS 产品名称,
    COUNT(*) AS 查询总次数,
    COUNT(DISTINCT q.FantiFakeBar) AS 被查询码数,
    COUNT(DISTINCT q.FClientCode) AS 涉及经销商数
FROM lgs_fakeqrecs q
WHERE q.CustomerId = ?
  AND q.FSystime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND q.FSystime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY q.FGoodsCode, q.FGoodsName
ORDER BY 查询总次数 DESC;
```

---

### Q-S02 · 本月各经销商的防伪码查询次数汇总？

**行维度**：经销商、所属省份
**指标列**：查询总次数、涉及产品数、查询人次

```sql
SELECT
    q.FClientCode AS 经销商编码,
    q.FClientName AS 经销商,
    c.Province AS 所属省份,
    COUNT(*) AS 查询总次数,
    COUNT(DISTINCT q.FantiFakeBar) AS 被查询码数,
    COUNT(DISTINCT q.FGoodsCode) AS 涉及产品数
FROM lgs_fakeqrecs q
LEFT JOIN lgs_clients c
    ON c.ClientCode = q.FClientCode AND c.CustomerId = q.CustomerId AND c.ParentId = 0
WHERE q.CustomerId = ?
  AND q.FSystime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND q.FSystime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY q.FClientCode, q.FClientName, c.Province
ORDER BY 查询总次数 DESC;
```

---

### Q-S03 · 本月超次查询的防伪码有多少？涉及哪些产品和经销商？

**说明**：超次查询 = 同一防伪码被查询次数超过系统设定阈值
> 超次 = `QueryStatus = 2`（多次查询）

```sql
-- 汇总统计
SELECT
    COUNT(DISTINCT q.FantiFakeBar) AS 超次查询码数,
    COUNT(*) AS 超次查询总次数,
    COUNT(DISTINCT q.FGoodsCode) AS 涉及产品数,
    COUNT(DISTINCT q.FClientCode) AS 涉及经销商数
FROM lgs_fakeqrecs q
WHERE q.CustomerId = ?
  AND q.QueryStatus = 2
  AND q.FSystime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND q.FSystime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH);

-- 按产品分布
SELECT
    q.FGoodsCode AS 产品编码,
    q.FGoodsName AS 产品名称,
    COUNT(DISTINCT q.FantiFakeBar) AS 超次码数,
    COUNT(*) AS 超次查询次数
FROM lgs_fakeqrecs q
WHERE q.CustomerId = ?
  AND q.QueryStatus = 2
  AND q.FSystime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND q.FSystime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY q.FGoodsCode, q.FGoodsName
ORDER BY 超次码数 DESC;

-- 按经销商分布
SELECT
    q.FClientCode AS 经销商编码,
    q.FClientName AS 经销商,
    COUNT(DISTINCT q.FantiFakeBar) AS 超次码数,
    COUNT(*) AS 超次查询次数
FROM lgs_fakeqrecs q
WHERE q.CustomerId = ?
  AND q.QueryStatus = 2
  AND q.FSystime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND q.FSystime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
GROUP BY q.FClientCode, q.FClientName
ORDER BY 超次码数 DESC;
```

---

### Q-S04 · 本月异常查询记录有多少？异常类型分布如何？

**说明**：异常查询包括超次、异地、重复等异常标记
> 异常类型：`QueryStatus`（3=冻结, 4=错误查询, 6=未激活）+ `FQryStatus`（2=窜货）+ `IsSuspicious`（1=可疑）

```sql
SELECT
    CASE
        WHEN q.QueryStatus = 3 THEN '冻结'
        WHEN q.QueryStatus = 4 THEN '错误查询'
        WHEN q.FQryStatus = 2 THEN '窜货'
        WHEN q.IsSuspicious = 1 THEN '可疑查询'
        WHEN q.QueryStatus = 6 THEN '未激活'
        ELSE CONCAT('其他-', IFNULL(q.QueryStatus, 0))
    END AS 异常类型,
    COUNT(*) AS 查询次数,
    COUNT(DISTINCT q.FantiFakeBar) AS 涉及码数,
    COUNT(DISTINCT q.FGoodsCode) AS 涉及产品数,
    COUNT(DISTINCT q.FClientCode) AS 涉及经销商数
FROM lgs_fakeqrecs q
WHERE q.CustomerId = ?
  AND q.FSystime >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND q.FSystime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
  AND (q.QueryStatus IN (3, 4, 6) OR q.FQryStatus = 2 OR q.IsSuspicious = 1)
GROUP BY
    CASE
        WHEN q.QueryStatus = 3 THEN '冻结'
        WHEN q.QueryStatus = 4 THEN '错误查询'
        WHEN q.FQryStatus = 2 THEN '窜货'
        WHEN q.IsSuspicious = 1 THEN '可疑查询'
        WHEN q.QueryStatus = 6 THEN '未激活'
        ELSE CONCAT('其他-', IFNULL(q.QueryStatus, 0))
    END
ORDER BY 查询次数 DESC;
```

---

### Q-S05 · 当前处于冻结状态的防伪码有多少？按产品/经销商分布如何？

> 冻结 = `QueryStatus = 3`

```sql
-- 汇总统计
SELECT
    COUNT(DISTINCT q.FantiFakeBar) AS 冻结码数,
    COUNT(*) AS 冻结查询总次数,
    COUNT(DISTINCT q.FGoodsCode) AS 涉及产品数,
    COUNT(DISTINCT q.FClientCode) AS 涉及经销商数
FROM lgs_fakeqrecs q
WHERE q.CustomerId = ?
  AND q.QueryStatus = 3;

-- 按产品分布
SELECT
    q.FGoodsCode AS 产品编码,
    q.FGoodsName AS 产品名称,
    COUNT(DISTINCT q.FantiFakeBar) AS 冻结码数,
    COUNT(*) AS 冻结查询次数
FROM lgs_fakeqrecs q
WHERE q.CustomerId = ?
  AND q.QueryStatus = 3
GROUP BY q.FGoodsCode, q.FGoodsName
ORDER BY 冻结码数 DESC;

-- 按经销商分布
SELECT
    q.FClientCode AS 经销商编码,
    q.FClientName AS 经销商,
    COUNT(DISTINCT q.FantiFakeBar) AS 冻结码数,
    COUNT(*) AS 冻结查询次数
FROM lgs_fakeqrecs q
WHERE q.CustomerId = ?
  AND q.QueryStatus = 3
  AND q.FClientCode IS NOT NULL
GROUP BY q.FClientCode, q.FClientName
ORDER BY 冻结码数 DESC;
```

---

### Q-S06 · 近 6 个月每月防伪码查询总次数趋势？

```sql
SELECT
    DATE_FORMAT(q.FSystime, '%Y-%m') AS 月份,
    COUNT(*) AS 查询总次数,
    COUNT(DISTINCT q.FantiFakeBar) AS 被查询码数,
    COUNT(DISTINCT q.FClientCode) AS 活跃经销商数,
    COUNT(DISTINCT q.FGoodsCode) AS 涉及产品数,
    SUM(CASE WHEN q.FQryStatus = 1 THEN 1 ELSE 0 END) AS 未窜货次数,
    SUM(CASE WHEN q.FQryStatus = 2 THEN 1 ELSE 0 END) AS 窜货次数
FROM lgs_fakeqrecs q
WHERE q.CustomerId = ?
  AND q.FSystime >= DATE_FORMAT(DATE_SUB(NOW(), INTERVAL 6 MONTH), '%Y-%m-01')
GROUP BY DATE_FORMAT(q.FSystime, '%Y-%m')
ORDER BY 月份;
```

---

## 十一、术语说明

### 门店动销的定义

系统中存在多种行为均可归入"门店动销"，按渠道层级区分如下：

| 层级 | 动销定义 | 典型行为 |
|------|----------|----------|
| **经/分销商动销** | 经销商或分销商的出库行为 | 码包出库（`afe_code_package_detail.Status >= 2`） |
| **门店动销** | 下游端（门店/会员）的扫码行为，均计入门店动销 | 门店返码售出、门店积分、门店抽奖、会员参与抽奖（归属门店）、会员参与积分（归属门店） |

**门店动销行为来源表对照：**

| 行为类型 | 数据来源表 | 过滤条件 |
|----------|-----------|----------|
| 门店返码售出（扫码行为） | `afe_scanqrcode_record` | `StoreId IS NOT NULL` |
| 门店积分 | `mka_integraldetails` | `PointType = 0` |
| 门店抽奖（渠道活动） | `afe_activity_record` JOIN `afe_activity` | `SuitableTarget = 'Store'`，排除 `IsRebate = 1` |
| 会员积分（归属门店） | `mka_integraldetails` | `PointType = 0`，按 `StoreId` 归属 |
| 会员抽奖（归属门店） | `afe_activity_record` JOIN `afe_activity` | `SuitableTarget = 'Customer'`，排除 `IsRebate = 1`，按 `StoreId` 归属 |

**⚠️ 重要：** Q-026～Q-030 仅统计积分行为（`mka_integraldetails`），不代表完整门店动销。若业务问题是"门店动销情况"，需明确用户关注的是哪类行为，或使用下方完整口径。

**门店动销完整口径 SQL（本月，门店维度汇总）：**

```sql
-- 合并积分行为 + 扫码行为，按门店汇总
SELECT
    store_data.StoreId AS 门店ID,
    store_data.StoreName AS 门店名称,
    store_data.ClientName AS 所属经销商,
    SUM(store_data.动销次数) AS 总动销次数,
    COUNT(DISTINCT store_data.UserId) AS 参与会员数
FROM (
    -- 积分行为
    SELECT StoreId, StoreName, ClientName, UserId, COUNT(*) AS 动销次数
    FROM mka_integraldetails
    WHERE CustomerId = ?
      AND PointType = 0
      AND IsDeleted = 0
      AND CreatedTime >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND CreatedTime < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
      AND StoreId IS NOT NULL
    GROUP BY StoreId, StoreName, ClientName, UserId
    UNION ALL
    -- 扫码行为（返码售出）
    SELECT StoreId, StoreName, ClientName, UserId, COUNT(*) AS 动销次数
    FROM afe_scanqrcode_record
    WHERE CustomerId = ?
      AND CreatedAt >= DATE_FORMAT(NOW(), '%Y-%m-01')
      AND CreatedAt < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
      AND StoreId IS NOT NULL
      AND StoreId > 0
    GROUP BY StoreId, StoreName, ClientName, UserId
) store_data
GROUP BY store_data.StoreId, store_data.StoreName, store_data.ClientName
ORDER BY 总动销次数 DESC;
```

**说明：**
- 会员在某门店参与积分或抽奖，该行为归属于该门店，计入该门店的动销。
- 经/分销商动销与门店动销是两个独立维度，统计时需明确口径。
- 如需加入抽奖行为，可在 UNION ALL 中追加 `afe_activity_record` 的查询段。
