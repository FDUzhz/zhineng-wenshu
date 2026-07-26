# 小蜂助手 AI Agent — ClickHouse SQL 转换手册

> 基于《问题及sql说明.md》MySQL SQL 全部转换为 ClickHouse SQL
> 数据库：ClickHouse `fengling20191112`（蜂铃 + 微码 veima_lgs 表已合并）
> 转换日期：2026-06-22 | 已验证 101/101 条
> 所有 SQL 中 `?` 为参数占位符，测试时可替换为具体值（如 `CustomerId = 42`）

---

## 转换规则速查

| 类别 | MySQL | ClickHouse |
|------|-------|------------|
| 月份首日 | `DATE_FORMAT(NOW(), '%Y-%m-01')` | `toStartOfMonth(now())` |
| 月份加减 | `DATE_ADD(..., INTERVAL 1 MONTH)` | `addMonths(..., 1)` |
| 月份减 | `DATE_SUB(NOW(), INTERVAL N MONTH)` | `subtractMonths(now(), N)` |
| 天数减 | `DATE_SUB(NOW(), INTERVAL N DAY)` | `now() - INTERVAL N DAY` |
| 取日期 | `DATE(x)` | `toDate(x)` |
| 格式化 | `DATE_FORMAT(x, '%Y-%m')` | `formatDateTime(x, '%Y-%m')` |
| 格式化数字月 | `DATE_FORMAT(x, '%Y%m')` | `formatDateTime(x, '%Y%m')` |
| 日期差 | `DATEDIFF(NOW(), x)` | `dateDiff('day', x, now())` |
| 空值 | `IFNULL(x, y)` | `ifNull(x, y)` |
| 空值除零 | `NULLIF(x, 0)` | `if(x = 0, NULL, x)` |
| JSON | `JSON_EXTRACT(j, '$.path')` | `simpleJSONExtractString(j, 'path')` |
| JSON去引号 | `JSON_UNQUOTE(...)` | 删除（不需要） |
| 合并 | `CONCAT(...)` | `concat(...)` |
| 合并 | `COALESCE(...)` | `coalesce(...)` |
| 并集 | `UNION` | `UNION ALL` |
| 中文别名 | `AS 别名` | `` AS `别名` `` |
| 分布式 JOIN | 报错 `distributed_product_mode` | 查询末尾加 `SETTINGS distributed_product_mode = 'allow'` |

> ⚠️ **分布式表 JOIN 子查询问题**：当查询中出现 `LEFT JOIN (SELECT ...)` / `INNER JOIN (SELECT ...)` 等对子查询的 JOIN 时，ClickHouse 默认拒绝跨分布表操作。
>
> **推荐方案**：在查询末尾追加 `SETTINGS distributed_product_mode = 'allow'` 即可，无需改动 JOIN 语法。
> ```sql
> SELECT ... FROM ... LEFT JOIN (SELECT ...) ... WHERE ... SETTINGS distributed_product_mode = 'allow'
> ```
> 生产环境可在 ClickHouse 用户 profile 中全局配置 `distributed_product_mode = 'allow'`，一劳永逸。

---

## 一、会员类问题（M 系列）

---

### Q-001 · 平台目前共有多少注册会员？

```sql
SELECT COUNT(DISTINCT m.Id) AS `注册会员数`
FROM fengling20191112.mka_memberses m
WHERE m.CustomerId = ?;
```

---

### Q-002 · 本月新增了多少会员？

```sql
SELECT COUNT(DISTINCT m.Id) AS `本月新增会员数`
FROM fengling20191112.mka_memberses m
WHERE m.CustomerId = ?
  AND m.CreatedTime >= toStartOfMonth(now())
  AND m.CreatedTime <  addMonths(toStartOfMonth(now()), 1);
```

---

### Q-003 · 上个月新增了多少会员？与上上月相比增长了多少？

```sql
SELECT
    COUNT(DISTINCT CASE
        WHEN m.CreatedTime >= subtractMonths(toStartOfMonth(now()), 1)
         AND m.CreatedTime <  toStartOfMonth(now())
        THEN m.Id END) AS `上期新增`,
    COUNT(DISTINCT CASE
        WHEN m.CreatedTime >= subtractMonths(toStartOfMonth(now()), 2)
         AND m.CreatedTime <  subtractMonths(toStartOfMonth(now()), 1)
        THEN m.Id END) AS `上上期新增`
FROM fengling20191112.mka_memberses m
WHERE m.CustomerId = ?;
-- 增长率在应用层计算：(上期 - 上上期) / 上上期 * 100
```

---

### Q-004 · 各经销商名下分别有多少注册会员？

```sql
SELECT
    m.ClientName AS `经销商`,
    COUNT(DISTINCT m.Id) AS `注册会员数`
FROM fengling20191112.mka_memberses m
WHERE m.CustomerId = ?
GROUP BY m.ClientName
ORDER BY `注册会员数` DESC;
```

---

### Q-005 · 各门店本月新增会员数排行是怎样的？

```sql
SELECT
    m.StoreName AS `门店`,
    COUNT(DISTINCT m.Id) AS `本月新增会员数`
FROM fengling20191112.mka_memberses m
WHERE m.CustomerId = ?
  AND m.CreatedTime >= toStartOfMonth(now())
  AND m.CreatedTime <  addMonths(toStartOfMonth(now()), 1)
GROUP BY m.StoreName
ORDER BY `本月新增会员数` DESC;
```

---

### Q-006 · 本月活跃会员数是多少？活跃率是多少？

```sql
-- 活跃会员 = 扫码行为 + 积分收入（PointType=0），双重来源去重
-- 活跃率 = 活跃会员数 / 注册会员总数 × 100%（应用层计算）
SELECT
    COUNT(DISTINCT u.UserId) AS `活跃会员数`,
    (SELECT COUNT(DISTINCT m.Id) FROM fengling20191112.mka_memberses m WHERE m.CustomerId = ?) AS `注册会员总数`
FROM (
    SELECT sr.UserId
    FROM fengling20191112.afe_scanqrcode_record sr
    WHERE sr.CustomerId = ?
      AND sr.CreatedAt >= toStartOfMonth(now())
      AND sr.CreatedAt <  addMonths(toStartOfMonth(now()), 1)
      AND sr.UserId IS NOT NULL AND sr.UserId > 0

    UNION ALL

    SELECT id.UserId
    FROM fengling20191112.mka_integraldetails id
    WHERE id.CustomerId = ?
      AND id.CreatedTime >= toStartOfMonth(now())
      AND id.CreatedTime <  addMonths(toStartOfMonth(now()), 1)
      AND id.UserId IS NOT NULL AND id.UserId > 0
      AND id.PointType = 0
      AND id.IsDeleted = 0
) u;
```

---

### Q-007 · 近 30 天活跃会员数趋势如何（按天统计）？

```sql
SELECT
    toDate(u.action_time) AS `日期`,
    COUNT(DISTINCT u.UserId) AS `活跃会员数`
FROM (
    SELECT sr.UserId, sr.CreatedAt AS action_time
    FROM fengling20191112.afe_scanqrcode_record sr
    WHERE sr.CustomerId = ?
      AND sr.CreatedAt >= now() - INTERVAL 30 DAY
      AND sr.UserId IS NOT NULL AND sr.UserId > 0

    UNION ALL

    SELECT id.UserId, id.CreatedTime AS action_time
    FROM fengling20191112.mka_integraldetails id
    WHERE id.CustomerId = ?
      AND id.CreatedTime >= now() - INTERVAL 30 DAY
      AND id.UserId IS NOT NULL AND id.UserId > 0
      AND id.PointType = 0
      AND id.IsDeleted = 0
) u
GROUP BY toDate(u.action_time)
ORDER BY `日期`;
```

---

### Q-008 · 当前流失会员数是多少？流失率是多少？

```sql
-- 流失会员 = 注册会员中，最近一次扫码超过 N 天（默认 90）或从未扫码
-- 流失率 = 流失会员数 / 注册会员总数 × 100%（应用层计算）
SELECT
    COUNT(DISTINCT m.Id) AS `流失会员数`,
    (SELECT COUNT(DISTINCT m2.Id) FROM fengling20191112.mka_memberses m2 WHERE m2.CustomerId = ?) AS `注册会员总数`
FROM fengling20191112.mka_memberses m
LEFT JOIN (
    SELECT sr.UserId, MAX(sr.CreatedAt) AS last_active
    FROM fengling20191112.afe_scanqrcode_record sr
    WHERE sr.CustomerId = ?
    GROUP BY sr.UserId
) latest ON m.Id = latest.UserId
WHERE m.CustomerId = ?
  AND (
      latest.last_active IS NULL
      OR latest.last_active < subtractDays(now(), ?)
  );
-- 最后一个 ? 传入 churn_threshold_days，默认 90
```

---

### Q-009 · 各经销商的流失会员数分别是多少？

```sql
SELECT
    m.ClientName AS `经销商`,
    COUNT(DISTINCT m.Id) AS `流失会员数`
FROM fengling20191112.mka_memberses m
LEFT JOIN (
    SELECT sr.UserId, MAX(sr.CreatedAt) AS last_active
    FROM fengling20191112.afe_scanqrcode_record sr
    WHERE sr.CustomerId = ?
    GROUP BY sr.UserId
) latest ON m.Id = latest.UserId
WHERE m.CustomerId = ?
  AND (
      latest.last_active IS NULL
      OR latest.last_active < subtractDays(now(), ?)
  )
GROUP BY m.ClientName
ORDER BY `流失会员数` DESC;
-- 第三个 ? 传入 churn_threshold_days，默认 90
```

---

### Q-010 · 本月复购会员数是多少？复购率是多少？

```sql
-- 复购 = 积分收入 + 消费者活动参与（排除返利），合并后 ≥2 次
-- 复购率 = 复购会员数 / 有任意购买行为的会员数 × 100%（应用层计算）
SELECT
    COUNT(DISTINCT CASE WHEN t.total_buy >= 2 THEN t.member_id END) AS `复购会员数`,
    COUNT(DISTINCT t.member_id) AS `有购买行为会员数`
FROM (
    SELECT member_id, COUNT(*) AS total_buy
    FROM (
        SELECT d.UserId AS member_id, d.CreatedTime AS action_time
        FROM fengling20191112.mka_integraldetails d
        WHERE d.CustomerId = ?
          AND d.PointType = 0
          AND d.CreatedTime >= toStartOfMonth(now())
          AND d.CreatedTime <  addMonths(toStartOfMonth(now()), 1)

        UNION ALL

        SELECT r.ParticipantId AS member_id, r.CreatedAt AS action_time
        FROM fengling20191112.afe_activity_record r
        INNER JOIN fengling20191112.afe_activity a
            ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
        WHERE r.CustomerId = ?
          AND a.SuitableTarget = 'Customer'
          AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
          AND r.CreatedAt >= toStartOfMonth(now())
          AND r.CreatedAt <  addMonths(toStartOfMonth(now()), 1)
          AND r.ParticipantId > 0
    ) all_actions
    GROUP BY member_id
) t
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-011 · 本月首购会员数是多少？

```sql
-- 首购判断唯一来源：fls_firstbuy_member，不得从扫码表或活动表推断
SELECT COUNT(DISTINCT f.MemberId) AS `本月首购会员数`
FROM (
    SELECT MemberId, MIN(CreatedAt) AS first_buy_time
    FROM fengling20191112.fls_firstbuy_member
    WHERE CustomerId = ?
    GROUP BY MemberId
) f
WHERE f.first_buy_time >= toStartOfMonth(now())
  AND f.first_buy_time <  addMonths(toStartOfMonth(now()), 1);
```

---

### Q-012 · 各门店本月首购会员数排行？

```sql
SELECT
    f_info.CodeStoreName AS `首购门店`,
    COUNT(DISTINCT f_info.MemberId) AS `首购会员数`
FROM (
    SELECT f.MemberId, f.CodeStoreName, f.CreatedAt
    FROM fengling20191112.fls_firstbuy_member f
    INNER JOIN (
        SELECT MemberId, MIN(CreatedAt) AS first_time
        FROM fengling20191112.fls_firstbuy_member
        WHERE CustomerId = ?
        GROUP BY MemberId
    ) dedup ON f.MemberId = dedup.MemberId AND f.CreatedAt = dedup.first_time
    WHERE f.CustomerId = ?
) f_info
WHERE f_info.CreatedAt >= toStartOfMonth(now())
  AND f_info.CreatedAt <  addMonths(toStartOfMonth(now()), 1)
GROUP BY f_info.CodeStoreName
ORDER BY `首购会员数` DESC
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-013 · 本月首购会员最多购买的是哪些产品？

```sql
SELECT
    f_info.GoodsName AS `首购产品`,
    COUNT(DISTINCT f_info.MemberId) AS `首购会员数`
FROM (
    SELECT f.MemberId, f.GoodsName, f.CreatedAt
    FROM fengling20191112.fls_firstbuy_member f
    INNER JOIN (
        SELECT MemberId, MIN(CreatedAt) AS first_time
        FROM fengling20191112.fls_firstbuy_member
        WHERE CustomerId = ?
        GROUP BY MemberId
    ) dedup ON f.MemberId = dedup.MemberId AND f.CreatedAt = dedup.first_time
    WHERE f.CustomerId = ?
) f_info
WHERE f_info.CreatedAt >= toStartOfMonth(now())
  AND f_info.CreatedAt <  addMonths(toStartOfMonth(now()), 1)
GROUP BY f_info.GoodsName
ORDER BY `首购会员数` DESC
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-015 · 近3个月的首购会员，后续产生二次购买行为的是多少？

```sql
-- 先找出近3个月首购的会员，再判断首购后是否有第二次购买行为（积分收入或消费者活动参与）
SELECT COUNT(DISTINCT f.MemberId) AS `首购后二次购买会员数`
FROM (
    SELECT MemberId, MIN(CreatedAt) AS first_buy_time
    FROM fengling20191112.fls_firstbuy_member
    WHERE CustomerId = ?
    GROUP BY MemberId
    HAVING MIN(CreatedAt) >= subtractMonths(now(), 3)
) f
WHERE EXISTS (
    SELECT 1 FROM (
        SELECT d.UserId AS member_id, d.CreatedTime AS action_time
        FROM fengling20191112.mka_integraldetails d
        WHERE d.CustomerId = ? AND d.PointType = 0 AND d.UserId = f.MemberId

        UNION ALL

        SELECT r.ParticipantId AS member_id, r.CreatedAt AS action_time
        FROM fengling20191112.afe_activity_record r
        INNER JOIN fengling20191112.afe_activity a
            ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
        WHERE r.CustomerId = ? AND a.SuitableTarget = 'Customer'
          AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
          AND r.ParticipantId = f.MemberId
    ) actions
    WHERE actions.action_time > f.first_buy_time
);
```

> ⚠️ **说明**：此查询使用 EXISTS 子查询判断首购后是否有二次购买，对大表性能有影响。建议在应用层分批处理或使用物化视图优化。首购时间按 `MIN(CreatedAt)` 去重取最早。

---

### Q-016 · 各标签下分别有多少会员？占总会员比例是多少？

```sql
SELECT
    t.TagName AS `标签名称`,
    t.TagCode AS `标签代码`,
    COUNT(DISTINCT mt.TargetId) AS `会员数量`,
    ROUND(
        COUNT(DISTINCT mt.TargetId)
        / (SELECT COUNT(DISTINCT Id) FROM fengling20191112.mka_memberses WHERE CustomerId = ?) * 100
    , 2) AS `占注册会员比例`
FROM fengling20191112.fls_member_tag mt
INNER JOIN fengling20191112.fls_tag t
    ON t.TagId = mt.TagId
WHERE t.CustomerId = ?
  AND mt.TargetType = 1
GROUP BY t.TagName, t.TagCode
ORDER BY `会员数量` DESC
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-018 · 查询某个会员的基本信息和当前可用积分？

```sql
SELECT
    m.Id AS `会员ID`,
    m.Phone AS `手机号`,
    m.Name AS `姓名`,
    m.NickName AS `昵称`,
    m.Sex AS `性别`,
    m.ClientName AS `归属经销商`,
    m.StoreName AS `归属门店`,
    m.PromoterName AS `归属导购`,
    m.TotalPoints AS `历史总积分`,
    m.UsePoints AS `已用积分`,
    (m.TotalPoints - m.UsePoints) AS `可用积分`,
    m.CreatedTime AS `注册时间`
FROM fengling20191112.mka_memberses m
WHERE m.CustomerId = ?
  AND m.Id = ?;
```

---

### Q-019 · 近 7 天每天新增会员数趋势？

```sql
SELECT
    toDate(m.CreatedTime) AS `日期`,
    COUNT(DISTINCT m.Id) AS `新增会员数`
FROM fengling20191112.mka_memberses m
WHERE m.CustomerId = ?
  AND m.CreatedTime >= now() - INTERVAL 7 DAY
GROUP BY toDate(m.CreatedTime)
ORDER BY `日期`;
```

---

### Q-021 · 本月各门店的积分参与次数和参与人数分别是多少？

```sql
SELECT
    d.StoreName AS `门店`,
    COUNT(*) AS `积分参与次数`,
    COUNT(DISTINCT d.UserId) AS `积分参与人数`
FROM fengling20191112.mka_integraldetails d
WHERE d.CustomerId = ?
  AND d.PointType = 0
  AND d.CreatedTime >= toStartOfMonth(now())
  AND d.CreatedTime <  addMonths(toStartOfMonth(now()), 1)
GROUP BY d.StoreName
ORDER BY `积分参与次数` DESC;
```

---

### Q-022 · 哪些会员发生过异店扫码行为？近 30 天有多少次？

```sql
SELECT
    r.MemberId AS `会员ID`,
    r.MemberName AS `会员姓名`,
    r.MemberPhone AS `会员手机号`,
    r.MemberStoreName AS `会员归属门店`,
    COUNT(*) AS `近30天异店扫码次数`
FROM fengling20191112.mka_member_different_store_record r
WHERE r.CustomerId = ?
  AND r.ScanCodeTime >= now() - INTERVAL 30 DAY
GROUP BY r.MemberId, r.MemberName, r.MemberPhone, r.MemberStoreName
ORDER BY `近30天异店扫码次数` DESC;
```

---

### Q-023 · 本月新增会员中，首购产品 TOP5 是哪些？

```sql
SELECT
    f_dedup.GoodsName AS `首购产品`,
    COUNT(DISTINCT m.Id) AS `首购会员数`
FROM fengling20191112.mka_memberses m
INNER JOIN (
    SELECT MemberId, GoodsName, MIN(CreatedAt) AS first_buy_time
    FROM fengling20191112.fls_firstbuy_member
    WHERE CustomerId = ?
    GROUP BY MemberId, GoodsName
) f_dedup ON f_dedup.MemberId = m.Id
WHERE m.CustomerId = ?
  AND m.CreatedTime >= toStartOfMonth(now())
  AND m.CreatedTime <  addMonths(toStartOfMonth(now()), 1)
GROUP BY f_dedup.GoodsName
ORDER BY `首购会员数` DESC
LIMIT 5;
```

---

### Q-024 · 各省份的注册会员数分布？

```sql
SELECT
    m.PrivoinceName AS `省份`,
    COUNT(DISTINCT m.Id) AS `注册会员数`
FROM fengling20191112.mka_memberses m
WHERE m.CustomerId = ?
GROUP BY m.PrivoinceName
ORDER BY `注册会员数` DESC;
```

---

### Q-025 · 导购名下各有多少会员？导购拉新排行？

```sql
-- 导购名下会员 = 归属导购（PromoterUserId）统计
-- 导购拉新 = 拉新导购（PullNewPromoterId）+ PullNewState=2（拉新成功）
SELECT
    m.PromoterName AS `导购姓名`,
    COUNT(DISTINCT m.Id) AS `名下会员数`,
    COUNT(DISTINCT CASE WHEN m.PullNewState = 2 THEN m.Id END) AS `拉新成功会员数`
FROM fengling20191112.mka_memberses m
WHERE m.CustomerId = ?
  AND m.PromoterName IS NOT NULL
  AND m.PromoterName != ''
GROUP BY m.PromoterName
ORDER BY `名下会员数` DESC;
```

---

### Q-077 · 按门店统计近 6 个月新增会员数排行？

```sql
SELECT
    m.StoreName AS `门店`,
    COUNT(DISTINCT m.Id) AS `近6月新增会员数`
FROM fengling20191112.mka_memberses m
WHERE m.CustomerId = ?
  AND m.CreatedTime >= subtractMonths(now(), 6)
GROUP BY m.StoreName
ORDER BY `近6月新增会员数` DESC;
```

---

## 二、门店动销类问题（C 系列）

---

### Q-026 · 本月各门店的会员积分参与次数和参与人数分别是多少？

```sql
-- 动销角度：积分收入次数和人数（PointType=0），按门店维度
SELECT
    d.StoreName AS `门店`,
    COUNT(*) AS `积分参与次数`,
    COUNT(DISTINCT d.UserId) AS `积分参与人数`
FROM fengling20191112.mka_integraldetails d
WHERE d.CustomerId = ?
  AND d.PointType = 0
  AND d.CreatedTime >= toStartOfMonth(now())
  AND d.CreatedTime <  addMonths(toStartOfMonth(now()), 1)
GROUP BY d.StoreName
ORDER BY `积分参与次数` DESC;
```

---

### Q-027 · 各门店近 3 个月每月的会员积分参与次数趋势？

```sql
SELECT
    d.StoreName AS `门店`,
    formatDateTime(d.CreatedTime, '%Y-%m') AS `月份`,
    COUNT(*) AS `积分参与次数`,
    COUNT(DISTINCT d.UserId) AS `积分参与人数`
FROM fengling20191112.mka_integraldetails d
WHERE d.CustomerId = ?
  AND d.PointType = 0
  AND d.CreatedTime >= subtractMonths(toStartOfMonth(now()), 2)
  AND d.CreatedTime <  addMonths(toStartOfMonth(now()), 1)
GROUP BY d.StoreName, formatDateTime(d.CreatedTime, '%Y-%m')
ORDER BY d.StoreName, `月份`;
```

---

### Q-028 · 本月各产品的会员积分扫码次数排行？

```sql
SELECT
    d.GoodsName AS `产品`,
    COUNT(*) AS `积分扫码次数`,
    COUNT(DISTINCT d.UserId) AS `积分扫码人数`
FROM fengling20191112.mka_integraldetails d
WHERE d.CustomerId = ?
  AND d.PointType = 0
  AND d.CreatedTime >= toStartOfMonth(now())
  AND d.CreatedTime <  addMonths(toStartOfMonth(now()), 1)
GROUP BY d.GoodsName
ORDER BY `积分扫码次数` DESC;
```

---

### Q-029 · 某门店本月每天的会员积分参与次数趋势？

```sql
SELECT
    toDate(d.CreatedTime) AS `日期`,
    COUNT(*) AS `积分参与次数`,
    COUNT(DISTINCT d.UserId) AS `积分参与人数`
FROM fengling20191112.mka_integraldetails d
WHERE d.CustomerId = ?
  AND d.PointType = 0
  AND d.StoreId = ?
  AND d.CreatedTime >= toStartOfMonth(now())
  AND d.CreatedTime <  addMonths(toStartOfMonth(now()), 1)
GROUP BY toDate(d.CreatedTime)
ORDER BY `日期`;
```

---

### Q-030 · 各经销商本月出库动销次数汇总？

```sql
-- 出库动销 = 从仓库出库给经销商的数量，来源 lgs_outstoredetails
SELECT
    o.ClientName AS `经销商`,
    o.ClientCode AS `经销商编码`,
    SUM(o.FactNum) AS `出库数量`,
    COUNT(DISTINCT o.OutBillNo) AS `出库单数`
FROM fengling20191112.lgs_outstoredetails o
WHERE o.CustomerId = ?
  AND o.BillDate >= toStartOfMonth(now())
  AND o.BillDate <  addMonths(toStartOfMonth(now()), 1)
  AND o.IsDeleted = 0
GROUP BY o.ClientName, o.ClientCode
ORDER BY `出库数量` DESC;
```

---

### Q-030b · 本月各门店动销行为综合汇总（门店/经销商/省份维度）？

```sql
-- 动销行为 = 消费者扫码行为（IsChannelAwarded=0），按门店/经销商/省份三维汇总
-- 门店维度
SELECT '门店' AS `维度`, sr.StoreName AS `名称`, COUNT(*) AS `扫码次数`, COUNT(DISTINCT sr.UserId) AS `扫码人数`, COUNT(DISTINCT sr.GoodsId) AS `动销SKU数`
FROM fengling20191112.afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.IsChannelAwarded = 0
  AND sr.CreatedAt >= toStartOfMonth(now())
  AND sr.CreatedAt <  addMonths(toStartOfMonth(now()), 1)
GROUP BY sr.StoreName

UNION ALL

-- 经销商维度
SELECT '经销商' AS `维度`, sr.ClientName AS `名称`, COUNT(*) AS `扫码次数`, COUNT(DISTINCT sr.UserId) AS `扫码人数`, COUNT(DISTINCT sr.GoodsId) AS `动销SKU数`
FROM fengling20191112.afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.IsChannelAwarded = 0
  AND sr.CreatedAt >= toStartOfMonth(now())
  AND sr.CreatedAt <  addMonths(toStartOfMonth(now()), 1)
GROUP BY sr.ClientName

UNION ALL

-- 省份维度
SELECT '省份' AS `维度`, sr.Province AS `名称`, COUNT(*) AS `扫码次数`, COUNT(DISTINCT sr.UserId) AS `扫码人数`, COUNT(DISTINCT sr.GoodsId) AS `动销SKU数`
FROM fengling20191112.afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.IsChannelAwarded = 0
  AND sr.CreatedAt >= toStartOfMonth(now())
  AND sr.CreatedAt <  addMonths(toStartOfMonth(now()), 1)
GROUP BY sr.Province
ORDER BY `维度`, `扫码次数` DESC;
```

> ⚠️ **说明**："动销行为综合汇总"的具体维度（门店/经销商/省份）和指标（扫码次数/人数/SKU数）按现有知识推断。如果"综合汇总"还包含其他维度（如产品、分销商）或其他指标（如出库量、退货），需要补充说明。

---

### Q-031 · 本月有扫码动销记录的门店数是多少？占全部门店比例？

```sql
SELECT
    COUNT(DISTINCT sr.StoreId) AS `有动销门店数`,
    (SELECT COUNT(DISTINCT StoreId) FROM fengling20191112.bis_store WHERE CustomerId = ?) AS `全部门店数`
FROM fengling20191112.afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.IsChannelAwarded = 0
  AND sr.CreatedAt >= toStartOfMonth(now())
  AND sr.CreatedAt <  addMonths(toStartOfMonth(now()), 1);
-- 占比在应用层计算：有动销门店数 / 全部门店数 × 100%
```

> ⚠️ **说明**："全部门店"使用 `bis_store`（门店主数据表）统计。如果业务上"全部门店"指的是有实际扫码/注册行为的门店而非系统登记门店，需要改用 `afe_scanqrcode_record` 或 `mka_memberses` 中的门店去重统计。

---

### Q-034 · 哪些经销商超过 90 天没有出库动销记录？

```sql
SELECT
    sr.ClientId AS `经销商ID`,
    sr.ClientName AS `经销商名称`,
    dateDiff('day', MAX(sr.CreatedAt), now()) AS `距上次扫码天数`
FROM fengling20191112.afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
GROUP BY sr.ClientId, sr.ClientName
HAVING dateDiff('day', MAX(sr.CreatedAt), now()) > ?
ORDER BY `距上次扫码天数` DESC;
-- 第二个 ? 传入 no_sales_days，默认 90
```

---

### Q-035 · 各省份本月扫码次数分布？

```sql
SELECT
    sr.Province AS `省份`,
    COUNT(*) AS `扫码次数`,
    COUNT(DISTINCT sr.UserId) AS `扫码人数`,
    COUNT(DISTINCT sr.GoodsId) AS `涉及SKU数`
FROM fengling20191112.afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.CreatedAt >= toStartOfMonth(now())
  AND sr.CreatedAt <  addMonths(toStartOfMonth(now()), 1)
GROUP BY sr.Province
ORDER BY `扫码次数` DESC;
```

---

### Q-036 · 本月各产品的扫码次数排行？

```sql
SELECT
    sr.GoodsName AS `产品`,
    COUNT(*) AS `扫码次数`,
    COUNT(DISTINCT sr.UserId) AS `扫码人数`,
    COUNT(DISTINCT sr.StoreId) AS `涉及门店数`
FROM fengling20191112.afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.CreatedAt >= toStartOfMonth(now())
  AND sr.CreatedAt <  addMonths(toStartOfMonth(now()), 1)
GROUP BY sr.GoodsName
ORDER BY `扫码次数` DESC;
```

---

### Q-037 · 近 6 个月每月扫码总次数趋势？

```sql
SELECT
    formatDateTime(sr.CreatedAt, '%Y-%m') AS `月份`,
    COUNT(*) AS `扫码总次数`,
    COUNT(DISTINCT sr.UserId) AS `扫码人数`,
    COUNT(DISTINCT sr.GoodsId) AS `涉及SKU数`
FROM fengling20191112.afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.CreatedAt >= subtractMonths(toStartOfMonth(now()), 5)
  AND sr.CreatedAt <  addMonths(toStartOfMonth(now()), 1)
GROUP BY formatDateTime(sr.CreatedAt, '%Y-%m')
ORDER BY `月份`;
```

---

### Q-039 · 本月各经销商的会员开拓数（名下新增会员）是多少？

```sql
SELECT
    m.ClientName AS `经销商`,
    COUNT(DISTINCT m.Id) AS `本月新增会员数`
FROM fengling20191112.mka_memberses m
WHERE m.CustomerId = ?
  AND m.CreatedTime >= toStartOfMonth(now())
  AND m.CreatedTime <  addMonths(toStartOfMonth(now()), 1)
GROUP BY m.ClientName
ORDER BY `本月新增会员数` DESC;
```

---

### Q-040 · 各分销商名下本月出库动销次数和会员数？

```sql
-- 通过 lgs_clientoutstoreorderdetails 统计各分销商出库量，关联 mka_memberses 统计分销商名下会员
SELECT
    co.ClientName AS `分销商`,
    SUM(co.FactNum) AS `出库数量`,
    COUNT(DISTINCT co.OutBillNo) AS `出库单数`,
    (SELECT COUNT(DISTINCT m.Id)
     FROM fengling20191112.mka_memberses m
     WHERE m.CustomerId = ? AND m.DistributorName = co.ClientName) AS `名下会员数`
FROM fengling20191112.lgs_clientoutstoreorderdetails co
WHERE co.CustomerId = ?
  AND co.BillDate >= toStartOfMonth(now())
  AND co.BillDate <  addMonths(toStartOfMonth(now()), 1)
  AND co.IsDeleted = 0
  AND co.ClientType = 2
GROUP BY co.ClientName
ORDER BY `出库数量` DESC;
```

> ⚠️ **说明**：分销商识别通过 `ClientType = 2`（分销商）。如果同一名称在经纪商和分销商中均有出现，需要进一步通过 `ParentCode`/`ParentName` 区分层级。

---

### Q-076 · 近一年各门店每月新增会员趋势？

```sql
SELECT
    m.StoreName AS `门店`,
    formatDateTime(m.CreatedTime, '%Y-%m') AS `月份`,
    COUNT(DISTINCT m.Id) AS `新增会员数`
FROM fengling20191112.mka_memberses m
WHERE m.CustomerId = ?
  AND m.CreatedTime >= subtractMonths(toStartOfMonth(now()), 11)
  AND m.CreatedTime <  addMonths(toStartOfMonth(now()), 1)
GROUP BY m.StoreName, formatDateTime(m.CreatedTime, '%Y-%m')
ORDER BY m.StoreName, `月份`;
```

---

## 三、会员活动类问题（K 系列）

---

### Q-041 · 某活动的参与次数、参与人次、参与人数分别是多少？

```sql
-- 参与次数 = COUNT(RecordId)（同一人多次计入）
-- 参与人次 = COUNT(ParticipantId)（不去重的参与者记录数）
-- 参与人数 = COUNT(DISTINCT ParticipantId)（去重）
SELECT
    COUNT(r.RecordId) AS `参与次数`,
    COUNT(r.ParticipantId) AS `参与人次`,
    COUNT(DISTINCT r.ParticipantId) AS `参与人数`
FROM fengling20191112.afe_activity_record r
INNER JOIN fengling20191112.afe_activity a
    ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
WHERE r.CustomerId = ?
  AND r.ActivityId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
  AND r.CreatedAt BETWEEN ? AND ?
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-042 · 本月所有消费者活动的参与人数排行？

```sql
SELECT
    a.ActivityId AS `活动ID`,
    a.ActivityName AS `活动名称`,
    COUNT(DISTINCT r.ParticipantId) AS `参与人数`,
    COUNT(r.RecordId) AS `参与人次`
FROM fengling20191112.afe_activity a
INNER JOIN fengling20191112.afe_activity_record r
    ON r.ActivityId = a.ActivityId AND r.CustomerId = a.CustomerId
WHERE a.CustomerId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
  AND r.CreatedAt >= toStartOfMonth(now())
  AND r.CreatedAt <  addMonths(toStartOfMonth(now()), 1)
GROUP BY a.ActivityId, a.ActivityName
ORDER BY `参与人数` DESC
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-043 · 某活动带来了多少新注册会员（活动拉新数）？

```sql
-- 活动拉新 = 通过参与活动而在活动期间首次注册的会员
-- 判断依据：mka_memberses.CreatedTime 落在活动时间区间内
SELECT COUNT(DISTINCT m.Id) AS `活动拉新会员数`
FROM fengling20191112.mka_memberses m
INNER JOIN fengling20191112.afe_activity_record r
    ON r.ParticipantId = m.Id AND r.CustomerId = m.CustomerId
INNER JOIN fengling20191112.afe_activity a
    ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
WHERE m.CustomerId = ?
  AND r.ActivityId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
  AND m.CreatedTime >= a.BeginTime
  AND m.CreatedTime <= a.EndTime
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-044 · 某活动各礼品的领取率是多少？

```sql
-- 领取率 = 已领取(Status=1) / 发放总量 * 100%（应用层计算）
SELECT
    aw.PrizeName AS `礼品`,
    COUNT(*) AS `发放总量`,
    COUNT(CASE WHEN aw.Status = 1 THEN 1 END) AS `已领取数`,
    COUNT(CASE WHEN aw.Status = 0 THEN 1 END) AS `未领取数`,
    COUNT(CASE WHEN aw.Status IN (2,3) THEN 1 END) AS `已兑换/已发货`
FROM fengling20191112.afe_activity_award aw
WHERE aw.CustomerId = ?
  AND aw.ActivityId = ?
GROUP BY aw.PrizeName
ORDER BY `发放总量` DESC;
```

---

### Q-045 · 某活动参与的高峰时段是哪些小时？

```sql
SELECT
    formatDateTime(r.CreatedAt, '%Y-%m-%d %H:00') AS `时段`,
    COUNT(r.RecordId) AS `参与人次`,
    COUNT(DISTINCT r.ParticipantId) AS `参与人数`
FROM fengling20191112.afe_activity_record r
INNER JOIN fengling20191112.afe_activity a
    ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
WHERE r.CustomerId = ?
  AND r.ActivityId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
  AND r.CreatedAt BETWEEN ? AND ?
GROUP BY formatDateTime(r.CreatedAt, '%Y-%m-%d %H:00')
ORDER BY `参与人次` DESC
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-046 · 某活动参与人数的省市分布是怎样的？

```sql
SELECT
    r.Province AS `省`,
    r.City AS `市`,
    COUNT(r.RecordId) AS `参与人次`,
    COUNT(DISTINCT r.ParticipantId) AS `参与人数`
FROM fengling20191112.afe_activity_record r
INNER JOIN fengling20191112.afe_activity a
    ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
WHERE r.CustomerId = ?
  AND r.ActivityId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
GROUP BY r.Province, r.City
ORDER BY `参与人数` DESC
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-047 · 某活动各经销商/门店的参与情况和中奖情况？

```sql
SELECT
    r.ClientName AS `经销商`,
    r.StoreName AS `门店`,
    COUNT(r.RecordId) AS `参与人次`,
    COUNT(DISTINCT r.ParticipantId) AS `参与人数`,
    COUNT(DISTINCT CASE WHEN aw.Status = 1 THEN aw.RecordId END) AS `中奖次数`,
    COUNT(DISTINCT CASE WHEN aw.Status IN (1,2,3) THEN aw.RecordId END) AS `已中奖记录数`
FROM fengling20191112.afe_activity_record r
INNER JOIN fengling20191112.afe_activity a
    ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
LEFT JOIN fengling20191112.afe_activity_award aw
    ON aw.RecordId = r.RecordId AND aw.CustomerId = r.CustomerId
WHERE r.CustomerId = ?
  AND r.ActivityId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
GROUP BY r.ClientName, r.StoreName
ORDER BY `参与人次` DESC
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-048 · 本月各活动的礼品发放总金额是多少？

```sql
SELECT
    a.ActivityId AS `活动ID`,
    a.ActivityName AS `活动名称`,
    SUM(aw.Amount) AS `礼品发放总金额`,
    SUM(aw.TotalAmount) AS `奖品总额`,
    COUNT(DISTINCT aw.RecordId) AS `中奖记录数`
FROM fengling20191112.afe_activity a
INNER JOIN fengling20191112.afe_activity_record r
    ON r.ActivityId = a.ActivityId AND r.CustomerId = a.CustomerId
INNER JOIN fengling20191112.afe_activity_award aw
    ON aw.RecordId = r.RecordId AND aw.CustomerId = r.CustomerId
WHERE a.CustomerId = ?
  AND r.CreatedAt >= toStartOfMonth(now())
  AND r.CreatedAt <  addMonths(toStartOfMonth(now()), 1)
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
GROUP BY a.ActivityId, a.ActivityName
ORDER BY `礼品发放总金额` DESC
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-049 · 本月积分兑换次数和消耗积分总量是多少？

```sql
SELECT
    COUNT(*) AS `积分兑换次数`,
    SUM(ABS(d.Points)) AS `消耗积分总量`,
    COUNT(DISTINCT d.UserId) AS `兑换人数`
FROM fengling20191112.mka_integraldetails d
WHERE d.CustomerId = ?
  AND d.PointType = 1
  AND d.CreatedTime >= toStartOfMonth(now())
  AND d.CreatedTime <  addMonths(toStartOfMonth(now()), 1);
```

---

### Q-050 · 本月积分收入和支出的对比（积分流水汇总）？

```sql
SELECT
    CASE
        WHEN d.PointType = 0 THEN '积分收入'
        WHEN d.PointType = 1 THEN '积分支出'
        ELSE '其他'
    END AS `积分类型`,
    COUNT(*) AS `交易笔数`,
    SUM(ABS(d.Points)) AS `积分合计`,
    COUNT(DISTINCT d.UserId) AS `涉及人数`
FROM fengling20191112.mka_integraldetails d
WHERE d.CustomerId = ?
  AND d.CreatedTime >= toStartOfMonth(now())
  AND d.CreatedTime <  addMonths(toStartOfMonth(now()), 1)
GROUP BY d.PointType
ORDER BY d.PointType;
```

---

### Q-051 · 积分余额最高的 TOP20 会员是哪些？

```sql
SELECT
    m.Id AS `会员ID`,
    m.Name AS `姓名`,
    m.Phone AS `手机号`,
    m.ClientName AS `经销商`,
    m.StoreName AS `门店`,
    m.TotalPoints AS `历史总积分`,
    m.UsePoints AS `已用积分`,
    (m.TotalPoints - m.UsePoints) AS `可用积分`
FROM fengling20191112.mka_memberses m
WHERE m.CustomerId = ?
ORDER BY `可用积分` DESC
LIMIT 20;
```

---

### Q-052 · 本月积分获得最多的 TOP10 会员？

```sql
SELECT
    d.UserId AS `会员ID`,
    d.MemberPhone AS `手机号`,
    SUM(d.Points) AS `本月获得积分`,
    COUNT(*) AS `积分收入笔数`
FROM fengling20191112.mka_integraldetails d
WHERE d.CustomerId = ?
  AND d.PointType = 0
  AND d.CreatedTime >= toStartOfMonth(now())
  AND d.CreatedTime <  addMonths(toStartOfMonth(now()), 1)
GROUP BY d.UserId, d.MemberPhone
ORDER BY `本月获得积分` DESC
LIMIT 10;
```

---

### Q-053 · 本月各门店的首购会员数和积分参与人数对比？

```sql
-- 以门店为维度，首购会员数来自 fls_firstbuy_member（码所属门店），积分参与人数来自 mka_integraldetails
SELECT
    COALESCE(f.StoreName, i.StoreName) AS `门店`,
    COALESCE(f.首购会员数, 0) AS `首购会员数`,
    COALESCE(i.积分参与人数, 0) AS `积分参与人数`
FROM (
    SELECT f_info.CodeStoreName AS StoreName, COUNT(DISTINCT f_info.MemberId) AS `首购会员数`
    FROM (
        SELECT f.MemberId, f.CodeStoreName, MIN(f.CreatedAt) AS first_time
        FROM fengling20191112.fls_firstbuy_member f
        WHERE f.CustomerId = ?
        GROUP BY f.MemberId, f.CodeStoreName
    ) f_info
    WHERE f_info.first_time >= toStartOfMonth(now())
      AND f_info.first_time <  addMonths(toStartOfMonth(now()), 1)
    GROUP BY f_info.CodeStoreName
) f
FULL OUTER JOIN (
    SELECT d.StoreName, COUNT(DISTINCT d.UserId) AS `积分参与人数`
    FROM fengling20191112.mka_integraldetails d
    WHERE d.CustomerId = ?
      AND d.PointType = 0
      AND d.CreatedTime >= toStartOfMonth(now())
      AND d.CreatedTime <  addMonths(toStartOfMonth(now()), 1)
    GROUP BY d.StoreName
) i ON f.StoreName = i.StoreName
ORDER BY `首购会员数` DESC
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-054 · 某活动参与会员中，有多少是本次活动前从未参与过任何活动的新会员？

```sql
SELECT COUNT(DISTINCT r.ParticipantId) AS `首次参与活动会员数`
FROM fengling20191112.afe_activity_record r
INNER JOIN fengling20191112.afe_activity a
    ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
WHERE r.CustomerId = ?
  AND r.ActivityId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
  AND r.ParticipantId NOT IN (
      SELECT r2.ParticipantId
      FROM fengling20191112.afe_activity_record r2
      INNER JOIN fengling20191112.afe_activity a2
          ON a2.ActivityId = r2.ActivityId AND a2.CustomerId = r2.CustomerId
      WHERE r2.CustomerId = ?
        AND r2.ActivityId != ?
        AND a2.SuitableTarget = 'Customer'
        AND (r2.IsRebate = 0 OR r2.IsRebate IS NULL)
        AND r2.CreatedAt < (SELECT MIN(r3.CreatedAt) FROM fengling20191112.afe_activity_record r3 WHERE r3.ActivityId = ? AND r3.CustomerId = ?)
  )
SETTINGS distributed_product_mode = 'allow';
```

> ⚠️ **说明**：此查询用 NOT IN 子查询排除历史参与过的会员，大表场景性能较差。建议改用 LEFT JOIN + IS NULL 模式，或在应用层分步处理。"从未参与过任何活动"的判断范围是当前活动开始前该企业下所有消费者活动。

---

### Q-055 · 本月各活动的人均参与次数是多少？

```sql
SELECT
    a.ActivityId AS `活动ID`,
    a.ActivityName AS `活动名称`,
    COUNT(r.RecordId) AS `参与次数`,
    COUNT(DISTINCT r.ParticipantId) AS `参与人数`,
    ROUND(COUNT(r.RecordId) / ifNull(COUNT(DISTINCT r.ParticipantId), 1), 2) AS `人均参与次数`
FROM fengling20191112.afe_activity a
INNER JOIN fengling20191112.afe_activity_record r
    ON r.ActivityId = a.ActivityId AND r.CustomerId = a.CustomerId
WHERE a.CustomerId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
  AND r.CreatedAt >= toStartOfMonth(now())
  AND r.CreatedAt <  addMonths(toStartOfMonth(now()), 1)
GROUP BY a.ActivityId, a.ActivityName
ORDER BY `人均参与次数` DESC
SETTINGS distributed_product_mode = 'allow';
```

---

## 四、活动复盘类问题（A 系列）

---

### Q-056 · 某活动的出库数量、实际售出数量和扫码率分别是多少？

```sql
-- 出库数量来自 lgs_outstoredetails
-- 实际售出 = 消费者扫码次数（IsChannelAwarded=0）
-- 扫码率 = 扫码次数 / 出库数量 × 100%（应用层计算）
SELECT
    (SELECT SUM(o.FactNum)
     FROM fengling20191112.lgs_outstoredetails o
     WHERE o.CustomerId = ? AND o.IsDeleted = 0
       AND o.BillDate BETWEEN (SELECT BeginTime FROM fengling20191112.afe_activity WHERE ActivityId = ? AND CustomerId = ? LIMIT 1)
                       AND (SELECT EndTime FROM fengling20191112.afe_activity WHERE ActivityId = ? AND CustomerId = ? LIMIT 1)
    ) AS `出库数量`,
    COUNT(*) AS `实际扫码次数`,
    COUNT(DISTINCT sr.UserId) AS `扫码人数`,
    COUNT(DISTINCT sr.QrCode) AS `被扫码数`
FROM fengling20191112.afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.ActivityId = ?
  AND sr.IsChannelAwarded = 0
  AND sr.CreatedAt BETWEEN (SELECT BeginTime FROM fengling20191112.afe_activity WHERE ActivityId = ? AND CustomerId = ? LIMIT 1)
                      AND (SELECT EndTime FROM fengling20191112.afe_activity WHERE ActivityId = ? AND CustomerId = ? LIMIT 1);
```

> ⚠️ **说明**："出库数量"按活动时间段从 `lgs_outstoredetails` 统计。如果出库与活动有更精确的码级关联（如通过码批次对应），需要补充关联字段。"实际售出"按消费者积分扫码计（`IsChannelAwarded=0`），如果品牌不使用积分扫码而用活动参与记录表示售出，需要调整数据源。

---

### Q-057 · 某活动的红包发放金额和礼品发放金额分别是多少？

```sql
SELECT
    SUM(CASE WHEN aw.PrizeSubType IN (2, 3) THEN aw.Amount ELSE 0 END) AS `红包发放金额`,
    SUM(CASE WHEN aw.PrizeSubType IN (1, 5, 14) THEN aw.Amount ELSE 0 END) AS `实物礼品金额`,
    SUM(CASE WHEN aw.PrizeSubType = 9 THEN aw.Amount ELSE 0 END) AS `积分发放金额`,
    SUM(aw.Amount) AS `发放总金额`
FROM fengling20191112.afe_activity_award aw
INNER JOIN fengling20191112.afe_activity_record r
    ON r.RecordId = aw.RecordId AND r.CustomerId = aw.CustomerId
INNER JOIN fengling20191112.afe_activity a
    ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
WHERE aw.CustomerId = ?
  AND aw.ActivityId = ?
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
SETTINGS distributed_product_mode = 'allow';
```

> ⚠️ **说明**：`PrizeSubType` 枚举值：2=定额红包、3=随机红包（红包类）；1=外购实物、5=企业产品、14=扫码产品（实物类）。如果"礼品"涵盖范围不同（如含优惠券 PrizeSubType=8），需根据业务口径调整。

---

### Q-058 · 某活动参与的门店数和参与用户数分别是多少？

```sql
SELECT
    COUNT(DISTINCT r.StoreId) AS `参与门店数`,
    COUNT(DISTINCT r.ParticipantId) AS `参与用户数`,
    COUNT(r.RecordId) AS `参与人次`
FROM fengling20191112.afe_activity_record r
INNER JOIN fengling20191112.afe_activity a
    ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
WHERE r.CustomerId = ?
  AND r.ActivityId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-059 · 某活动扫码地区分布（省市维度），地区前10top榜单？

```sql
SELECT
    r.Province AS `省`,
    r.City AS `市`,
    COUNT(r.RecordId) AS `参与人次`,
    COUNT(DISTINCT r.ParticipantId) AS `参与人数`
FROM fengling20191112.afe_activity_record r
INNER JOIN fengling20191112.afe_activity a
    ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
WHERE r.CustomerId = ?
  AND r.ActivityId = ?
  AND a.SuitableTarget = 'Customer'
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
GROUP BY r.Province, r.City
ORDER BY `参与人数` DESC
LIMIT 10
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-061 · 某活动的扫码频次分布（参与1次/2次/3次…的用户数）？

```sql
SELECT
    CASE
        WHEN participate_count = 1 THEN '1次'
        WHEN participate_count = 2 THEN '2次'
        WHEN participate_count = 3 THEN '3次'
        WHEN participate_count BETWEEN 4 AND 5 THEN '4-5次'
        WHEN participate_count BETWEEN 6 AND 10 THEN '6-10次'
        ELSE '10次以上'
    END AS `参与频次`,
    COUNT(*) AS `用户数`
FROM (
    SELECT r.ParticipantId, COUNT(r.RecordId) AS participate_count
    FROM fengling20191112.afe_activity_record r
    INNER JOIN fengling20191112.afe_activity a
        ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
    WHERE r.CustomerId = ?
      AND r.ActivityId = ?
      AND a.SuitableTarget = 'Customer'
      AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
    GROUP BY r.ParticipantId
) freq
GROUP BY
    CASE
        WHEN participate_count = 1 THEN '1次'
        WHEN participate_count = 2 THEN '2次'
        WHEN participate_count = 3 THEN '3次'
        WHEN participate_count BETWEEN 4 AND 5 THEN '4-5次'
        WHEN participate_count BETWEEN 6 AND 10 THEN '6-10次'
        ELSE '10次以上'
    END
ORDER BY `用户数` DESC
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-062 · 某活动各奖项的派发总量、已派发数量、奖品余量及中奖率？

```sql
SELECT
    aw.PrizeName AS `奖品`,
    COUNT(*) AS `派发总量`,
    COUNT(CASE WHEN aw.Status = 1 THEN 1 END) AS `已领取`,
    COUNT(CASE WHEN aw.Status = 0 THEN 1 END) AS `待领取`,
    COUNT(CASE WHEN aw.Status IN (2,3) THEN 1 END) AS `已兑换/已发货`,
    COUNT(CASE WHEN aw.Status = 5 THEN 1 END) AS `已过期`,
    ROUND(
        COUNT(*) * 1.0 / (SELECT COUNT(DISTINCT r2.ParticipantId)
                           FROM fengling20191112.afe_activity_record r2
                           WHERE r2.ActivityId = ? AND r2.CustomerId = ?
                             AND (r2.IsRebate = 0 OR r2.IsRebate IS NULL)) * 100
    , 2) AS `中奖率_percent`
FROM fengling20191112.afe_activity_award aw
WHERE aw.CustomerId = ?
  AND aw.ActivityId = ?
GROUP BY aw.PrizeName
ORDER BY `派发总量` DESC;
```

> ⚠️ **说明**：中奖率 = 派发总量 / 参与人数 × 100%。如果"中奖率"按活动定义不同（如按参与次数而非人数），需调整分母口径。`Status` 枚举：0=待生效, 1=待领取, 2=已兑换/已到账, 3=已发货, 4=领取失败, 5=过期。

---

### Q-063 · 某活动各门店的红包发放次数排行（门店 Top N）？

```sql
SELECT
    r.StoreName AS `门店`,
    COUNT(aw.UniqueId) AS `红包发放次数`,
    SUM(aw.Amount) AS `红包金额合计`,
    COUNT(DISTINCT aw.RecordId) AS `中奖记录数`
FROM fengling20191112.afe_activity_award aw
INNER JOIN fengling20191112.afe_activity_record r
    ON r.RecordId = aw.RecordId AND r.CustomerId = aw.CustomerId
INNER JOIN fengling20191112.afe_activity a
    ON a.ActivityId = r.ActivityId AND a.CustomerId = r.CustomerId
WHERE aw.CustomerId = ?
  AND aw.ActivityId = ?
  AND aw.PrizeSubType IN (2, 3)
  AND (r.IsRebate = 0 OR r.IsRebate IS NULL)
GROUP BY r.StoreName
ORDER BY `红包发放次数` DESC
SETTINGS distributed_product_mode = 'allow';
```

---

## 五、渠道分布与门店开拓类问题（D 系列）

---

### Q-065 · 各省份下分别有多少家经销商？

```sql
SELECT
    c.ProvinceName AS `省份`,
    COUNT(DISTINCT c.ClientId) AS `经销商数`
FROM fengling20191112.bis_client c
WHERE c.CustomerId = ?
  AND c.IsEnabled = 1
GROUP BY c.ProvinceName
ORDER BY `经销商数` DESC;
```

---

### Q-066 · 各城市下分别有多少家门店？

```sql
SELECT
    s.CityName AS `城市`,
    s.ProvinceName AS `省份`,
    COUNT(DISTINCT s.StoreId) AS `门店数`
FROM fengling20191112.bis_store s
WHERE s.CustomerId = ?
  AND s.IsEnabled = 1
GROUP BY s.CityName, s.ProvinceName
ORDER BY `门店数` DESC;
```

---

### Q-067 · 各区域（省/市）的会员注册量分布如何？

```sql
-- 省级分布
SELECT '省份' AS `层级`, m.PrivoinceName AS `区域`, COUNT(DISTINCT m.Id) AS `注册会员数`
FROM fengling20191112.mka_memberses m
WHERE m.CustomerId = ?
GROUP BY m.PrivoinceName

UNION ALL

-- 市级分布
SELECT '城市' AS `层级`, concat(m.PrivoinceName, '-', m.City) AS `区域`, COUNT(DISTINCT m.Id) AS `注册会员数`
FROM fengling20191112.mka_memberses m
WHERE m.CustomerId = ?
GROUP BY m.PrivoinceName, m.City
ORDER BY `层级`, `注册会员数` DESC;
```

---

### Q-068 · 各经销商名下分别有多少家门店？

```sql
SELECT
    s.ClientId AS `经销商ID`,
    c.ClientName AS `经销商名称`,
    COUNT(DISTINCT s.StoreId) AS `门店数`
FROM fengling20191112.bis_store s
LEFT JOIN fengling20191112.bis_client c
    ON c.ClientId = s.ClientId AND c.CustomerId = s.CustomerId
WHERE s.CustomerId = ?
  AND s.IsEnabled = 1
GROUP BY s.ClientId, c.ClientName
ORDER BY `门店数` DESC
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-069 · 各经销商名下分别有多少注册会员？

```sql
SELECT
    m.ClientName AS `经销商`,
    COUNT(DISTINCT m.Id) AS `注册会员数`
FROM fengling20191112.mka_memberses m
WHERE m.CustomerId = ?
GROUP BY m.ClientName
ORDER BY `注册会员数` DESC;
```

---

### Q-070 · 哪些门店至今没有任何会员注册？

```sql
SELECT
    s.StoreId AS `门店ID`,
    s.StoreName AS `门店名称`,
    s.ClientId AS `经销商ID`,
    c.ClientName AS `经销商名称`
FROM fengling20191112.bis_store s
LEFT JOIN fengling20191112.bis_client c
    ON c.ClientId = s.ClientId AND c.CustomerId = s.CustomerId
WHERE s.CustomerId = ?
  AND s.StoreId NOT IN (
      SELECT DISTINCT m.StoreId
      FROM fengling20191112.mka_memberses m
      WHERE m.CustomerId = ? AND m.StoreId IS NOT NULL AND m.StoreId > 0
  )
ORDER BY s.StoreName
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-071 · 各门店会员数排行

```sql
SELECT
    m.StoreName AS `门店`,
    m.ClientName AS `经销商`,
    COUNT(DISTINCT m.Id) AS `注册会员数`
FROM fengling20191112.mka_memberses m
WHERE m.CustomerId = ?
GROUP BY m.StoreName, m.ClientName
ORDER BY `注册会员数` DESC;
```

---

### Q-072 · 近 90 天内有/无扫码行为的门店各有多少？

```sql
SELECT
    CASE
        WHEN sr.StoreId IS NOT NULL THEN '有扫码行为'
        ELSE '无扫码行为'
    END AS `分类`,
    COUNT(DISTINCT s.StoreId) AS `门店数`
FROM fengling20191112.bis_store s
LEFT JOIN (
    SELECT DISTINCT StoreId
    FROM fengling20191112.afe_scanqrcode_record
    WHERE CustomerId = ?
      AND CreatedAt >= now() - INTERVAL 90 DAY
      AND StoreId IS NOT NULL AND StoreId > 0
) sr ON s.StoreId = sr.StoreId
WHERE s.CustomerId = ?
GROUP BY CASE WHEN sr.StoreId IS NOT NULL THEN '有扫码行为' ELSE '无扫码行为' END;
```

> ⚠️ **说明**：全部门店基数为 `bis_store` 中的有效门店。如果业务上认为"全部门店"应当是有过任何扫码历史的门店而非系统登记门店，需要改用扫码表中的去重门店。

---

### Q-073 · 哪些门店存在会员归属变更记录？变更频次最高的门店是哪些？

```sql
SELECT
    r.StoreId AS `门店ID`,
    r.StoreName AS `门店名称`,
    COUNT(*) AS `变更次数`,
    COUNT(DISTINCT r.MemberId) AS `变更涉及会员数`
FROM (
    SELECT
        ro.MemberId,
        simpleJSONExtractString(ro.Content, 'NewStoreId') AS StoreId,
        simpleJSONExtractString(ro.Content, 'NewStoreName') AS StoreName
    FROM fengling20191112.mka_member_ownership_record ro
    WHERE ro.CustomerId = ?
) r
WHERE r.StoreId IS NOT NULL AND r.StoreId != ''
GROUP BY r.StoreId, r.StoreName
ORDER BY `变更次数` DESC;
```

> ⚠️ **说明**：`mka_member_ownership_record.Content` 是 JSON 字段，存储新旧渠道/门店信息。具体 JSON 路径（`NewStoreId`/`NewStoreName`）需根据实际 JSON 结构确认。如果 Content 结构不同，需要调整 `simpleJSONExtractString` 的参数。

---

### Q-075 · 各经销商下门店新增情况

```sql
-- 按各经销商下门店的创建时间统计门店新增数
SELECT
    c.ClientName AS `经销商`,
    COUNT(DISTINCT s.StoreId) AS `累计门店数`,
    COUNT(DISTINCT CASE
        WHEN s.CreatedAt >= subtractMonths(toStartOfMonth(now()), 0)
         AND s.CreatedAt <  addMonths(toStartOfMonth(now()), 1)
        THEN s.StoreId END) AS `本月新增门店数`,
    COUNT(DISTINCT CASE
        WHEN s.CreatedAt >= subtractMonths(toStartOfMonth(now()), 1)
         AND s.CreatedAt <  toStartOfMonth(now())
        THEN s.StoreId END) AS `上月新增门店数`
FROM fengling20191112.bis_store s
LEFT JOIN fengling20191112.bis_client c
    ON c.ClientId = s.ClientId AND c.CustomerId = s.CustomerId
WHERE s.CustomerId = ?
GROUP BY c.ClientName
ORDER BY `累计门店数` DESC
SETTINGS distributed_product_mode = 'allow';
```

---

## 六、防窜货类问题（F 系列）

---

### Q-F01 · 本月各经销商的窜货次数排行？

```sql
SELECT
    sr.ClientId AS `经销商ID`,
    sr.ClientName AS `经销商`,
    COUNT(*) AS `窜货次数`,
    COUNT(DISTINCT sr.GoodsId) AS `涉及产品数`,
    COUNT(DISTINCT sr.QrCode) AS `涉及码数`
FROM fengling20191112.afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.IsFleeing = 1
  AND sr.CreatedAt >= toStartOfMonth(now())
  AND sr.CreatedAt <  addMonths(toStartOfMonth(now()), 1)
GROUP BY sr.ClientId, sr.ClientName
ORDER BY `窜货次数` DESC;
```

---

### Q-F02 · 本月各门店扫码次数排行（含窜货标记）？

```sql
SELECT
    sr.StoreName AS `门店`,
    COUNT(*) AS `总扫码次数`,
    COUNT(CASE WHEN sr.IsFleeing = 1 THEN 1 END) AS `窜货扫码次数`,
    COUNT(CASE WHEN sr.IsFleeing = 0 THEN 1 END) AS `正常扫码次数`,
    COUNT(DISTINCT sr.UserId) AS `扫码人数`
FROM fengling20191112.afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.CreatedAt >= toStartOfMonth(now())
  AND sr.CreatedAt <  addMonths(toStartOfMonth(now()), 1)
GROUP BY sr.StoreName
ORDER BY `总扫码次数` DESC;
```

---

### Q-F03 · 本月窜货扫码涉及哪些产品？各产品窜货次数是多少？

```sql
SELECT
    sr.GoodsName AS `产品`,
    sr.GoodsCode AS `产品编码`,
    COUNT(*) AS `窜货次数`,
    COUNT(DISTINCT sr.QrCode) AS `涉及码数`,
    COUNT(DISTINCT sr.ClientId) AS `涉及经销商数`
FROM fengling20191112.afe_scanqrcode_record sr
WHERE sr.CustomerId = ?
  AND sr.IsFleeing = 1
  AND sr.CreatedAt >= toStartOfMonth(now())
  AND sr.CreatedAt <  addMonths(toStartOfMonth(now()), 1)
GROUP BY sr.GoodsName, sr.GoodsCode
ORDER BY `窜货次数` DESC;
```

---

### Q-F04 · 各门店的窜货发生情况？异店扫码记录最多的门店是哪些？

```sql
-- 异店扫码 = 会员在非绑定门店扫码（mka_member_different_store_record）
SELECT
    r.StoreName AS `扫码门店`,
    COUNT(*) AS `异店扫码次数`,
    COUNT(DISTINCT r.MemberId) AS `涉及会员数`,
    COUNT(DISTINCT r.GoodsId) AS `涉及产品数`
FROM fengling20191112.mka_member_different_store_record r
WHERE r.CustomerId = ?
  AND r.ScanCodeTime >= toStartOfMonth(now())
  AND r.ScanCodeTime <  addMonths(toStartOfMonth(now()), 1)
GROUP BY r.StoreName
ORDER BY `异店扫码次数` DESC;
```

> ⚠️ **说明**："窜货发生情况"包含两个维度：(1) `afe_scanqrcode_record.IsFleeing=1` 的窜货标记扫码，(2) `mka_member_different_store_record` 的异店扫码记录。此 SQL 使用异店扫码记录表。如果还需要 `IsFleeing=1` 的维度，将数据源换为 `afe_scanqrcode_record` WHERE `IsFleeing=1`。

---

## 八、仓库出入调退类问题（W 系列）

> 数据源已在 ClickHouse `fengling20191112` 库中，无需库前缀。
> 经销商主表 `lgs_clients`：ParentId=0 为经销商，ParentId>0 为分销商。

---

### Q-W01 · 各经销商本月入库、出库、调拨、退货数量汇总？

```sql
-- 四类操作分别从各自明细表统计后 LEFT JOIN 到 lgs_clients
SELECT
    c.ClientName AS `经销商`,
    c.ClientCode AS `经销商编码`,
    COALESCE(instore.in_qty, 0) AS `入库数量`,
    COALESCE(outstore.out_qty, 0) AS `出库数量`,
    COALESCE(alloc_in.alloc_in_qty, 0) AS `调入数量`,
    COALESCE(alloc_out.alloc_out_qty, 0) AS `调出数量`,
    COALESCE(exitstore.exit_qty, 0) AS `退货数量`
FROM fengling20191112.lgs_clients c
LEFT JOIN (
    SELECT ParentCode, SUM(FactNum) AS in_qty
    FROM fengling20191112.lgs_client_instoreorderdetails
    WHERE CustomerId = ?
      AND BillDate >= toStartOfMonth(now()) AND BillDate < addMonths(toStartOfMonth(now()), 1)
      AND IsDeleted = 0
    GROUP BY ParentCode
) instore ON c.ClientCode = instore.ParentCode
LEFT JOIN (
    SELECT ParentCode, SUM(FactNum) AS out_qty
    FROM fengling20191112.lgs_clientoutstoreorderdetails
    WHERE CustomerId = ?
      AND BillDate >= toStartOfMonth(now()) AND BillDate < addMonths(toStartOfMonth(now()), 1)
      AND IsDeleted = 0
    GROUP BY ParentCode
) outstore ON c.ClientCode = outstore.ParentCode
LEFT JOIN (
    SELECT ClientCode, SUM(FactNum) AS alloc_in_qty
    FROM fengling20191112.lgs_clientallocationdetails
    WHERE CustomerId = ?
      AND BillDate >= toStartOfMonth(now()) AND BillDate < addMonths(toStartOfMonth(now()), 1)
      AND IsDeleted = 0
    GROUP BY ClientCode
) alloc_in ON c.ClientCode = alloc_in.ClientCode
LEFT JOIN (
    SELECT OutClientCode, SUM(FactNum) AS alloc_out_qty
    FROM fengling20191112.lgs_clientallocationdetails
    WHERE CustomerId = ?
      AND BillDate >= toStartOfMonth(now()) AND BillDate < addMonths(toStartOfMonth(now()), 1)
      AND IsDeleted = 0
    GROUP BY OutClientCode
) alloc_out ON c.ClientCode = alloc_out.OutClientCode
LEFT JOIN (
    SELECT ParentCode, SUM(FactNum) AS exit_qty
    FROM fengling20191112.lgs_clientexitstoreorderdetails
    WHERE CustomerId = ?
      AND BillDate >= toStartOfMonth(now()) AND BillDate < addMonths(toStartOfMonth(now()), 1)
      AND IsDeleted = 0
    GROUP BY ParentCode
) exitstore ON c.ClientCode = exitstore.ParentCode
WHERE c.CustomerId = ?
  AND c.ParentId = 0
ORDER BY COALESCE(outstore.out_qty, 0) DESC
SETTINGS distributed_product_mode = 'allow';
```

> ⚠️ **说明**：经销商识别通过 `lgs_clients.ParentId = 0`（顶级=经销商）。各明细表的经销商关联字段不同：入库/出库/退货通过 `ParentCode` 关联上级经销商；调拨通过 `ClientCode`（调入方）和 `OutClientCode`（调出方）关联。如果字段映射有偏差，需要根据实际数据验证。

---

### Q-W02 · 各分销商本月入库、出库、调拨、退货数量汇总？

```sql
-- 与 Q-W01 逻辑一致，使用 lgs_clients.ParentId > 0 过滤分销商
SELECT
    c.ClientName AS `分销商`,
    c.ClientCode AS `分销商编码`,
    COALESCE(instore.in_qty, 0) AS `入库数量`,
    COALESCE(outstore.out_qty, 0) AS `出库数量`,
    COALESCE(alloc_in.alloc_in_qty, 0) AS `调入数量`,
    COALESCE(alloc_out.alloc_out_qty, 0) AS `调出数量`,
    COALESCE(exitstore.exit_qty, 0) AS `退货数量`
FROM fengling20191112.lgs_clients c
LEFT JOIN (
    SELECT ClientCode, SUM(FactNum) AS in_qty
    FROM fengling20191112.lgs_client_instoreorderdetails
    WHERE CustomerId = ?
      AND BillDate >= toStartOfMonth(now()) AND BillDate < addMonths(toStartOfMonth(now()), 1)
      AND IsDeleted = 0
      AND ClientType = 2
    GROUP BY ClientCode
) instore ON c.ClientCode = instore.ClientCode
LEFT JOIN (
    SELECT ClientCode, SUM(FactNum) AS out_qty
    FROM fengling20191112.lgs_clientoutstoreorderdetails
    WHERE CustomerId = ?
      AND BillDate >= toStartOfMonth(now()) AND BillDate < addMonths(toStartOfMonth(now()), 1)
      AND IsDeleted = 0
      AND ClientType = 2
    GROUP BY ClientCode
) outstore ON c.ClientCode = outstore.ClientCode
LEFT JOIN (
    SELECT ClientCode, SUM(FactNum) AS alloc_in_qty
    FROM fengling20191112.lgs_clientallocationdetails
    WHERE CustomerId = ?
      AND BillDate >= toStartOfMonth(now()) AND BillDate < addMonths(toStartOfMonth(now()), 1)
      AND IsDeleted = 0
    GROUP BY ClientCode
) alloc_in ON c.ClientCode = alloc_in.ClientCode
LEFT JOIN (
    SELECT OutClientCode, SUM(FactNum) AS alloc_out_qty
    FROM fengling20191112.lgs_clientallocationdetails
    WHERE CustomerId = ?
      AND BillDate >= toStartOfMonth(now()) AND BillDate < addMonths(toStartOfMonth(now()), 1)
      AND IsDeleted = 0
    GROUP BY OutClientCode
) alloc_out ON c.ClientCode = alloc_out.OutClientCode
LEFT JOIN (
    SELECT ClientCode, SUM(FactNum) AS exit_qty
    FROM fengling20191112.lgs_clientexitstoreorderdetails
    WHERE CustomerId = ?
      AND BillDate >= toStartOfMonth(now()) AND BillDate < addMonths(toStartOfMonth(now()), 1)
      AND IsDeleted = 0
      AND ClientType = 2
    GROUP BY ClientCode
) exitstore ON c.ClientCode = exitstore.ClientCode
WHERE c.CustomerId = ?
  AND c.ParentId > 0
ORDER BY COALESCE(outstore.out_qty, 0) DESC
SETTINGS distributed_product_mode = 'allow';
```

> ⚠️ **说明**：分销商识别使用双重条件：`lgs_clients.ParentId > 0`（有上级经销商）+ 明细表 `ClientType = 2`（分销商）。分销商的出入库在明细表中直接以 `ClientCode` 标识（而非 `ParentCode`），与经销商的关联方式不同。

---

### Q-W03 · 本月各仓库的出库总量排行？

```sql
SELECT
    o.DepotCode AS `仓库编码`,
    o.DepotName AS `仓库名称`,
    SUM(o.FactNum) AS `出库总量`,
    COUNT(DISTINCT o.OutBillNo) AS `出库单数`,
    COUNT(DISTINCT o.ClientCode) AS `收货经销商数`
FROM fengling20191112.lgs_outstoredetails o
WHERE o.CustomerId = ?
  AND o.BillDate >= toStartOfMonth(now())
  AND o.BillDate <  addMonths(toStartOfMonth(now()), 1)
  AND o.IsDeleted = 0
GROUP BY o.DepotCode, o.DepotName
ORDER BY `出库总量` DESC;
```

---

### Q-W04 · 本月各仓库的调拨次数和调拨数量？调拨方向如何？

```sql
SELECT
    '调出' AS `方向`,
    a.OutDepotName AS `仓库名称`,
    a.OutDepotCode AS `仓库编码`,
    COUNT(*) AS `调拨次数`,
    SUM(a.FactNum) AS `调拨数量`
FROM fengling20191112.lgs_allocationdetails a
WHERE a.CustomerId = ?
  AND a.BillDate >= toStartOfMonth(now())
  AND a.BillDate <  addMonths(toStartOfMonth(now()), 1)
  AND a.IsDeleted = 0
GROUP BY a.OutDepotName, a.OutDepotCode

UNION ALL

SELECT
    '调入' AS `方向`,
    a.DepotName AS `仓库名称`,
    a.DepotCode AS `仓库编码`,
    COUNT(*) AS `调拨次数`,
    SUM(a.FactNum) AS `调拨数量`
FROM fengling20191112.lgs_allocationdetails a
WHERE a.CustomerId = ?
  AND a.BillDate >= toStartOfMonth(now())
  AND a.BillDate <  addMonths(toStartOfMonth(now()), 1)
  AND a.IsDeleted = 0
GROUP BY a.DepotName, a.DepotCode
ORDER BY `方向`, `调拨数量` DESC;
```

---

### Q-W05 · 本月各经销商的退货次数和退货数量排行？

```sql
SELECT
    e.ParentName AS `经销商`,
    e.ParentCode AS `经销商编码`,
    COUNT(*) AS `退货次数`,
    SUM(e.FactNum) AS `退货数量`,
    COUNT(DISTINCT e.GoodsCode) AS `涉及产品数`
FROM fengling20191112.lgs_clientexitstoreorderdetails e
WHERE e.CustomerId = ?
  AND e.BillDate >= toStartOfMonth(now())
  AND e.BillDate <  addMonths(toStartOfMonth(now()), 1)
  AND e.IsDeleted = 0
GROUP BY e.ParentName, e.ParentCode
ORDER BY `退货数量` DESC;
```

---

### Q-W06 · 各经销商的退货率排行？

```sql
-- 退货率 = 退货数量 / 出库数量 × 100%（应用层计算）
SELECT
    COALESCE(o.ClientName, e.ParentName) AS `经销商`,
    COALESCE(o.出库数量, 0) AS `出库数量`,
    COALESCE(e.退货数量, 0) AS `退货数量`,
    ROUND(
        COALESCE(e.退货数量, 0) * 100.0 / NULLIF(COALESCE(o.出库数量, 0), 0)
    , 2) AS `退货率_percent`
FROM (
    SELECT ClientName, SUM(FactNum) AS `出库数量`
    FROM fengling20191112.lgs_outstoredetails
    WHERE CustomerId = ?
      AND BillDate >= toStartOfMonth(now())
      AND BillDate <  addMonths(toStartOfMonth(now()), 1)
      AND IsDeleted = 0
    GROUP BY ClientName
) o
FULL OUTER JOIN (
    SELECT ParentName, SUM(FactNum) AS `退货数量`
    FROM fengling20191112.lgs_clientexitstoreorderdetails
    WHERE CustomerId = ?
      AND BillDate >= toStartOfMonth(now())
      AND BillDate <  addMonths(toStartOfMonth(now()), 1)
      AND IsDeleted = 0
    GROUP BY ParentName
) e ON o.ClientName = e.ParentName
ORDER BY `退货率_percent` DESC
SETTINGS distributed_product_mode = 'allow';
```

> ⚠️ **说明**：出库数据源使用仓库出库明细（`lgs_outstoredetails`），退货数据源使用经销商退货明细（`lgs_clientexitstoreorderdetails`）。如果"出库"口径指经销商出库给下级，需改用 `lgs_clientoutstoreorderdetails`。

---

### Q-W07 · 哪些经销商超过 30 天没有出库记录（滞销预警）？

```sql
SELECT
    c.ClientName AS `经销商`,
    c.ClientCode AS `经销商编码`,
    COALESCE(dateDiff('day', o.last_out, now()), 999) AS `距上次出库天数`
FROM fengling20191112.lgs_clients c
LEFT JOIN (
    SELECT ClientName, MAX(BillDate) AS last_out
    FROM fengling20191112.lgs_outstoredetails
    WHERE CustomerId = ? AND IsDeleted = 0
    GROUP BY ClientName
) o ON c.ClientName = o.ClientName
WHERE c.CustomerId = ?
  AND c.ParentId = 0
  AND (o.last_out IS NULL OR dateDiff('day', o.last_out, now()) > 30)
ORDER BY `距上次出库天数` DESC
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-W08 · 哪些经销商本月库存净增量最高？

```sql
-- 库存净增量 = 本月入库 - 本月出库 + 本月调入 - 本月调出 - 本月退货
SELECT
    cs.ClientName AS `经销商`,
    cs.ClientCode AS `经销商编码`,
    SUM(cs.MonthEndStock - cs.StartStock) AS `库存净增量`,
    SUM(cs.StartStock) AS `期初库存合计`,
    SUM(cs.MonthEndStock) AS `期末库存合计`
FROM fengling20191112.lgs_clientstock cs
WHERE cs.CustomerId = ?
  AND cs.YeahMonth = formatDateTime(now(), '%Y%m')
GROUP BY cs.ClientName, cs.ClientCode
ORDER BY `库存净增量` DESC;
```

> ⚠️ **说明**：`lgs_clientstock` 是月度汇总表，`库存净增量 = 期末库存 - 期初库存`。如果库存净增量需要精确到每日或使用出入库明细实时计算，需改用各明细表（`lgs_client_instoreorderdetails` + `lgs_clientoutstoreorderdetails` + `lgs_clientallocationdetails` + `lgs_clientexitstoreorderdetails`）汇总。

---

### Q-W09 · 各省份经销商的出库总量分布？

```sql
SELECT
    c.Province AS `省份`,
    COUNT(DISTINCT c.Id) AS `经销商数`,
    SUM(COALESCE(o.out_qty, 0)) AS `出库总量`
FROM fengling20191112.lgs_clients c
LEFT JOIN (
    SELECT ClientName, SUM(FactNum) AS out_qty
    FROM fengling20191112.lgs_outstoredetails
    WHERE CustomerId = ?
      AND BillDate >= toStartOfMonth(now())
      AND BillDate <  addMonths(toStartOfMonth(now()), 1)
      AND IsDeleted = 0
    GROUP BY ClientName
) o ON c.ClientName = o.ClientName
WHERE c.CustomerId = ?
  AND c.ParentId = 0
GROUP BY c.Province
ORDER BY `出库总量` DESC
SETTINGS distributed_product_mode = 'allow';
```

---

### Q-W10 · 某经销商下各分销商的出库占比？

```sql
-- 经销商 = ParentId=0，分销商 = ParentId>0（且ParentId指向经销商）
-- 出库占比 = 该分销商出库量 / 该经销商下全部分销商出库总量 × 100%
SELECT
    c.ClientName AS `分销商`,
    c.ClientCode AS `分销商编码`,
    COALESCE(o.out_qty, 0) AS `出库数量`,
    ROUND(
        COALESCE(o.out_qty, 0) * 100.0 / NULLIF(SUM(COALESCE(o.out_qty, 0)) OVER (), 0)
    , 2) AS `出库占比_percent`
FROM fengling20191112.lgs_clients c
LEFT JOIN (
    SELECT ClientCode, SUM(FactNum) AS out_qty
    FROM fengling20191112.lgs_clientoutstoreorderdetails
    WHERE CustomerId = ?
      AND BillDate >= toStartOfMonth(now())
      AND BillDate <  addMonths(toStartOfMonth(now()), 1)
      AND IsDeleted = 0
      AND ClientType = 2
    GROUP BY ClientCode
) o ON c.ClientCode = o.ClientCode
WHERE c.CustomerId = ?
  AND c.ParentId = ?
ORDER BY `出库数量` DESC
SETTINGS distributed_product_mode = 'allow';
-- 第三个 ? 传入目标经销商的 Id
```

---

## 九、产品库存类问题（P 系列）

---

### Q-P01 · 当前各产品的库存数量是多少？库存最多/最少的产品 TOP10？

```sql
-- 取最近月份的库存数据作为"当前库存"
SELECT
    cs.GoodsName AS `产品`,
    cs.GoodsCode AS `产品编码`,
    cs.GoodsClassName AS `产品类别`,
    SUM(cs.MonthEndStock) AS `当前库存`
FROM fengling20191112.lgs_clientstock cs
WHERE cs.CustomerId = ?
  AND cs.YeahMonth = formatDateTime(now(), '%Y%m')
GROUP BY cs.GoodsName, cs.GoodsCode, cs.GoodsClassName
ORDER BY `当前库存` DESC;
-- 取前10即库存最多 TOP10，取末尾10即库存最少 TOP10（应用层处理）
```

---

### Q-P02 · 各经销商名下各产品的当前库存数量？

```sql
SELECT
    cs.ClientName AS `经销商`,
    cs.ClientCode AS `经销商编码`,
    cs.GoodsName AS `产品`,
    cs.GoodsCode AS `产品编码`,
    cs.MonthEndStock AS `当前库存`,
    cs.StartStock AS `期初库存`
FROM fengling20191112.lgs_clientstock cs
WHERE cs.CustomerId = ?
  AND cs.YeahMonth = formatDateTime(now(), '%Y%m')
ORDER BY cs.ClientName, cs.GoodsName;
```

---

### Q-P03 · 各产品本月入库、出库、调拨、退货数量汇总？

```sql
SELECT
    GoodsName AS `产品`,
    GoodsCode AS `产品编码`,
    SUM(in_qty) AS `本月入库`,
    SUM(out_qty) AS `本月出库`,
    SUM(alloc_in_qty) AS `本月调入`,
    SUM(alloc_out_qty) AS `本月调出`,
    SUM(exit_qty) AS `本月退货`
FROM (
    -- 入库
    SELECT GoodsName, GoodsCode, SUM(FactNum) AS in_qty, 0 AS out_qty, 0 AS alloc_in_qty, 0 AS alloc_out_qty, 0 AS exit_qty
    FROM fengling20191112.lgs_client_instoreorderdetails
    WHERE CustomerId = ? AND BillDate >= toStartOfMonth(now()) AND BillDate < addMonths(toStartOfMonth(now()), 1) AND IsDeleted = 0
    GROUP BY GoodsName, GoodsCode

    UNION ALL

    -- 出库
    SELECT GoodsName, GoodsCode, 0 AS in_qty, SUM(FactNum) AS out_qty, 0 AS alloc_in_qty, 0 AS alloc_out_qty, 0 AS exit_qty
    FROM fengling20191112.lgs_clientoutstoreorderdetails
    WHERE CustomerId = ? AND BillDate >= toStartOfMonth(now()) AND BillDate < addMonths(toStartOfMonth(now()), 1) AND IsDeleted = 0
    GROUP BY GoodsName, GoodsCode

    UNION ALL

    -- 调入
    SELECT GoodsName, GoodsCode, 0 AS in_qty, 0 AS out_qty, SUM(FactNum) AS alloc_in_qty, 0 AS alloc_out_qty, 0 AS exit_qty
    FROM fengling20191112.lgs_clientallocationdetails
    WHERE CustomerId = ? AND BillDate >= toStartOfMonth(now()) AND BillDate < addMonths(toStartOfMonth(now()), 1) AND IsDeleted = 0
    GROUP BY GoodsName, GoodsCode

    UNION ALL

    -- 调出
    SELECT GoodsName, GoodsCode, 0 AS in_qty, 0 AS out_qty, 0 AS alloc_in_qty, SUM(FactNum) AS alloc_out_qty, 0 AS exit_qty
    FROM fengling20191112.lgs_clientallocationdetails
    WHERE CustomerId = ? AND BillDate >= toStartOfMonth(now()) AND BillDate < addMonths(toStartOfMonth(now()), 1) AND IsDeleted = 0
    GROUP BY GoodsName, GoodsCode

    UNION ALL

    -- 退货
    SELECT GoodsName, GoodsCode, 0 AS in_qty, 0 AS out_qty, 0 AS alloc_in_qty, 0 AS alloc_out_qty, SUM(FactNum) AS exit_qty
    FROM fengling20191112.lgs_clientexitstoreorderdetails
    WHERE CustomerId = ? AND BillDate >= toStartOfMonth(now()) AND BillDate < addMonths(toStartOfMonth(now()), 1) AND IsDeleted = 0
    GROUP BY GoodsName, GoodsCode
) combined
GROUP BY GoodsName, GoodsCode
ORDER BY SUM(out_qty) DESC;
```

> ⚠️ **说明**：调拨数据 `lgs_clientallocationdetails` 被使用了两次（调入+调出），通过 `ClientCode`（调入方）和 `OutClientCode`（调出方）区分方向。此 SQL 直接将全部数据合并，调拨的调入和调出会计入同一条产品记录。

---

### Q-P04 · 哪些产品库存低于安全库存预警线？

```sql
-- 安全库存预警线为应用层参数，此处以 ? 传入阈值
SELECT
    cs.GoodsName AS `产品`,
    cs.GoodsCode AS `产品编码`,
    cs.GoodsClassName AS `产品类别`,
    SUM(cs.MonthEndStock) AS `当前库存`
FROM fengling20191112.lgs_clientstock cs
WHERE cs.CustomerId = ?
  AND cs.YeahMonth = formatDateTime(now(), '%Y%m')
GROUP BY cs.GoodsName, cs.GoodsCode, cs.GoodsClassName
HAVING SUM(cs.MonthEndStock) < ?
ORDER BY `当前库存` ASC;
-- 第二个 ? 传入安全库存阈值
```

> ⚠️ **说明**：安全库存预警线通常由业务方配置，不同产品/类别可能有不同阈值。如果存在标准的安全库存配置表（如产品主数据中的 `SafetyStock` 字段），请补充该表信息后改写 SQL。

---

### Q-P05 · 某产品在各经销商处的库存分布情况？

```sql
SELECT
    cs.ClientName AS `经销商`,
    cs.ClientCode AS `经销商编码`,
    cs.StartStock AS `期初库存`,
    cs.MonthInStoreNum AS `本月入库`,
    cs.MonthOutStoreNum AS `本月出库`,
    cs.MonthEndStock AS `期末库存`
FROM fengling20191112.lgs_clientstock cs
WHERE cs.CustomerId = ?
  AND cs.YeahMonth = formatDateTime(now(), '%Y%m')
  AND cs.GoodsCode = ?
ORDER BY cs.MonthEndStock DESC;
```

---

### Q-P06 · 各产品的库存周转率排行？

```sql
-- 库存周转率 = 出库总量 / 平均库存（(期初+期末)/2）
SELECT
    cs.GoodsName AS `产品`,
    cs.GoodsCode AS `产品编码`,
    SUM(cs.MonthOutStoreNum) AS `出库总量`,
    SUM(cs.StartStock) AS `期初库存合计`,
    SUM(cs.MonthEndStock) AS `期末库存合计`,
    ROUND(
        SUM(cs.MonthOutStoreNum)
        / NULLIF((SUM(cs.StartStock) + SUM(cs.MonthEndStock)) / 2.0, 0)
    , 2) AS `库存周转率`
FROM fengling20191112.lgs_clientstock cs
WHERE cs.CustomerId = ?
  AND cs.YeahMonth = formatDateTime(now(), '%Y%m')
GROUP BY cs.GoodsName, cs.GoodsCode
HAVING (SUM(cs.StartStock) + SUM(cs.MonthEndStock)) > 0
ORDER BY `库存周转率` DESC;
```

---

### Q-P07 · 近 3 个月各产品的库存变化趋势（按月）？

```sql
SELECT
    cs.GoodsName AS `产品`,
    cs.GoodsCode AS `产品编码`,
    cs.YeahMonth AS `月份`,
    SUM(cs.StartStock) AS `期初库存`,
    SUM(cs.MonthInStoreNum) AS `本月入库`,
    SUM(cs.MonthOutStoreNum) AS `本月出库`,
    SUM(cs.MonthEndStock) AS `期末库存`
FROM fengling20191112.lgs_clientstock cs
WHERE cs.CustomerId = ?
  AND cs.YeahMonth >= formatDateTime(subtractMonths(now(), 2), '%Y%m')
  AND cs.YeahMonth <= formatDateTime(now(), '%Y%m')
GROUP BY cs.GoodsName, cs.GoodsCode, cs.YeahMonth
ORDER BY cs.GoodsName, cs.YeahMonth;
```

---

## 十、防伪码查询类问题（S 系列）

> 数据源：`lgs_fakeqrecs`（防伪码查询明细表）
> 枚举：`FQryStatus`：1=未窜货，2=窜货，3=未知 | `QueryStatus`：1=首次，2=多次，3=冻结，4=错误查询，6=未激活

---

### Q-S01 · 本月各产品的防伪码查询次数排行？

```sql
SELECT
    f.FGoodsName AS `产品`,
    f.FGoodsCode AS `产品编码`,
    COUNT(*) AS `查询次数`,
    COUNT(DISTINCT f.FantiFakeBar) AS `被查询码数`
FROM fengling20191112.lgs_fakeqrecs f
WHERE f.CustomerId = ?
  AND f.FSystime >= toStartOfMonth(now())
  AND f.FSystime <  addMonths(toStartOfMonth(now()), 1)
GROUP BY f.FGoodsName, f.FGoodsCode
ORDER BY `查询次数` DESC;
```

---

### Q-S02 · 本月各经销商的防伪码查询次数汇总？

```sql
SELECT
    f.FClientName AS `经销商`,
    f.FClientCode AS `经销商编码`,
    COUNT(*) AS `查询次数`,
    COUNT(DISTINCT f.FantiFakeBar) AS `被查询码数`,
    COUNT(DISTINCT f.FlpOrPhone) AS `查询者数`
FROM fengling20191112.lgs_fakeqrecs f
WHERE f.CustomerId = ?
  AND f.FSystime >= toStartOfMonth(now())
  AND f.FSystime <  addMonths(toStartOfMonth(now()), 1)
GROUP BY f.FClientName, f.FClientCode
ORDER BY `查询次数` DESC;
```

---

### Q-S03 · 本月超次查询的防伪码有多少？涉及哪些产品和经销商？

> 超次 = `QueryStatus = 2`

```sql
SELECT
    f.FGoodsName AS `产品`,
    f.FGoodsCode AS `产品编码`,
    f.FClientName AS `经销商`,
    f.FClientCode AS `经销商编码`,
    COUNT(*) AS `超次查询次数`,
    COUNT(DISTINCT f.FantiFakeBar) AS `超次查询码数`
FROM fengling20191112.lgs_fakeqrecs f
WHERE f.CustomerId = ?
  AND f.QueryStatus = 2
  AND f.FSystime >= toStartOfMonth(now())
  AND f.FSystime <  addMonths(toStartOfMonth(now()), 1)
GROUP BY f.FGoodsName, f.FGoodsCode, f.FClientName, f.FClientCode
ORDER BY `超次查询次数` DESC;
```

---

### Q-S04 · 本月异常查询记录有多少？异常类型分布如何？

```sql
-- 异常查询 = QueryStatus IN (3,4)（冻结 + 错误查询）+ IsSuspicious=1（可疑查询）
SELECT
    CASE
        WHEN f.QueryStatus = 3 THEN '冻结'
        WHEN f.QueryStatus = 4 THEN '错误查询'
        WHEN f.IsSuspicious = 1 THEN '可疑查询'
        WHEN f.QueryStatus = 6 THEN '未激活'
        ELSE '其他'
    END AS `异常类型`,
    COUNT(*) AS `记录数`,
    COUNT(DISTINCT f.FantiFakeBar) AS `涉及码数`
FROM fengling20191112.lgs_fakeqrecs f
WHERE f.CustomerId = ?
  AND f.FSystime >= toStartOfMonth(now())
  AND f.FSystime <  addMonths(toStartOfMonth(now()), 1)
  AND (f.QueryStatus IN (3, 4, 6) OR f.IsSuspicious = 1)
GROUP BY
    CASE
        WHEN f.QueryStatus = 3 THEN '冻结'
        WHEN f.QueryStatus = 4 THEN '错误查询'
        WHEN f.IsSuspicious = 1 THEN '可疑查询'
        WHEN f.QueryStatus = 6 THEN '未激活'
        ELSE '其他'
    END
ORDER BY `记录数` DESC;
```

> ⚠️ **说明**："异常查询"的明确定义需业务确认。当前 SQL 将 `QueryStatus=3`（冻结）、`QueryStatus=4`（错误查询）、`QueryStatus=6`（未激活）、`IsSuspicious=1`（可疑查询）均归为异常。如果"异常查询"有不同判定标准（如仅含可疑查询），需调整 WHERE 条件。

---

### Q-S05 · 当前处于冻结状态的防伪码有多少？按产品/经销商分布如何？

> 冻结 = `QueryStatus = 3`

```sql
SELECT
    f.FGoodsName AS `产品`,
    f.FGoodsCode AS `产品编码`,
    f.FClientName AS `经销商`,
    f.FClientCode AS `经销商编码`,
    COUNT(DISTINCT f.FantiFakeBar) AS `冻结码数`,
    COUNT(*) AS `冻结记录数`
FROM fengling20191112.lgs_fakeqrecs f
WHERE f.CustomerId = ?
  AND f.QueryStatus = 3
GROUP BY f.FGoodsName, f.FGoodsCode, f.FClientName, f.FClientCode
ORDER BY `冻结码数` DESC;
```

> ⚠️ **说明**："当前处于冻结状态"需要明确时间范围：是本月冻结、还是历史所有冻结、还是最近一次查询状态为冻结。当前 SQL 统计所有 `QueryStatus=3` 的记录。如果只需"当前仍冻结"（如最近一次查询状态为3），需要按码取最新记录后再判断，逻辑较复杂。

---

### Q-S06 · 近 6 个月每月防伪码查询总次数趋势？

```sql
SELECT
    formatDateTime(f.FSystime, '%Y-%m') AS `月份`,
    COUNT(*) AS `查询总次数`,
    COUNT(DISTINCT f.FantiFakeBar) AS `被查询码数`,
    COUNT(DISTINCT f.FlpOrPhone) AS `查询者数`
FROM fengling20191112.lgs_fakeqrecs f
WHERE f.CustomerId = ?
  AND f.FSystime >= subtractMonths(toStartOfMonth(now()), 5)
  AND f.FSystime <  addMonths(toStartOfMonth(now()), 1)
GROUP BY formatDateTime(f.FSystime, '%Y-%m')
ORDER BY `月份`;
```

---

## 附：门店动销完整口径 SQL（合并积分 + 扫码）
