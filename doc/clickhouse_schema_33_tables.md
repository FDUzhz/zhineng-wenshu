# ClickHouse 数据库表结构文档

> **数据库**: `fengling20191112` @ `150.158.239.105:8123`
> **ClickHouse 版本**: 25.3.3.42
> **表总数**: 9898（Distributed 4949 + `_local` MergeTree 4949）
> **有注释的核心业务表**: 33 张
> **导出日期**: 2026-07-27

---

## 目录

- [1. 会员体系](#1-会员体系)
- [2. 首购体系](#2-首购体系)
- [3. 扫码体系](#3-扫码体系)
- [4. 活动体系](#4-活动体系)
- [5. 积分体系](#5-积分体系)
- [6. 导购体系](#6-导购体系)
- [7. 订单体系](#7-订单体系)
- [8. 积分商城](#8-积分商城)
- [9. 礼品/核销](#9-礼品核销)
- [10. 标签体系](#10-标签体系)
- [11. 经销商/门店（蜂铃端）](#11-经销商门店蜂铃端)
- [12. 经销商/门店（物流端）](#12-经销商门店物流端)
- [13. 仓库/物流](#13-仓库物流)
- [14. 防伪查询](#14-防伪查询)

---

## 1. 会员体系

### 1.1 `mka_memberses` — 会员主表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 会员ID |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `IsDeleted` | Nullable(UInt8) | 软删除: 0=未删, 1=已删 |
| `OrgnizationId` | Nullable(Int32) | 组织ID |
| `CreatedById` | Nullable(Int32) | 创建人ID |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |
| `UpdatedById` | Nullable(Int32) | 更新人ID |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |
| `UpdatedTime` | Nullable(DateTime64(6)) | 更新时间 |
| `ConcurrencyStamp` | Nullable(String) | 并发锁(乐观锁) |
| `ExtendFields` | Nullable(String) | 扩展字段(JSON) |
| `Phone` | Nullable(String) | 会员手机号 |
| `Name` | Nullable(String) | 会员姓名 |
| `MemberStatic` | Nullable(Int32) | 会员状态: 0=正常, 1=潜在, 2=禁用 |
| `Sex` | Nullable(Int32) | 性别: 0=未知, 1=男, 2=女 |
| `BirthDate` | Nullable(DateTime64(6)) | 出生日期 |
| `ProvinceCode` | Nullable(String) | 省份编号 |
| `CityCode` | Nullable(String) | 城市编号 |
| `AreaCode` | Nullable(String) | 区域编号 |
| `StreetCode` | Nullable(String) | 街道编号 |
| `PrivoinceName` | Nullable(String) | 省份 |
| `City` | Nullable(String) | 城市 |
| `AreaName` | Nullable(String) | 区域 |
| `StreetName` | Nullable(String) | 街道 |
| `Address` | Nullable(String) | 地址 |
| `Email` | Nullable(String) | 邮箱 |
| `NickName` | Nullable(String) | 昵称 |
| `AvatarUrl` | Nullable(String) | 头像URL |
| `TotalPoints` | Nullable(Int32) | 历史总积分 |
| `UsePoints` | Nullable(Int32) | 已用积分 |
| `ClientCode` | Nullable(String) | 经销商编号 |
| `ClientName` | Nullable(String) | 经销商名称 |
| `DistributorID` | Nullable(Int32) | 分销商Id |
| `DistributorCode` | Nullable(String) | 分销商编码 |
| `DistributorName` | Nullable(String) | 分销商名称 |
| `StoreCode` | Nullable(String) | 门店编号 |
| `StoreName` | Nullable(String) | 门店名称 |
| `OpenId` | Nullable(String) | 微信OpenId |
| `PromoterUserId` | Nullable(Int32) | 归属导购ID,关联Promoter表 |
| `PullNewPoints` | Nullable(Int32) | 拉新积分 |
| `PullNewPromoterId` | Nullable(Int32) | 拉新导购ID,关联Promoter表 |
| `PullNewState` | Nullable(Int32) | 拉新状态: 1=未扫码, 2=拉新成功, 3=拉新失败 |
| `IDCardNo` | Nullable(String) | 身份证号码 |
| `Occupation` | Nullable(String) | 职业 |
| `MemberIndustry` | Nullable(Int32) | 选择的所属行业 |
| `ActivityId` | Nullable(String) | 活动ID |
| `ActivityType` | Nullable(Int8) | 活动类型: 1=抽奖, 2=满赠, 3=导购抽奖, 4=送礼, 5=导购开新客, 7=抽奖循环 |
| `SourceType` | Nullable(Int8) | 注册来源: 0=活动链接, 1=导购精灵, 2=H5注册, 3=导购开新客, 4=接受分享注册, 5=接受分享授权, 6=微码一物一码, 7=微信一物一码, 8=其它, 9=外部导入, 10=导购码, 11=门店码, 12=品牌开新客, 13=小程序注册 |
| `StoreId` | Nullable(Int32) | 门店Id |
| `ClientId` | Nullable(Int32) | 经销商Id |
| `PromoterName` | Nullable(String) | 归属导购名称 |
| `ChannelSource` | Nullable(String) | 渠道来源 |
| `AreaNumber` | Nullable(String) | 区号 |
| `ChannelQrCodeId` | Nullable(String) | 渠道二维码id |
| `UnionId` | Nullable(String) | UnionId |

**关键规则**: 可用积分 = `TotalPoints - UsePoints`

---

### 1.2 `mka_member_different_store_record` — 会员异店扫码明细表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 主键ID |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `IsDeleted` | Nullable(UInt8) | 软删除 |
| `CreatedById` | Nullable(Int32) | 创建人ID |
| `CreatedByName` | Nullable(String) | 创建人 |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |
| `UpdatedById` | Nullable(Int32) | 更新人ID |
| `UpdatedByName` | Nullable(String) | 更新人 |
| `UpdatedTime` | Nullable(DateTime64(6)) | 更新时间 |
| `MemberId` | Nullable(Int32) | 会员id |
| `MemberName` | Nullable(String) | 会员姓名 |
| `MemberPhone` | Nullable(String) | 会员手机号 |
| `MemberStoreId` | Nullable(Int32) | 会员所属门店id |
| `MemberStoreCode` | Nullable(String) | 会员所属门店编码 |
| `MemberStoreName` | Nullable(String) | 会员所属门店名称 |
| `IntegralCode` | Nullable(String) | 积分码 |
| `ScanCodeTime` | Nullable(DateTime) | 扫码时间 |
| `Location` | Nullable(String) | 定位位置 |
| `IntegralScene` | Nullable(Int8) | 积分场景 |
| `StoreId` | Nullable(Int32) | 码出库门店id |
| `StoreCode` | Nullable(String) | 码出库门店编码 |
| `StoreName` | Nullable(String) | 码出库门店名称 |
| `DistributorId` | Nullable(Int32) | 码出库分销商Id |
| `DistributorCode` | Nullable(String) | 码出库分销商编号 |
| `DistributorName` | Nullable(String) | 码出库分销商名称 |
| `ClientId` | Nullable(Int32) | 码出库经销商Id |
| `ClientCode` | Nullable(String) | 码出库经销商编号 |
| `ClientName` | Nullable(String) | 码出库经销商名称 |
| `GoodsId` | Nullable(Int32) | 产品ID |
| `GoodsCode` | Nullable(String) | 产品编号 |
| `GoodsName` | Nullable(String) | 产品名称 |
| `Remark` | Nullable(String) | 备注 |
| `BatchCode` | Nullable(String) | 批次号 |
| `ClientProvinceId` | Nullable(String) | 出库经销商所属省份Id |
| `ClientProvinceName` | Nullable(String) | 出库经销商所属省份名称 |
| `ClientCityId` | Nullable(String) | 出库经销商所属城市Id |
| `ClientCityName` | Nullable(String) | 出库经销商所属城市名称 |
| `Address` | Nullable(String) | 扫码地址 |
| `MemberDistributorId` | Nullable(Int32) | 会员所属分销商id |
| `MemberDistributorCode` | Nullable(String) | 会员所属分销商编码 |
| `MemberDistributorName` | Nullable(String) | 会员所属分销商名称 |
| `MemberClientId` | Nullable(Int32) | 会员所属经销商id |
| `MemberClientCode` | Nullable(String) | 会员所属经销商编码 |
| `MemberClientName` | Nullable(String) | 会员所属经销商名称 |
| `MemberPromoterId` | Nullable(Int32) | 会员所属导购Id |
| `MemberPromoterPhone` | Nullable(String) | 会员所属导购手机号 |
| `MemberPromoterName` | Nullable(String) | 会员归属导购姓名 |

**业务规则**: 当会员扫码门店 ≠ 绑定门店时产生记录，用于窜货分析和渠道管理。

---

### 1.3 `mka_member_ownership_record` — 会员归属变更明细表

| 列名 | 类型 | 注释 |
|------|------|------|
| `RecordId` | Int32 | 记录主键 |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `IsDeleted` | Nullable(UInt8) | 软删除: 0=未删, 1=已删 |
| `CreatedById` | Nullable(Int32) | 创建人ID |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |
| `MemberId` | Nullable(Int32) | 会员ID(关联mka_memberses) |
| `Content` | Nullable(String) | 变更内容(JSON,含新旧渠道值) |

---

## 2. 首购体系

### 2.1 `fls_firstbuy_member` — 首购会员记录表

| 列名 | 类型 | 注释 |
|------|------|------|
| `BuyId` | String | 明细ID |
| `FansId` | Nullable(String) | 粉丝ID |
| `MemberId` | Nullable(Int32) | 会员ID |
| `CodeClientId` | Nullable(Int32) | 码所属经销商Id |
| `CodeClientCode` | Nullable(String) | 码所属经销商编码 |
| `CodeClientName` | Nullable(String) | 码所属经销商名称 |
| `CodeDistributorId` | Nullable(Int32) | 码所属分销商Id |
| `CodeDistributorCode` | Nullable(String) | 码所属分销商编码 |
| `CodeStoreId` | Nullable(Int32) | 码所属门店Id |
| `CodeStoreCode` | Nullable(String) | 码所属门店编码 |
| `CodeStoreName` | Nullable(String) | 码所属门店名称 |
| `CodeDistributorName` | Nullable(String) | 码所属分销商名称 |
| `GoodsId` | Nullable(Int32) | 产品ID |
| `GoodsCode` | Nullable(String) | 产品编号 |
| `GoodsName` | Nullable(String) | 产品名称 |
| `Code` | Nullable(String) | 产品码 |
| `SourceType` | Nullable(Int32) | 首购来源类型: 0=积分, 1=协助积分, 10=活动V1, 20=活动V2 |
| `SourceId` | Nullable(String) | 首购来源Id |
| `ActivityId` | Nullable(String) | 首购来源活动Id |
| `ActivityName` | Nullable(String) | 首购来源活动名称 |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `IsEnabled` | Nullable(Int8) | 是否启用 |
| `CreatedBy` | Nullable(Int32) | 创建人 |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `CreatedAt` | Nullable(DateTime) | 创建日期 |
| `UpdatedBy` | Nullable(Int32) | 更新人 |
| `UpdatedByName` | Nullable(String) | 最后更新人姓名 |
| `UpdatedAt` | Nullable(DateTime) | 最后更新日期 |
| `WechatType` | Nullable(Int8) | OpenId来源: 0=未知, 1=公众号, 2=小程序, 3=企业微信, 4=H5指纹码 |
| `WxOpenId` | Nullable(String) | 微信openId |
| `ProvinceCode` | Nullable(String) | 省编码 |
| `ProvinceName` | Nullable(String) | 省名称 |
| `CityCode` | Nullable(String) | 城市编码 |
| `CityName` | Nullable(String) | 城市名称 |
| `AreaCode` | Nullable(String) | 地区编码 |
| `AreaName` | Nullable(String) | 地区名称 |
| `StreetCode` | Nullable(String) | 街道编码 |
| `StreetName` | Nullable(String) | 街道名称 |
| `Address` | Nullable(String) | GPS解析地址 |
| `Gps` | Nullable(String) | GPS |

**业务规则**:
- 一个会员(MemberId)理论上只有一条首购记录，实际可能多条
- 查会员首购信息时，优先按 `MIN(CreatedAt)` 去重
- 首购判断 **只能** 用此表，禁止从扫码表或活动表推断

---

## 3. 扫码体系

### 3.1 `afe_scanqrcode_record` — 扫码记录表

| 列名 | 类型 | 注释 |
|------|------|------|
| `RecordId` | String | 记录ID |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `QrcodeType` | Nullable(String) | 码类型: AntiFake=防伪码, CodePackage=码包, Logistics=物流码 |
| `QrCode` | Nullable(String) | 二维码 |
| `SenceType` | Nullable(String) | 场景类型: Customer=消费者扫码, Promoter=导购扫码 |
| `StrategyId` | Nullable(String) | 策略ID |
| `StrategyName` | Nullable(String) | 策略名称 |
| `GoodsId` | Nullable(Int32) | 产品ID |
| `GoodsCode` | Nullable(String) | 产品编码 |
| `GoodsName` | Nullable(String) | 产品名称 |
| `UserType` | Nullable(String) | 用户类型 |
| `UserId` | Nullable(Int32) | 会员ID |
| `UserName` | Nullable(String) | 姓名 |
| `Mobile` | Nullable(String) | 手机号 |
| `WechatType` | Nullable(Int8) | OpenId来源: 0=未知, 1=公众号, 2=小程序, 3=企业微信, 4=H5指纹码 |
| `OpenId` | Nullable(String) | 微信OpenId |
| `NickName` | Nullable(String) | 昵称 |
| `HeadImage` | Nullable(String) | 头像地址 |
| `ActivityId` | Nullable(String) | 活动ID |
| `Gps` | Nullable(String) | GPS定位 |
| `Location` | Nullable(String) | GPS解析出的地址 |
| `ClientId` | Nullable(Int32) | 渠道ID |
| `Province` | Nullable(String) | 省名称 |
| `City` | Nullable(String) | 市名称 |
| `Region` | Nullable(String) | 区名称 |
| `DistributorId` | Nullable(Int32) | 分销商Id |
| `DistributorCode` | Nullable(String) | 分销商编号 |
| `DistributorName` | Nullable(String) | 分销商名称 |
| `ClientCode` | Nullable(String) | 经销商编号 |
| `ClientName` | Nullable(String) | 渠道名称 |
| `ClientProvinceId` | Nullable(String) | 经销商省ID |
| `ClientProvinceName` | Nullable(String) | 渠道省份 |
| `ClientCityId` | Nullable(String) | 经销商市ID |
| `ClientCityName` | Nullable(String) | 渠道城市 |
| `StoreId` | Nullable(Int32) | 门店ID |
| `BatchCode` | Nullable(String) | 批次号 |
| `StoreCode` | Nullable(String) | 门店编码 |
| `StoreName` | Nullable(String) | 门店名称 |
| `Remark` | Nullable(String) | 备注 |
| `IsFleeing` | Nullable(Int8) | 是否窜货: 0=否, 1=是 |
| `IsChannelAwarded` | Nullable(Int8) | 是否奖励渠道: 0=消费者积分, 1=奖励渠道 |
| `Status` | Nullable(Int8) | 进度状态 |
| `IsEnabled` | Nullable(Int8) | 是否启用 |
| `CreatedBy` | Nullable(Int32) | 创建人 |
| `CreatedAt` | Nullable(DateTime) | 创建时间 |
| `UpdatedBy` | Nullable(Int32) | 最后更新人 |
| `UpdatedAt` | Nullable(DateTime) | 最后更新日期 |

**业务规则**:
- `IsChannelAwarded = 0` → 消费者积分扫码（动销相关）
- `IsChannelAwarded = 1` → 渠道奖励扫码
- `IsFleeing = 1` → 窜货
- **禁止**用此表判断首购或复购（扫码 ≠ 购买）

---

## 4. 活动体系

### 4.1 `afe_activity` — 活动主表

| 列名 | 类型 | 注释 |
|------|------|------|
| `ActivityId` | String | 活动ID |
| `ActivityName` | Nullable(String) | 活动名称 |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `Description` | Nullable(String) | 描述 |
| `FlowId` | Nullable(String) | 流程方案ID |
| `TemplateId` | Nullable(String) | 模板ID |
| `Category` | Nullable(String) | 活动类别: 0=通用, 1=抽奖, 2=送礼, 3=满赠, 4=裂变, 5=积分送礼阶梯, 6=件数送礼阶梯, 7=积分抽奖循环, 8=件数抽奖循环 |
| `BeginTime` | Nullable(DateTime) | 活动开始时间 |
| `EndTime` | Nullable(DateTime) | 活动结束时间 |
| `RedeemBeginTime` | Nullable(DateTime) | 兑奖开始日 |
| `RedeemEndTime` | Nullable(DateTime) | 兑奖截止日 |
| `ActivityRule` | Nullable(String) | 活动规则 |
| `TotalParticipateLimit` | Nullable(Int32) | 单人参与次数 |
| `DailyParticipateLimit` | Nullable(Int32) | 单人每日参与限制 |
| `PromotionImage` | Nullable(String) | 宣传图 |
| `ActivityMode` | Nullable(Int8) | 活动方式(H5/MinApp) |
| `AuditType` | Nullable(Int32) | 审计方式 |
| `TermDay` | Nullable(Int32) | 新客注册期限 |
| `QrCodeRule` | Nullable(Int8) | 条件规则（1.根据产品出入库信息关联 2.根据码包关联） |
| `QrCodeLevel` | Nullable(Int8) | 码等级 (1 营销码1级 2 营销码箱码 3 物流码1级 4 物流码2级 5 物流码3级) |
| `QrcodeType` | Nullable(String) | 营销码类型 |
| `QrcodeSearch` | Nullable(String) | 营销码搜索条件 |
| `FlowSuitableTarget` | Nullable(String) | 流程适用对象: Customer=消费者, Promoter=导购, Dealer=经销商, Distributor=分销商 |
| `SuitableTarget` | Nullable(String) | 参与对象类型: Customer=消费者, Channel=渠道 |
| `IsSupportRange` | Nullable(Int8) | 是否支持活动范围 |
| `IsFission` | Nullable(Int8) | 是否开启分享 |
| `IsAdditionalStrategy` | Nullable(Int8) | 是否补充策略 |
| `IsSupportForm` | Nullable(Int8) | 是否支持表单 |
| `IsShowPromotionImage` | Nullable(Int8) | 是否展示宣传图 |
| `Sequence` | Nullable(Int32) | 优先级排序 |
| `ExtendFields` | Nullable(String) | 扩展栏位(JSON) |
| `Status` | Nullable(Int8) | 活动状态: 1=未发布, 2=未开始, 3=进行中, 4=已暂停, 5=已取消, 6=已失效 |
| `IsEnabled` | Nullable(Int8) | 是否启用 |
| `CreatedBy` | Nullable(Int32) | 创建人 |
| `CreatedAt` | Nullable(DateTime) | 创建时间 |
| `CreatedByName` | Nullable(String) | 创建人名称 |
| `UpdatedBy` | Nullable(Int32) | 最后更新人 |
| `UpdatedAt` | Nullable(DateTime) | 最后更新日期 |
| `UpdatedByName` | Nullable(String) | 更新人名称 |
| `ContactPhoneNumber` | Nullable(String) | 活动联系人手机号 逗号分割 |
| `ParticipantNumber` | Nullable(Int32) | 累计参与人数 |
| `ParticipantCount` | Nullable(Int32) | 累计参与次数 |

### 4.2 `afe_activity_record` — 活动参与记录表

| 列名 | 类型 | 注释 |
|------|------|------|
| `RecordId` | String | 关联ID |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `ActivityId` | Nullable(String) | 活动ID |
| `StrategyId` | Nullable(String) | 策略ID |
| `WechatType` | Nullable(Int8) | OpenId来源: 0=未知, 1=公众号, 2=小程序, 3=企业微信, 4=H5指纹码 |
| `OpenId` | Nullable(String) | OpenId |
| `NickName` | Nullable(String) | 昵称 |
| `HeadImage` | Nullable(String) | 头像地址 |
| `Qrcode` | Nullable(String) | 营销码 |
| `AntiFakeCode` | Nullable(String) | 防伪码 |
| `GoodsId` | Nullable(Int32) | 码的产品ID |
| `GoodsCode` | Nullable(String) | 码的产品编码 |
| `GoodsName` | Nullable(String) | 码相关产品 |
| `ParticipantId` | Nullable(Int32) | 参与者ID |
| `ParticipantName` | Nullable(String) | 参与者姓名 |
| `ParticipantMobile` | Nullable(String) | 参与者手机号 |
| `AwardTarget` | Nullable(String) | 奖励对象类型: Customer=消费者, Promoter=导购, Dealer=经销商, Distributor=分销商 |
| `TargetId` | Nullable(Int32) | 奖励对象ID |
| `TargetName` | Nullable(String) | 奖励对象姓名 |
| `TargetMobile` | Nullable(String) | 奖励对象手机号 |
| `AwardId` | Nullable(String) | 奖项ID |
| `AwardName` | Nullable(String) | 奖项名称 |
| `IpAddress` | Nullable(String) | IP地址 |
| `Gps` | Nullable(String) | Gps位置 |
| `Province` | Nullable(String) | 省份 |
| `City` | Nullable(String) | 城市 |
| `Region` | Nullable(String) | 区 |
| `Street` | Nullable(String) | 街道 |
| `Location` | Nullable(String) | 定位位置 |
| `StoreId` | Nullable(Int32) | 门店ID |
| `StoreCode` | Nullable(String) | 所属门店编码 |
| `StoreName` | Nullable(String) | 所属门店名称 |
| `ClientId` | Nullable(Int32) | 所属经销商ID |
| `ClientCode` | Nullable(String) | 所属经销商编码 |
| `ClientName` | Nullable(String) | 所属经销商名称 |
| `DistributorId` | Nullable(Int32) | 所属分销商ID |
| `DistributorCode` | Nullable(String) | 所属分销商编号 |
| `DistributorName` | Nullable(String) | 所属分销商名称 |
| `Status` | Nullable(Int8) | 中奖状态: 0=未中奖, 1=已中奖 |
| `Remark` | Nullable(String) | 备注 |
| `IsFleeing` | Nullable(Int8) | 是否窜货: 0=否, 1=是 |
| `IsRebate` | Nullable(Int8) | 是否返利记录: 0=正常参与, 1=返利 |
| `DependencyId` | Nullable(String) | 依赖ID |
| `IsEnabled` | Nullable(Int8) | 是否启用 |
| `CreatedBy` | Nullable(Int32) | 创建人 |
| `CreatedAt` | Nullable(DateTime) | 创建日期 |
| `UpdatedBy` | Nullable(Int32) | 最后更新人 |
| `UpdatedAt` | Nullable(DateTime) | 最后更新日期 |
| `StrategyName` | Nullable(String) | 策略名称 |
| `CreatedByName` | Nullable(String) | 创建人名 |
| `UpdatedByName` | Nullable(String) | 更新人名 |
| `RebateMode` | Nullable(Int8) | 返利模式: 0=活动参与者, 1=关联店长, 2=关联导购, 3=关联门店, 4=关联经销商, 5=关联分销商 |
| `NeedAudit` | Nullable(Int32) | 是否需要审核 |

**业务规则**:
- ⚠️ `ParticipantId` 的含义取决于 `afe_activity.SuitableTarget`：
  - `Customer` → `mka_memberses.Id` (会员ID)
  - `Promoter` → `mka_promoters.Id` (导购ID)
  - 其他 → 店长/经销商/门店/分销商ID
- 统计活动参与数据时 **必须排除返利记录**: `(IsRebate = 0 OR IsRebate IS NULL)`

---

### 4.3 `afe_activity_award` — 活动中奖明细表

| 列名 | 类型 | 注释 |
|------|------|------|
| `UniqueId` | String | 关联ID |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `ActivityId` | Nullable(String) | 活动ID |
| `RecordId` | Nullable(String) | 记录ID |
| `AwardId` | Nullable(String) | 奖项ID |
| `AwardType` | Nullable(String) | 奖项类别: Lottery=抽奖, Presents=送礼, Comfort=安慰奖, Sharer=分享者奖励, SharingRecipient=分享接收者奖励 |
| `DetailId` | Nullable(String) | 奖项明细ID |
| `PrizeId` | Nullable(String) | 奖品ID (根据prizeSubType切换对应的关联表主键) |
| `PrizeCode` | Nullable(String) | 奖品代码 |
| `PrizeName` | Nullable(String) | 奖品名称 |
| `SenceType` | Nullable(Int8) | 奖品场景类型: 1=营销活动, 2=积分商城 |
| `PrizeType` | Nullable(String) | 奖项类别 |
| `PrizeSubType` | Nullable(Int8) | 奖品子类型: 1=外购实物, 2=定额红包, 3=随机红包, 5=企业产品, 6=流量, 7=话费, 8=优惠券, 9=积分, 10=微盟优惠券, 11=有赞优惠券, 12=活动权益, 13=门店积分, 14=扫码产品, 15=券码, 16=卡号卡密 |
| `ImageUrl` | Nullable(String) | 奖品图片 |
| `UnitPrice` | Nullable(Decimal(35, 2)) | 奖品单价 |
| `Quantity` | Nullable(Int32) | 发放数量 |
| `PayAmount` | Nullable(Decimal(35, 6)) | 支付金额 |
| `Amount` | Nullable(Decimal(35, 6)) | 金额 |
| `Value` | Nullable(Int32) | 奖品值 |
| `TotalAmount` | Nullable(Decimal(35, 6)) | 奖品总额 |
| `RedeemMode` | Nullable(String) | 兑礼方式: SelfExtract=门店自提, CompanyPost=公司邮寄, DirectExchange=直接兑换, RedPacketWithdrawal=红包提现 |
| `IssuanceMethod` | Nullable(String) | 发放方式 |
| `RedeemRemark` | Nullable(String) | 兑礼说明 |
| `OrderId` | Nullable(Int32) | 订单ID |
| `OrderNo` | Nullable(String) | 订单编号 |
| `ReceiveCode` | Nullable(String) | 核销码 |
| `Remark` | Nullable(String) | 备注 |
| `Status` | Nullable(Int8) | 状态: 0=待生效, 1=待领取/未使用, 2=已兑换/已到账/已领取, 3=已发货, 4=领取失败, 5=过期 |
| `IsEnabled` | Nullable(Int8) | 是否启用 |
| `CreatedBy` | Nullable(Int32) | 创建人 |
| `CreatedAt` | Nullable(DateTime) | 创建日期 |
| `UpdatedBy` | Nullable(Int32) | 最后更新人 |
| `UpdatedAt` | Nullable(DateTime) | 最后更新日期 |
| `Audited` | Nullable(Int32) | 是否审核通过 |
| `Version` | Nullable(Int32) | 版本号乐观锁 |

**关联**: `RecordId` → `afe_activity_record.RecordId`

---

## 5. 积分体系

### 5.1 `mka_integraldetails` — 会员积分明细表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 积分明细ID |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `IsDeleted` | Nullable(UInt8) | 软删除: 0=未删, 1=已删 |
| `OrgnizationId` | Nullable(Int32) | 组织ID |
| `CreatedById` | Nullable(Int32) | 创建人ID |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |
| `UpdatedById` | Nullable(Int32) | 修改人ID |
| `UpdatedByName` | Nullable(String) | 修改人姓名 |
| `UpdatedTime` | Nullable(DateTime64(6)) | 修改时间 |
| `ConcurrencyStamp` | Nullable(String) | 并发锁(乐观锁) |
| `ExtendFields` | Nullable(String) | 扩展字段(JSON) |
| `Points` | Nullable(Int32) | 积分值(正=收入, 负=支出) |
| `PointType` | Nullable(Int32) | 积分类型: 0=收入(扫码积分), 1=支出(积分兑换) |
| `GoodsCode` | Nullable(String) | 产品编号 |
| `GoodsName` | Nullable(String) | 产品名称 |
| `UserId` | Nullable(Int32) | 会员ID(关联mka_memberses) |
| `MemberPhone` | Nullable(String) | 会员手机号 |
| `ClientCode` | Nullable(String) | 经销商编号 |
| `ClientName` | Nullable(String) | 经销商名称 |
| `StoreCode` | Nullable(String) | 码出库门店编号 |
| `StoreName` | Nullable(String) | 码出库门店名称 |
| `Remarks` | Nullable(String) | 备注 |
| `SourceType` | Nullable(Int32) | 积分来源(IntegralSourceType) |
| `IntegralCode` | Nullable(String) | 积分码 |
| `ActivityId` | Nullable(String) | 活动ID |
| `GoodsImgUrl` | Nullable(String) | 产品图片 |
| `OrderCode` | Nullable(String) | 订单编号 |
| `BatchCode` | Nullable(String) | 批次号 |
| `PromoterCode` | Nullable(String) | 导购码 |
| `ClientId` | Nullable(Int32) | 经销商ID |
| `DistributorId` | Nullable(Int32) | 分销商Id |
| `DistributorCode` | Nullable(String) | 分销商编号 |
| `DistributorName` | Nullable(String) | 分销商名称 |
| `GoodsId` | Nullable(Int32) | 产品ID |
| `StoreId` | Nullable(Int32) | 码出库门店ID |
| `Address` | Nullable(String) | 地址 |
| `AreaCode` | Nullable(String) | 区域编号 |
| `AreaName` | Nullable(String) | 区域 |
| `City` | Nullable(String) | 城市 |
| `CityCode` | Nullable(String) | 城市编号 |
| `GpsOrIpAddress` | Nullable(String) | IP或GPS |
| `PrivoinceName` | Nullable(String) | 省份 |
| `ProvinceCode` | Nullable(String) | 省份编号 |
| `StreetCode` | Nullable(String) | 街道编号 |
| `StreetName` | Nullable(String) | 街道 |
| `Explain` | Nullable(String) | 积分说明 |
| `RestrictedType` | Nullable(Int8) | 特定人群类型 1 首购，2 复购 |
| `ActivityType` | Nullable(Int8) | 活动类型: 1=抽奖, 2=满赠, 3=导购抽奖, 4=送礼, 5=导购开新客, 7=抽奖循环, 8=循环送礼, 9=阶梯送礼, 10=阶梯活动 |
| `IsGiveGift` | Nullable(Int64) | 是否是赠送礼品 |
| `ExplainType` | Nullable(Int8) | 积分说明类型: 1=不参与积分, 2=窜货不给积分, 3=窜货给积分, 4=窜货白名单给积分, 5=异地 |
| `MemberCityId` | Nullable(String) | 会员所属城市ID |
| `MemberProvinceId` | Nullable(String) | 会员所属省份ID |
| `ClientProvinceId` | Nullable(String) | 经销商所属省份Id |
| `ClientCityId` | Nullable(String) | 经销商所属市Id |
| `MemberCityName` | Nullable(String) | 会员所属城市 |
| `MemberProvinceName` | Nullable(String) | 会员所属省份 |
| `ClientProvinceName` | Nullable(String) | 经销商所属省份名称 |
| `ClientCityName` | Nullable(String) | 经销商所属市名称 |
| `NewBrandsId` | Nullable(Int32) | 实时品牌ID |
| `NewClassId` | Nullable(Int32) | 实时品类ID |
| `NewBrandsName` | Nullable(String) | 实时品牌名称 |
| `NewGoodsName` | Nullable(String) | 实时产品名称 |
| `NewGoodsCode` | Nullable(String) | 实时产品编码 |
| `NewClientName` | Nullable(String) | 实时经销商名称 |
| `NewClientCode` | Nullable(String) | 实时经销商编码 |
| `NewClientProvinceId` | Nullable(String) | 实时经销商省份ID |
| `NewClientCityId` | Nullable(String) | 实时经销商城市ID |
| `NewClientDistrictId` | Nullable(String) | 实时经销商区域ID |
| `NewClientProvinceName` | Nullable(String) | 实时经销商省份 |
| `NewClientCityName` | Nullable(String) | 实时经销商城市 |
| `NewClientDistrictName` | Nullable(String) | 实时经销商区域 |
| `ExpenseId` | Nullable(String) | 优惠发放记录ID |
| `MemberRemarks` | Nullable(String) | 消费者端显示的描述 |
| `IsDifferentShop` | Nullable(Int8) | 是否异店 |
| `DisbursementRatio` | Nullable(Int32) | 异店权益发放比例 |
| `MemberStoreId` | Nullable(Int32) | 会员所属门店ID |
| `MemberStoreCode` | Nullable(String) | 会员所属门店编码 |
| `MemberStoreName` | Nullable(String) | 会员所属门店名称 |

**业务规则**: `PointType = 0` 为收入（活跃/复购统计的来源之一），`PointType = 1` 为支出。**禁止**用此表的积分简单累加当作会员实时余额。

---

### 5.2 `mka_channelintegraldetails` — 渠道积分明细表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 渠道积分明细ID |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `IsDeleted` | Nullable(UInt8) | 软删除: 0=未删, 1=已删 |
| `OrgnizationId` | Nullable(Int32) | 组织ID |
| `CreatedById` | Nullable(Int32) | 创建人ID |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |
| `UpdatedById` | Nullable(Int32) | 更新人ID |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |
| `UpdatedTime` | Nullable(DateTime64(6)) | 更新时间 |
| `ConcurrencyStamp` | Nullable(String) | 并发锁 |
| `ExtendFields` | Nullable(String) | 扩展字段(JSON) |
| `StoreName` | Nullable(String) | 门店名称 |
| `Account` | Nullable(String) | 账号 |
| `Mobile` | Nullable(String) | 手机号 |
| `Name` | Nullable(String) | 姓名 |
| `ClientName` | Nullable(String) | 经销商名称 |
| `IntegralValue` | Nullable(Int32) | 积分值 |
| `IntegralType` | Nullable(Int32) | 积分类型: 1=发礼核销, 2=补偿积分充值, 3=商城兑换, 4=补偿积分扣除, 5=积分返还, 6=渠道返利, 7=扫码积分, 8=扫码抽奖, 9=代垫积分补偿, 10=会员订单返利, 11=核销奖励 |
| `IntegralOrUsedType` | Nullable(Int32) | 积分收/支类型 |
| `Reason` | Nullable(String) | 原因 |
| `StoreCode` | Nullable(String) | 门店编码 |
| `StoreId` | Nullable(Int32) | 门店Id |
| `PromoterId` | Nullable(Int32) | 店长Id |
| `ClientId` | Nullable(Int32) | 经销商Id |
| `ClientProvinceId` | Nullable(String) | 经销商所在省份Id |
| `ClientProvinceName` | Nullable(String) | 经销商所在省份名称 |
| `ClientCityId` | Nullable(String) | 经销商所在城市Id |
| `ClientCityName` | Nullable(String) | 经销商所在城市名称 |
| `ActivityId` | Nullable(String) | 活动ID |
| `AccountType` | Nullable(Int8) | 用户角色 1.导购 2.店长 3.经销商 4.门店 |
| `IntegralCode` | Nullable(String) | 码 |
| `IsFleeing` | Nullable(Int8) | 0 不窜货 1 窜货 |
| `ChannelType` | Nullable(Int8) | 渠道类型 1.门店 2.经分销商 |
| `GoodsCode` | Nullable(String) | 码产品编号 |
| `GoodsName` | Nullable(String) | 码产品名称 |
| `ClientType` | Nullable(Int8) | 经销商类型 1.经销商 2.分销商 |
| `ClientCode` | Nullable(String) | 经销商编码 |
| `CodeClientId` | Nullable(String) | 码所属经销商Id |
| `CodeClientCode` | Nullable(String) | 码所属经销商编号 |
| `CodeClientName` | Nullable(String) | 码所属经销商名称 |
| `CodeDistributorName` | Nullable(String) | 码分销商名称 |
| `CodeGoodsBatch` | Nullable(String) | 码产品批次 |
| `CodeStoreId` | Nullable(String) | 码所属门店Id |
| `CodeStoreCode` | Nullable(String) | 码所属门店编号 |
| `CodeStoreName` | Nullable(String) | 码所属门店名称 |
| `CodeDistributorId` | Nullable(String) | 码分销商Id |
| `CodeDistributorCode` | Nullable(String) | 码分销商编号 |
| `CodeClientProvinceId` | Nullable(String) | 码所属经销商省id |
| `CodeClientProvinceName` | Nullable(String) | 码所属经销商省 |
| `CodeClientCityId` | Nullable(String) | 码所属经销商市Id |
| `CodeClientCityName` | Nullable(String) | 码所属经销商市名称 |
| `OrderCode` | Nullable(String) | 订单取消返还积分-订单号 |
| `OrderSource` | Nullable(Int8) | 订单来源 |

---

### 5.3 `mka_promoterintegraldetails` — 导购积分明细表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 导购积分明细ID |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `IsDeleted` | Nullable(UInt8) | 软删除: 0=未删, 1=已删 |
| `OrgnizationId` | Nullable(Int32) | 组织ID |
| `CreatedById` | Nullable(Int32) | 创建人ID |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |
| `UpdatedById` | Nullable(Int32) | 更新人ID |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |
| `UpdatedTime` | Nullable(DateTime64(6)) | 更新时间 |
| `ConcurrencyStamp` | Nullable(String) | 并发锁 |
| `ExtendFields` | Nullable(String) | 扩展字段(JSON) |
| `IntegralCode` | Nullable(String) | 积分码 |
| `Points` | Nullable(Int32) | 积分值 |
| `PointType` | Nullable(Int32) | 积分类型: 0=收入, 1=支出 |
| `GoodsCode` | Nullable(String) | 产品编号 |
| `GoodsName` | Nullable(String) | 产品名称 |
| `SourceType` | Nullable(Int32) | 积分来源(PromoterIntegralSourceType) |
| `MemberId` | Nullable(Int32) | 关联会员ID |
| `MemberPhone` | Nullable(String) | 会员手机号 |
| `PromoterId` | Nullable(Int32) | — |
| `Remarks` | Nullable(String) | 备注 |
| `PromoterName` | Nullable(String) | — |
| `PromoterPhone` | Nullable(String) | — |
| `ActivityId` | Nullable(String) | 活动ID |
| `GoodsImgUrl` | Nullable(String) | 产品图片 |
| `OrderCode` | Nullable(String) | 订单编号 |
| `CodeBatchCode` | Nullable(String) | 批次号 |
| `Address` | Nullable(String) | 地址 |
| `IsFleeing` | Nullable(Int8) | 是否窜货 |
| `StoreName` | Nullable(String) | 门店名称 |
| `MemberName` | Nullable(String) | 会员姓名 |
| `MemberLevelName` | Nullable(String) | 会员等级名称 |
| `StoreId` | Nullable(Int32) | 门店Id |
| `ClientId` | Nullable(Int32) | 经销商Id |
| `ClientName` | Nullable(String) | 经销商名称 |
| `ClientProvinceId` | Nullable(String) | 经销商所在省份Id |
| `ClientProvinceName` | Nullable(String) | 经销商所在省份名称 |
| `ClientCityId` | Nullable(String) | 经销商所在城市Id |
| `ClientCityName` | Nullable(String) | 经销商所在城市名称 |
| `ClerkId` | Nullable(Int32) | 店员Id |
| `ClerkPhone` | Nullable(String) | 店员手机号 |
| `ClerkName` | Nullable(String) | 店员姓名 |
| `CodeClientId` | Nullable(Int32) | 出库经销商Id |
| `CodeClientName` | Nullable(String) | 出库经销商名称 |
| `CodeDistributorId` | Nullable(Int32) | 出库分销商Id |
| `CodeDistributorCode` | Nullable(String) | 出库分销商编号 |
| `CodeDistributorName` | Nullable(String) | 出库分销商名称 |
| `CodeClientProvinceId` | Nullable(String) | 出库经销商省份Id |
| `CodeClientProvinceName` | Nullable(String) | 出库经销商省份名称 |
| `CodeClientCityId` | Nullable(String) | 出库经销商城市Id |
| `CodeClientCityName` | Nullable(String) | 出库经销商城市名称 |
| `CodeStoreId` | Nullable(Int32) | 出库门店Id |
| `CodeStoreName` | Nullable(String) | 出库门店名称 |
| `OrderSource` | Nullable(Int8) | 订单来源(OrderRebateSource) |

---

### 5.4 `mka_integralruels` — 产品积分规则配置表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 积分规则ID |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `IsDeleted` | Nullable(UInt8) | 软删除: 0=未删, 1=已删 |
| `OrgnizationId` | Nullable(Int32) | 组织ID |
| `CreatedById` | Nullable(Int32) | 创建人ID |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |
| `UpdatedById` | Nullable(Int32) | 更新人ID |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |
| `UpdatedTime` | Nullable(DateTime64(6)) | 更新时间 |
| `ConcurrencyStamp` | Nullable(String) | 并发锁 |
| `ExtendFields` | Nullable(String) | 扩展字段(JSON) |
| `GoodsCode` | Nullable(String) | 产品编码 |
| `GoodsName` | Nullable(String) | 产品名称 |
| `MemberPoints` | Nullable(Int32) | 会员积分 |
| `Points` | Nullable(Int32) | 单次积分 |
| `PromoterPoints` | Nullable(Int32) | 导购积分 |
| `StartTime` | Nullable(DateTime64(6)) | 有效期开始 |
| `EndTime` | Nullable(DateTime64(6)) | 有效期结束 |
| `BrandId` | Nullable(Int32) | 品牌ID |
| `BrandName` | Nullable(String) | 品牌名称 |
| `GoodsClassCode` | Nullable(String) | 产品分类编码 |
| `GoodsClassId` | Nullable(Int32) | 产品分类ID |
| `GoodsClassName` | Nullable(String) | 产品分类 |
| `GoodsId` | Nullable(Int32) | 产品ID |
| `WriteOffPoints` | Nullable(Int32) | 门店代垫积分 |
| `StoreMoveSalePoints` | Nullable(Int32) | 门店动销积分 |
| `RebateRules` | Nullable(String) | 会员积分返利规则 |
| `ClerkPoints` | Nullable(Int32) | 店员积分 |
| `StorePoints` | Nullable(Int32) | 门店积分 |
| `OwnPromoterPoints` | Nullable(Int32) | 所属导购积分 |
| `ChannelVerifyRewardPoints` | Nullable(Int32) | 渠道核销奖励积分 |
| `ChannelVerifyRewardRedPacket` | Nullable(Decimal(18, 2)) | 渠道核销奖励红包 |

**业务规则**: 必须指定 `GoodsId`，不存在全局产品积分规则。优先级: 经销商专属规则 > 产品规则。

---

## 6. 导购体系

### 6.1 `mka_promoters` — 导购主表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 导购ID |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `IsDeleted` | Nullable(UInt8) | 软删除: 0=未删, 1=已删 |
| `OrgnizationId` | Nullable(Int32) | 组织ID |
| `CreatedById` | Nullable(Int32) | 创建人ID |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |
| `UpdatedById` | Nullable(Int32) | 更新人ID |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |
| `UpdatedTime` | Nullable(DateTime64(6)) | 更新时间 |
| `ConcurrencyStamp` | Nullable(String) | 并发锁 |
| `ExtendFields` | Nullable(String) | 扩展字段(JSON) |
| `Phone` | Nullable(String) | 手机号 |
| `Name` | Nullable(String) | 姓名 |
| `Sex` | Nullable(Int32) | 性别: 0=未知, 1=男, 2=女 |
| `ProvinceCode` | Nullable(String) | 省份编号 |
| `CityCode` | Nullable(String) | 城市编号 |
| `AreaCode` | Nullable(String) | 区域编号 |
| `StreetCode` | Nullable(String) | 街道编号 |
| `ProvinceName` | Nullable(String) | 省份 |
| `CityName` | Nullable(String) | 城市 |
| `AreaName` | Nullable(String) | 区域 |
| `StreetName` | Nullable(String) | 街道 |
| `Address` | Nullable(String) | 地址 |
| `TotalPoints` | Nullable(Int32) | 累计积分 |
| `UsePoints` | Nullable(Int32) | 已用积分 |
| `StoreCode` | Nullable(String) | 归属门店编号 |
| `StoreName` | Nullable(String) | 归属门店名称 |
| `PromoterStatus` | Nullable(Int32) | 导购状态(PromoterStatus) |
| `PromoterCode` | Nullable(String) | 导购码 |
| `ClientId` | Nullable(Int32) | 经销商ID |
| `ClientCode` | Nullable(String) | 归属经销商编号 |
| `ClientName` | Nullable(String) | 归属经销商名称 |
| `CustmerName` | Nullable(String) | — |
| `CustomerName` | Nullable(String) | 客户名称 |
| `CustomerCode` | Nullable(String) | 品牌方编码 |
| `OpenId` | Nullable(String) | 微信OpenId |
| `Account` | Nullable(String) | 账号 |
| `RoleType` | Nullable(Int32) | 角色类型: 1=导购, 2=店长 |
| `UserId` | Nullable(Int32) | 系统用户ID |
| `ReMainIntegral` | Nullable(Int32) | 剩余积分 |
| `TotalIntegral` | Nullable(Int32) | 累计积分 |
| `UsedIntegral` | Nullable(Int32) | 已用积分 |
| `StoreId` | Nullable(Int32) | 归属门店ID |
| `Remark` | Nullable(String) | 备注 |
| `IDCardNo` | Nullable(String) | 身份证号 |
| `BindStoreTime` | Nullable(DateTime) | 绑定门店时间 |
| `WechatAvatarUrl` | Nullable(String) | 微信头像 |
| `RegisterType` | Nullable(Int32) | 注册来源(MkaPromoterRegisterType) |
| `RegisterFromPromterId` | Nullable(Int32) | 注册来源导购ID |
| `RegisterFromPromterName` | Nullable(String) | 注册来源导购姓名 |
| `RegisterFromPromterPhone` | Nullable(String) | 注册来源导购手机号 |
| `CloseAccountStatus` | Nullable(Int32) | 关户状态: 0=合作中, 1=不合作 |
| `PositionId` | Nullable(String) | 职位ID |
| `PositionName` | Nullable(String) | 职位名称 |
| `BirthDate` | Nullable(DateTime) | 出生日期 |
| `EntryTime` | Nullable(DateTime) | 入职时间 |
| `WXOpenId` | Nullable(String) | 公众号OpenId |

---

## 7. 订单体系

### 7.1 `mka_orderses` — 订单主表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 订单ID |
| `OrderCode` | Nullable(String) | 订单编号 |
| `BuyerId` | Nullable(Int32) | 购买人ID(关联mka_memberses) |
| `BuyerName` | Nullable(String) | 购买人姓名 |
| `BuyerCellPhone` | Nullable(String) | 购买人手机号 |
| `ExpressName` | Nullable(String) | 快递公司名称 |
| `ExpressNo` | Nullable(String) | 快递单号 |
| `ExpressTime` | Nullable(DateTime64(6)) | 快递单号更新时间 |
| `OrderPoints` | Nullable(Int32) | 订单消耗积分 |
| `OrderStatus` | Nullable(Int8) | 订单状态(MkaOrderStatus) |
| `OrderType` | Nullable(Int8) | 订单类型: 1=积分兑换, 2=虚拟订单 |
| `OrderSource` | Nullable(Int32) | 订单来源(OrderSourceType) |
| `ActivityId` | Nullable(String) | 活动id |
| `ActivityName` | Nullable(String) | 活动名称 |
| `ShipName` | Nullable(String) | 收货人姓名 |
| `ShipCellPhone` | Nullable(String) | 收货人手机号 |
| `ProvinceCode` | Nullable(String) | 省份编号(收货地址) |
| `CityCode` | Nullable(String) | 城市编号(收货地址) |
| `AreaCode` | Nullable(String) | 区域编号(收货地址) |
| `StreetCode` | Nullable(String) | 街道编号(收货地址) |
| `ProvinceName` | Nullable(String) | 省份(收货地址) |
| `CityName` | Nullable(String) | 城市(收货地址) |
| `AreaName` | Nullable(String) | 区域(收货地址) |
| `StreetName` | Nullable(String) | 街道(收货地址) |
| `Address` | Nullable(String) | 收货地址 |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `CreatedTime` | Nullable(DateTime) | 创建时间 |
| `UpdatedById` | Nullable(Int32) | 更新人ID |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |
| `UpdatedTime` | Nullable(DateTime) | 更新时间 |
| `Remarks` | Nullable(String) | 备注 |
| `OrderRemarks` | Nullable(String) | 订单备注 |
| `ZipCode` | Nullable(String) | 邮编 |
| `Freight` | Nullable(Int32) | 运费 |
| `OrderReceiveType` | Nullable(Int32) | 收货方式(OrderReceiveType) |
| `ReceiveCode` | Nullable(String) | 提货码 |
| `ExchangeId` | Nullable(Int32) | 兑换礼品ID |
| `ExchangeCode` | Nullable(String) | 兑换编码 |
| `ExchangeName` | Nullable(String) | 兑换礼品名称 |
| `StoreCode` | Nullable(String) | 门店编号 |
| `StoreName` | Nullable(String) | 门店名称 |
| `StoreId` | Nullable(Int32) | 门店ID |
| `OrderAmount` | Nullable(Decimal(10, 2)) | 订单金额 |
| `WxOutTradeNo` | Nullable(String) | 微信商户订单号 |
| `WxOutRefundNo` | Nullable(String) | 微信商户退款订单号 |
| `WxPrepayId` | Nullable(String) | 微信预支付交易会话标识 |
| `WechatSourceType` | Nullable(Int32) | 订单微信来源: 0=未知, 1=公众号, 2=小程序, 3=企业微信, 4=H5指纹码 |
| `AwardId` | Nullable(String) | 现金加购礼品Id |
| `WechatTransactionCode` | Nullable(String) | 微信交易单号 |
| `CancelRemarks` | Nullable(String) | 订单取消原因描述 |
| `DeliveryType` | Nullable(Int8) | 配送方式: 1=快递配送, 2=自行配送 |
| `CouponName` | Nullable(String) | 优惠券名称 |

---

### 7.2 `mka_orderitemses` — 订单明细表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 明细ID |
| `OrderCode` | Nullable(String) | 订单编号(关联mka_orderses) |
| `GoodsName` | Nullable(String) | 商品名称 |
| `ThumbnailsUrl` | Nullable(String) | 缩略图 |
| `Sku` | Nullable(String) | SKU |
| `Quantity` | Nullable(Int32) | 数量 |
| `Points` | Nullable(Int32) | 消耗积分 |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `GoodsType` | Nullable(Int32) | 商品类型(AwardType) |
| `PrizeId` | Nullable(Int32) | 奖品ID |
| `Amount` | Nullable(Decimal(18, 2)) | 商品兑换金额 |
| `GoodsId` | Nullable(Int32) | 产品Id |

---

### 7.3 `mka_orderchange` — 订单状态变更记录表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 主键ID |
| `OrderCode` | Nullable(String) | 订单号 |
| `OriginalStatus` | Nullable(Int32) | 原始状态 |
| `ChangeStatus` | Nullable(Int32) | 变更后状态 |
| `ChangeRemark` | Nullable(String) | 变更原因 |
| `SourceType` | Nullable(Int32) | 来源类型 |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `CreateBy` | Nullable(String) | 创建人 |
| `CreateTime` | Nullable(DateTime) | 创建时间 |

---

### 7.4 `mka_virtualorderses` — 虚拟订单表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 虚拟订单ID |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `IsDeleted` | Nullable(UInt8) | 软删除: 0=未删, 1=已删 |
| `OrgnizationId` | Nullable(Int32) | 组织ID |
| `CreatedById` | Nullable(Int32) | 创建人ID |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |
| `UpdatedById` | Nullable(Int32) | 更新人ID |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |
| `UpdatedTime` | Nullable(DateTime64(6)) | 更新时间 |
| `ConcurrencyStamp` | Nullable(String) | 并发锁 |
| `ExtendFields` | Nullable(String) | 扩展字段(JSON) |
| `OrderCode` | Nullable(String) | 订单编号(关联mka_orderses) |
| `BuyerId` | Nullable(Int32) | 购买人ID |
| `BuyerName` | Nullable(String) | 购买人姓名 |
| `BuyerCellPhone` | Nullable(String) | 购买人手机号 |
| `OrderPoints` | Nullable(Int32) | 消耗积分 |
| `PrizeId` | Nullable(Int32) | 奖品ID |
| `PrizeGoodsName` | Nullable(String) | 奖品名称 |
| `PrizeImg` | Nullable(String) | 奖品图片 |
| `Money` | Nullable(Decimal(18, 2)) | 金额 |
| `Quantity` | Nullable(Int32) | 数量 |
| `AwardType` | Nullable(Int32) | 奖品类型(AwardType) |
| `OrderStatus` | Nullable(Int32) | 订单状态(VirtualOrderStatus) |
| `OrderType` | Nullable(Int32) | 订单类型(OrderType) |
| `OrderSource` | Nullable(Int32) | 订单来源(OrderSourceType) |
| `Remarks` | Nullable(String) | 备注 |
| `OrderRemarks` | Nullable(String) | 订单备注 |
| `OpenId` | Nullable(String) | 微信OpenId |
| `RechargePhone` | Nullable(String) | 充值手机号(话费/流量) |
| `RedOrderCode` | Nullable(String) | 红包订单号 |
| `OrderGuid` | Nullable(String) | 订单GUID |
| `ActivityId` | Nullable(String) | 活动ID |
| `ActivityName` | Nullable(String) | 活动名称 |
| `BelongStoreName` | Nullable(String) | 归属门店名称 |
| `BelongStoreCode` | Nullable(String) | 归属门店编号 |
| `BelongStoreId` | Nullable(Int32) | 归属门店Id |

---

## 8. 积分商城

### 8.1 `mka_prizes` — 积分商城奖品主表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 奖品ID |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `IsDeleted` | Nullable(UInt8) | 软删除: 0=未删, 1=已删 |
| `OrgnizationId` | Nullable(Int32) | 组织ID |
| `CreatedById` | Nullable(Int32) | 创建人ID |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |
| `UpdatedById` | Nullable(Int32) | 更新人ID |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |
| `UpdatedTime` | Nullable(DateTime64(6)) | 更新时间 |
| `ConcurrencyStamp` | Nullable(String) | 并发锁 |
| `ExtendFields` | Nullable(String) | 扩展字段(JSON) |
| `Name` | Nullable(String) | 奖品名称 |
| `ApplyRange` | Nullable(Int32) | 适用范围(PrizeApplyRange) |
| `Image` | Nullable(String) | 奖品图片 |
| `DescriptionImgs` | Nullable(String) | 描述图片(JSON) |
| `Size` | Nullable(String) | 规格 |
| `Description` | Nullable(String) | 描述 |
| `IntegralValue` | Nullable(Int32) | 所需积分 |
| `Sort` | Nullable(Int32) | 排序 |
| `PrizeType` | Nullable(Int32) | 奖品分类(PrizeType) |
| `AwardType` | Nullable(Int32) | 奖品类型(AwardType) |
| `AwardStatus` | Nullable(Int32) | 奖品状态(AwardStatus) |
| `Inventory` | Nullable(Int32) | 库存数量 |
| `Money` | Nullable(Decimal(35, 2)) | 现金金额 |
| `GoodsGuid` | Nullable(String) | 商品GUID |
| `Sku` | Nullable(String) | SKU |
| `GoodsId` | Nullable(Int32) | 产品ID |
| `ExchangeAmount` | Nullable(Decimal(18, 2)) | 兑换金额 |
| `ExchangeType` | Nullable(Int32) | 兑换方式: 0=积分, 1=积分+现金 |
| `LimitBuyNum` | Nullable(Int32) | 限购数 |
| `IsLimitBuy` | Nullable(Int32) | 是否限兑 |
| `LimitBuyCycle` | Nullable(Int32) | 限兑周期 |

---

## 9. 礼品/核销

### 9.1 `fls_gift_expense` — 礼品消耗表

| 列名 | 类型 | 注释 |
|------|------|------|
| `ExpenseId` | String | 消耗ID |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `ActivityId` | Nullable(String) | 活动ID |
| `ActivityName` | Nullable(String) | 活动名称(会员/导购) |
| `UserType` | Nullable(Int8) | 用户类型(会员/导购) |
| `UserId` | Nullable(String) | 用户ID |
| `UserName` | Nullable(String) | 用户姓名 |
| `WxOpenId` | Nullable(String) | 微信OpenId |
| `NickName` | Nullable(String) | 昵称 |
| `PhoneNumber` | Nullable(String) | 手机号码 |
| `AwardId` | Nullable(String) | 抽奖记录ID |
| `AwardName` | Nullable(String) | 奖项名称 |
| `GiftId` | Nullable(String) | 礼品ID |
| `GiftType` | Nullable(Int8) | 礼品类型 |
| `GiftCode` | Nullable(String) | 礼品代码 |
| `GiftName` | Nullable(String) | 礼品名称 |
| `ExpenseType` | Nullable(Int8) | 发放类型(抽奖/分享) |
| `ImageUrl` | Nullable(String) | 图片地址 |
| `IsVirtual` | Nullable(Int8) | 是否虚拟物品 |
| `Price` | Nullable(Decimal(19, 2)) | 购买单价 |
| `Denomination` | Nullable(Decimal(19, 2)) | 面额 |
| `Specifications` | Nullable(String) | 礼品规格 |
| `BeginBalance` | Nullable(Decimal(19, 2)) | 消耗前余额 |
| `Quantity` | Nullable(Int32) | 消耗数量 |
| `Amount` | Nullable(Decimal(19, 2)) | 消耗金额 |
| `EndBalance` | Nullable(Decimal(19, 2)) | 消耗后余额 |
| `RequestId` | Nullable(String) | 来源ID(传给第三方ID) |
| `RetryTimes` | Nullable(Int32) | 重试次数 |
| `Status` | Nullable(Int8) | 状态 |
| `Result` | Nullable(String) | 发放结果 |
| `IsEnabled` | Nullable(Int8) | 是否启用 |
| `CreatedBy` | Nullable(Int32) | 创建人 |
| `CreatedAt` | Nullable(DateTime) | 创建时间 |
| `UpdatedBy` | Nullable(Int32) | 更新人 |
| `UpdatedAt` | Nullable(DateTime) | 更新时间 |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |
| `PaySourceType` | Nullable(Int8) | 支付类型(1微信2企业微信) |
| `IdCard` | Nullable(String) | 身份证号 |
| `GoodsId` | Nullable(Int32) | 出库产品id |
| `GoodsCode` | Nullable(String) | 出库产品编号 |
| `GoodsName` | Nullable(String) | 出库产品名称 |
| `ClientId` | Nullable(Int32) | 出库经销商id |
| `ClientCode` | Nullable(String) | 出库经销商编号 |
| `ClientName` | Nullable(String) | 出库经销商名 |
| `ClientProvinceId` | Nullable(String) | 出库经销商省份id |
| `ClientProvinceName` | Nullable(String) | 出库经销商省份名称 |
| `ClientCityId` | Nullable(String) | 出库经销商城市id |
| `ClientCityName` | Nullable(String) | 出库经销商城市名称 |
| `StoreId` | Nullable(Int32) | 出库门店id |
| `StoreCode` | Nullable(String) | 出库门店编号 |
| `StoreName` | Nullable(String) | 出库门店名称 |
| `WeixinAdapterType` | Nullable(Int32) | 适用场景 |
| `Number` | Nullable(Int32) | 发放数量 |
| `AppId` | Nullable(String) | 发放的AppId |
| `QrCode` | Nullable(String) | 产品码 |
| `IsReissued` | Nullable(Int8) | 是否已重新发放 |
| `ErrCode` | Nullable(String) | 微信错误代码 |
| `TransferRemark` | Nullable(String) | 是否已重新发放 |
| `OwnClientName` | Nullable(String) | 所属经销商 |
| `OwnClientProvinceName` | Nullable(String) | 所属经销商所在省 |
| `OwnClientCityName` | Nullable(String) | 所属经销商所在市 |
| `OwnClientProvinceId` | Nullable(String) | 所属经销商所在省Id |
| `OwnClientCityId` | Nullable(String) | 所属经销商所在市Id |
| `ChannelCode` | Nullable(String) | 渠道编号 |
| `ChannelName` | Nullable(String) | 渠道编号 |

---

### 9.2 `fls_writeoff` — 核销记录表

| 列名 | 类型 | 注释 |
|------|------|------|
| `WriteoffId` | String | 核销ID |
| `AwardType` | Nullable(Int8) | 奖项类型(优惠券/实物) |
| `AwardId` | Nullable(String) | 奖项ID(优惠券ID/实物礼品ID) |
| `ExpenseId` | Nullable(String) | 发放记录ID(优惠券发放ID/礼品发放ID) |
| `AwardName` | Nullable(String) | 奖项名称 |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `ActivityId` | Nullable(String) | 活动ID |
| `OperatorId` | Nullable(String) | 核销人ID |
| `OperatorName` | Nullable(String) | 核销人姓名 |
| `OperatorPhone` | Nullable(String) | 核销人手机号 |
| `MemberId` | Nullable(String) | 会员ID |
| `WxOpenId` | Nullable(String) | 微信OpenId |
| `MemberName` | Nullable(String) | 会员姓名 |
| `MemberPhone` | Nullable(String) | 会员手机号码 |
| `StoreId` | Nullable(String) | 门店 |
| `StoreCode` | Nullable(String) | 门店代码 |
| `StoreName` | Nullable(String) | 门店名称 |
| `DealerId` | Nullable(String) | 经销商ID |
| `DealerCode` | Nullable(String) | 经销商代码 |
| `DealerName` | Nullable(String) | 经销商名称 |
| `SourceType` | Nullable(String) | 核销来源类型 |
| `SourceDescription` | Nullable(String) | 核销来源描述 |
| `HandleStatus` | Nullable(Int8) | 核销状态 |
| `IsEnabled` | Nullable(Int8) | 是否启用 |
| `CreatedBy` | Nullable(Int32) | 创建人 |
| `CreatedAt` | Nullable(DateTime) | 创建时间 |
| `UpdatedBy` | Nullable(Int32) | 更新人 |
| `UpdatedAt` | Nullable(DateTime) | 更新时间 |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |

---

## 10. 标签体系

### 10.1 `fls_tag` — 标签主表

| 列名 | 类型 | 注释 |
|------|------|------|
| `TagId` | String | 标签ID |
| `TagCode` | Nullable(String) | 标签代码 |
| `TagName` | Nullable(String) | 标签名称 |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `Category` | Nullable(Int8) | 标签类别: 1=产品标签, 2=手动标签, 3=活动标签, 4=自动标签 |
| `IsEnabled` | Nullable(Int8) | 是否启用 |
| `CreatedBy` | Nullable(Int32) | 创建人 |
| `CreatedAt` | Nullable(DateTime) | 创建时间 |
| `UpdatedBy` | Nullable(Int32) | 更新人 |
| `UpdatedAt` | Nullable(DateTime) | 更新时间 |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |

---

### 10.2 `fls_member_tag` — 会员标签关联表

| 列名 | 类型 | 注释 |
|------|------|------|
| `UniqueId` | String | ID |
| `TargetType` | Nullable(Int8) | 目标类型 1=会员、2=粉丝 |
| `TargetId` | Nullable(Int32) | 目标Id 会员/粉丝 |
| `TagId` | Nullable(String) | 标签ID |
| `Times` | Nullable(Int32) | 次数 |
| `IsEnabled` | Nullable(Int8) | 是否启用 |
| `CreatedBy` | Nullable(Int32) | 创建人 |
| `CreatedAt` | Nullable(DateTime) | 创建时间 |
| `UpdatedBy` | Nullable(Int32) | 更新人 |
| `UpdatedAt` | Nullable(DateTime) | 更新时间 |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |

**关联**: `fls_member_tag (N) ←→ (N) fls_tag`，`fls_member_tag.TargetId` → `mka_memberses.Id`（当 TargetType=1 时）

---

## 11. 经销商/门店（蜂铃端）

### 11.1 `bis_client` — 经销商主表（蜂铃端）

| 列名 | 类型 | 注释 |
|------|------|------|
| `ClientId` | Int32 | 代理商ID |
| `ClientCode` | Nullable(String) | 代理商代码 |
| `ClientName` | Nullable(String) | 代理商名称 |
| `Description` | Nullable(String) | 描述 |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `ClientType` | Nullable(Int8) | 代理商类型: 1=经销商, 2=分销商 |
| `ParentId` | Nullable(Int32) | 上级代理商ID |
| `Address` | Nullable(String) | 地址 |
| `ProvinceId` | Nullable(String) | 省ID |
| `ProvinceName` | Nullable(String) | 省名称 |
| `CityId` | Nullable(String) | 城市ID |
| `CityName` | Nullable(String) | 城市名称 |
| `DistrictId` | Nullable(String) | 地区ID |
| `DistrictName` | Nullable(String) | 地区名称 |
| `StreetId` | Nullable(String) | 街道ID |
| `StreetName` | Nullable(String) | 街道名称 |
| `Contacts` | Nullable(String) | 联系人 |
| `Telephone` | Nullable(String) | 联系电话 |
| `PhoneNumber` | Nullable(String) | 手机号码 |
| `IsEnabled` | Nullable(Int8) | 是否启用 |
| `CreatedBy` | Nullable(Int32) | 创建人 |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `CreatedAt` | Nullable(DateTime) | 创建日期 |
| `UpdatedBy` | Nullable(Int32) | 最后更新人 |
| `UpdatedByName` | Nullable(String) | 最后更新人姓名 |
| `UpdatedAt` | Nullable(DateTime) | 最后更新日期 |
| `BusinessNumber` | Nullable(String) | 营业执照编号 |
| `Location` | Nullable(String) | 经纬度 |
| `Longitude` | Nullable(Float64) | 经度 |
| `Latitude` | Nullable(Float64) | 纬度 |
| `TotalPoints` | Nullable(Int32) | 总积分 |
| `UsedPoints` | Nullable(Int32) | 使用积分 |
| `CloseAccountStatus` | Nullable(Int32) | 关户状态 0 合作中 1 不合作 |
| `ClientSourceType` | Nullable(Int32) | 来源类型: 1=后台添加, 2=品牌添加, 3=渠道添加 |
| `IsAllDepot` | Nullable(Int8) | 是否所有仓库 |

---

### 11.2 `bis_store` — 门店主表

| 列名 | 类型 | 注释 |
|------|------|------|
| `StoreId` | Int32 | 门店ID |
| `StoreCode` | Nullable(String) | 门店代码 |
| `StoreName` | Nullable(String) | 门店名称 |
| `Description` | Nullable(String) | 描述 |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `ClientId` | Nullable(Int32) | 经销商ID |
| `Longitude` | Nullable(Float64) | 经度 |
| `Latitude` | Nullable(Float64) | 纬度 |
| `Address` | Nullable(String) | 门店地址 |
| `Location` | Nullable(String) | 经纬度 |
| `GeoHash` | Nullable(String) | Geo哈希值 |
| `ProvinceId` | Nullable(String) | 省ID |
| `ProvinceName` | Nullable(String) | 省份 |
| `CityId` | Nullable(String) | 城市ID |
| `CityName` | Nullable(String) | 城市 |
| `DistrictId` | Nullable(String) | 地区ID |
| `DistrictName` | Nullable(String) | 地区名称 |
| `StreetId` | Nullable(String) | 街道ID |
| `StreetName` | Nullable(String) | 街道名称 |
| `Contacts` | Nullable(String) | 门店联系人 |
| `PhoneNumber` | Nullable(String) | 手机号码 |
| `TotalPoints` | Nullable(Int32) | 门店总积分 |
| `UsedPoints` | Nullable(Int32) | 已使用积分 |
| `Telephone` | Nullable(String) | 联系电话 |
| `IsEnabled` | Nullable(Int8) | 是否启用 |
| `CreatedBy` | Nullable(Int32) | 创建人 |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `CreatedAt` | Nullable(DateTime) | 创建日期 |
| `UpdatedBy` | Nullable(Int32) | 最后更新人 |
| `UpdatedByName` | Nullable(String) | 最后更新人姓名 |
| `UpdatedAt` | Nullable(DateTime) | 最后更新日期 |
| `DistributorId` | Nullable(Int32) | 分销商ID |
| `LevelId` | Nullable(String) | 门店等级Id |
| `StoreSourceType` | Nullable(Int8) | 门店来源: 1=后台添加, 2=门店自注册, 3=品牌添加, 4=渠道添加 |
| `UnitName` | Nullable(String) | 单位名称 |
| `LegalPerson` | Nullable(String) | 法定代表人 |
| `BusinessTerm` | Nullable(String) | 营业期限 |
| `BusinessPlace` | Nullable(String) | 经营场所 |
| `CloseAccountStatus` | Nullable(Int32) | 关户状态 0 合作中 1 不合作 |
| `StoreLabelIds` | Nullable(String) | 门店标签 |
| `StoreCategoryId` | Nullable(String) | 门店类别ID |
| `StoreCategoryName` | Nullable(String) | 门店类别名称 |
| `Workstations` | Nullable(Int32) | 工位数量 |

---

## 12. 经销商/门店（物流端）

### 12.1 `lgs_clients` — 经销商主表（物流端）

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 经销商ID |
| `Address` | Nullable(String) | 地址 |
| `BusinessNumber` | Nullable(String) | 营业执照编号 |
| `BusinessOrgId` | Nullable(String) | 省区ID(对应组织机构) |
| `BusinessOrgName` | Nullable(String) | 省区名称 |
| `City` | Nullable(String) | 市名称 |
| `CityCode` | Nullable(String) | 市编号 |
| `ClientCode` | Nullable(String) | 经/分销商编号 |
| `ClientName` | Nullable(String) | 经/分销商名称 |
| `ConcurrencyException` | Nullable(String) | 并发异常 |
| `ConcurrencyStamp` | Nullable(String) | 并发锁 |
| `CreatedById` | Nullable(Int32) | 创建人ID |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `Description` | Nullable(String) | 描述 |
| `DistinctCode` | Nullable(String) | 区名称 |
| `DistinctName` | Nullable(String) | 区编号 |
| `ExtendField` | Nullable(String) | 扩展字段(旧) |
| `ExtendFields` | Nullable(String) | 扩展字段(JSON) |
| `IsDeleted` | Nullable(UInt8) | 软删除 |
| `Linkman` | Nullable(String) | 联系人 |
| `Mobile` | Nullable(String) | 手机号 |
| `OrgnizationId` | Nullable(Int32) | 组织ID |
| `ParentId` | Nullable(Int32) | 上级ID |
| `Province` | Nullable(String) | 省名称 |
| `ProvinceCode` | Nullable(String) | 省编号 |
| `SalesAreaManager` | Nullable(String) | 销售区域经理 |
| `SalesLeader` | Nullable(String) | 销售主管 |
| `SalesManager` | Nullable(String) | 销售经理 |
| `Status` | Nullable(Int32) | 合作状态 0合作中，1不合作 |
| `StreetCode` | Nullable(String) | 街道代码 |
| `StreetName` | Nullable(String) | 街道名称 |
| `Telephone` | Nullable(String) | 联系电话 |
| `UpdatedById` | Nullable(Int32) | 更新人ID |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |
| `UpdatedTime` | Nullable(DateTime64(6)) | 更新时间 |
| `SalesUserId` | Nullable(Int32) | 销售用户ID |
| `SalesUserName` | Nullable(String) | 销售用户名称 |
| `Location` | Nullable(String) | GPS位置 |
| `Latitude` | Nullable(Decimal(65, 30)) | 纬度 |
| `Longitude` | Nullable(Decimal(65, 30)) | 经度 |
| `ClientSourceType` | Nullable(Int32) | 来源类型 |
| `IsAllDepot` | Nullable(Int8) | 是否所有仓库 |
| `Email` | Nullable(String) | 邮箱 |

> ⚠️ **注意**: `bis_client`（蜂铃端）和 `lgs_clients`（物流端）是两张独立的经销商主表，字段命名和主键不同。`bis_client` 主键为 `ClientId`，`lgs_clients` 主键为 `Id`。

---

## 13. 仓库/物流

### 13.1 `lgs_clientstock` — 经销商库存月度汇总表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 库存记录ID |
| `CustomerId` | Nullable(Int32) | 企业ID |
| `IsDeleted` | Nullable(UInt8) | 软删除 |
| `OrgnizationId` | Nullable(Int32) | 组织ID |
| `CreatedById` | Nullable(Int32) | 创建人ID |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |
| `UpdatedById` | Nullable(Int32) | 更新人ID |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |
| `UpdatedTime` | Nullable(DateTime64(6)) | 更新时间 |
| `ConcurrencyStamp` | Nullable(String) | 并发锁 |
| `ExtendFields` | Nullable(String) | 扩展字段(JSON) |
| `YeahMonth` | Nullable(String) | 年月 |
| `ClientCode` | Nullable(String) | 经/分销商编号 |
| `ClientName` | Nullable(String) | 经/分销商名称 |
| `GoodsCode` | Nullable(String) | 产品编号 |
| `GoodsName` | Nullable(String) | 产品名称 |
| `StartStock` | Nullable(Int32) | 起初库存 |
| `MonthInStoreNum` | Nullable(Int32) | 本月入库数 |
| `MonthOutStoreNum` | Nullable(Int32) | 本月出库数 |
| `MonthExitStoreNum` | Nullable(Int32) | 本月退库数 |
| `MonthAllocationStoreNum` | Nullable(Int32) | 期末库存 |
| `MonthEndStock` | Nullable(Int32) | 盘点库存 |
| `ChangedStock` | Nullable(String) | 实际库存 |
| `GoodsClassCode` | Nullable(String) | 产品类别编号 |
| `GoodsClassName` | Nullable(String) | 产品类别名称 |
| `MonthExitInStoreNum` | Nullable(Int32) | 经销商退入库存 |
| `MonthExitOutStoreNum` | Nullable(Int32) | 经销商退出库存 |
| `MonthAllocationInStoreNum` | Nullable(Int32) | 经销商调入库存 |
| `MonthAllocationOutStoreNum` | Nullable(Int32) | 经销商调出库存 |

**用途**: 库存周转率计算的数据源。周转率 = 总出库量 / ((期初库存+期末库存)/2)

---

### 13.2 `lgs_outstoredetails` — 仓库出库明细表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 出库明细ID |
| `OutBillNo` | Nullable(String) | 出库单号 |
| `BatchCode` | Nullable(String) | 产品批次号（基础资料批次号） |
| `BillDate` | Nullable(DateTime64(6)) | 出库时间 |
| `ClientCode` | Nullable(String) | 经销商编号 |
| `ClientName` | Nullable(String) | 经销商名称 |
| `GoodsCode` | Nullable(String) | 产品编号 |
| `GoodsName` | Nullable(String) | 产品名称 |
| `DepotCode` | Nullable(String) | 仓库编号 |
| `DepotName` | Nullable(String) | 仓库名称 |
| `FactNum` | Nullable(Int32) | 实际数量 |
| `MeasureUnitRelation` | Nullable(String) | 比例关系 |
| `MeasureUnitLevel` | Nullable(Int32) | 级别 |
| `MeasureUnitName` | Nullable(String) | 计量单位 |
| `UploadFileName` | Nullable(String) | 上传路径名称 |
| `CustomerId` | Nullable(Int32) | 客户Id |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |
| `CreatedById` | Nullable(Int32) | 创建人Id |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `ConcurrencyStamp` | Nullable(String) | 并发 |
| `ExtendFields` | Nullable(String) | 扩展字段 |
| `IsDeleted` | Nullable(UInt8) | 是否删除 |
| `OrgnizationId` | Nullable(Int32) | 组织id |
| `UpdatedById` | Nullable(Int32) | 修改人Id |
| `UpdatedByName` | Nullable(String) | 修改人姓名 |
| `UpdatedTime` | Nullable(DateTime64(6)) | 修改时间 |
| `Batchs` | Nullable(String) | 物流码批次号 |
| `UpType` | Nullable(Int32) | 上传类型  1 电脑 2 采集器 3 小程序 |
| `CodeInFileNum` | Nullable(Int32) | 物流码数量 |
| `ClientType` | Nullable(Int32) | 收货单位类型 1 经销商 2 分销商 3 门店 |
| `FirstLevelCodeNum` | Nullable(Int32) | 一级码数量 |
| `FirstLevelCodeUnitName` | Nullable(String) | 一级码单位名称 |
| `IsNextDayCollectGoods` | Nullable(UInt8) | 是否隔天自动收货 |
| `SecondLevelCodeNum` | Nullable(Int32) | 二级码数量 |
| `SecondLevelCodeUnitName` | Nullable(String) | 二级码单位名称 |
| `FirstCodeInFileNum` | Nullable(Int32) | 一级码上传数量 |
| `FirstCodeInFileName` | Nullable(String) | 一级码上传单位名称 |
| `SecondCodeInFileNum` | Nullable(Int32) | 二级码上传数量 |
| `SecondCodeInFileName` | Nullable(String) | 二级码上传单位名称 |
| `ThridCodeInFileNum` | Nullable(Int32) | 三级码上传单位数量 |
| `ThridCodeInFileName` | Nullable(String) | 三级码上传单位名称 |

---

### 13.3 `lgs_allocationdetails` — 仓库调拨明细表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 调拨明细ID |
| `CustomerId` | Nullable(Int32) | 客户ID |
| `AllocationBillNo` | Nullable(String) | 调拨单号 |
| `BillDate` | Nullable(DateTime64(6)) | 调拨时间 |
| `BatchCode` | Nullable(String) | 批次号 |
| `GoodsId` | Nullable(Int32) | 产品ID |
| `GoodsCode` | Nullable(String) | 产品编号 |
| `GoodsName` | Nullable(String) | 产品名称 |
| `DepotId` | Nullable(Int32) | 调入仓库ID |
| `DepotCode` | Nullable(String) | 调入仓库编号 |
| `DepotName` | Nullable(String) | 调入仓库名称 |
| `OutDepotId` | Nullable(Int32) | 调出仓库ID |
| `OutDepotCode` | Nullable(String) | 调出仓编号 |
| `OutDepotName` | Nullable(String) | 调出仓名称 |
| `MeasureUnitName` | Nullable(String) | 计量单位名称 |
| `MeasureUnitLevel` | Nullable(Int32) | 计量单位级别: 1=一级, 2=二级, 3=三级 |
| `MeasureUnitRelation` | Nullable(String) | 计量单位比例(如1:100:10000) |
| `FactNum` | Nullable(Int32) | 实际数量 |
| `UploadFileName` | Nullable(String) | 上传文件路径名称 |
| `Batchs` | Nullable(String) | 批次号 |
| `FirstLevelCodeUnitName` | Nullable(String) | 一级码单位名称 |
| `FirstLevelCodeNum` | Nullable(Int32) | 一级码数量 |
| `SecondLevelCodeNum` | Nullable(Int32) | 二级码数量 |
| `SecondLevelCodeUnitName` | Nullable(String) | 二级码单位名称 |
| `ExtendFields` | Nullable(String) | 扩展字段(JSON) |
| `OrgnizationId` | Nullable(Int32) | 组织ID |
| `ConcurrencyStamp` | Nullable(String) | 并发锁 |
| `UpdatedTime` | Nullable(DateTime64(6)) | 更新时间 |
| `IsDeleted` | Nullable(UInt8) | 软删除 |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |
| `CreatedById` | Nullable(Int32) | 创建人ID |
| `UpdatedById` | Nullable(Int32) | 更新人ID |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |

---

### 13.4 `lgs_client_instoreorderdetails` — 经销商入库明细表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 入库明细ID |
| `BillDate` | Nullable(DateTime64(6)) | 入库时间 |
| `ClientCode` | Nullable(String) | 经销商编号 |
| `ClientInStoreOrderId` | Nullable(Int32) | 入库主单ID(关联主表) |
| `ClientName` | Nullable(String) | 经销商名称 |
| `ConcurrencyStamp` | Nullable(String) | 并发锁 |
| `CreatedById` | Nullable(Int32) | 创建人ID |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |
| `CustomerId` | Nullable(Int32) | 企业ID |
| `ExtendField` | Nullable(String) | 扩展字段 |
| `ExtendFields` | Nullable(String) | 扩展字段(JSON) |
| `FactNum` | Nullable(Int32) | 数量 |
| `GoodsCode` | Nullable(String) | 产品编号 |
| `GoodsName` | Nullable(String) | 产品名称 |
| `InBillNo` | Nullable(String) | 入库单号 |
| `IsDeleted` | Nullable(UInt8) | 软删除 |
| `MeasureUnitLevel` | Nullable(Int32) | 计量单位级别: 1=一级, 2=二级, 3=三级 |
| `MeasureUnitName` | Nullable(String) | 计量单位名称 |
| `MeasureUnitRelation` | Nullable(String) | 计量单位比例(如1:100:10000) |
| `OrgnizationId` | Nullable(Int32) | 组织ID |
| `PlanUnitNum` | Nullable(Int32) | 计划单位数量 |
| `UpdatedById` | Nullable(Int32) | 更新人ID |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |
| `UpdatedTime` | Nullable(DateTime64(6)) | 更新时间 |
| `UploadFileName` | Nullable(String) | 上传文件路径名称 |
| `UpType` | Nullable(Int32) | 上传方式: 1=采集器, 2=小程序 |
| `ParentCode` | Nullable(String) | 经销商编号 |
| `ParentName` | Nullable(String) | 经销商名称 |
| `ClientType` | Nullable(Int32) | 收货单位类型 1 经销商 2 分销商 |
| `SecondLevelCodeNum` | Nullable(Int32) | 二级码数量 |
| `SecondLevelCodeUnitName` | Nullable(String) | 二级码单位名称 |
| `BatchCode` | Nullable(String) | 批次号 |

---

### 13.5 `lgs_clientoutstoreorderdetails` — 经销商出库明细表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 出库明细ID |
| `BillDate` | Nullable(DateTime64(6)) | 出库时间 |
| `ClientCode` | Nullable(String) | 分销商编号 |
| `ClientName` | Nullable(String) | 分销商名称 |
| `ClientOutStoreOrderId` | Nullable(Int32) | 出库主单ID(关联主表) |
| `ConcurrencyStamp` | Nullable(String) | 并发锁 |
| `CreatedById` | Nullable(Int32) | 创建人ID |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |
| `CustomerId` | Nullable(Int32) | 企业ID |
| `ExtendFields` | Nullable(String) | 扩展字段(JSON) |
| `FactNum` | Nullable(Int32) | 数量 |
| `IsDeleted` | Nullable(UInt8) | 软删除 |
| `MeasureUnitLevel` | Nullable(Int32) | 计量单位级别 |
| `MeasureUnitName` | Nullable(String) | 计量单位名称 |
| `MeasureUnitRelation` | Nullable(String) | 计量单位比例 |
| `OrgnizationId` | Nullable(Int32) | 组织ID |
| `OutBillNo` | Nullable(String) | 出库单号 |
| `ParentCode` | Nullable(String) | 经销商编号 |
| `ParentName` | Nullable(String) | 经销商名称 |
| `UpdatedById` | Nullable(Int32) | 更新人ID |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |
| `UpdatedTime` | Nullable(DateTime64(6)) | 更新时间 |
| `UploadFileName` | Nullable(String) | 物流txt文件 |
| `StoreCode` | Nullable(String) | 门店编号 |
| `StoreName` | Nullable(String) | 门店名称 |
| `GoodsCode` | Nullable(String) | 产品编号 |
| `GoodsName` | Nullable(String) | 产品名称 |
| `UpType` | Nullable(Int32) | 上传方式: 1=采集器, 2=小程序 |
| `Batchs` | Nullable(String) | 物流码批次(逗号隔开) |
| `ClientType` | Nullable(Int32) | 收货单位类型 1 经销商 2 分销商 3 门店 |
| `SecondLevelCodeNum` | Nullable(Int32) | 二级码数量 |
| `SecondLevelCodeUnitName` | Nullable(String) | 二级码单位名称 |
| `BatchCode` | Nullable(String) | 批次号 |

---

### 13.6 `lgs_clientexitstoreorderdetails` — 经销商退货明细表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 退货明细ID |
| `BillDate` | Nullable(DateTime64(6)) | 退货时间 |
| `ClientCode` | Nullable(String) | 分销商编号 |
| `ClientExitStoreOrderId` | Nullable(Int32) | 退货主单ID(关联主表) |
| `ClientName` | Nullable(String) | 分销商名称 |
| `ConcurrencyStamp` | Nullable(String) | 并发锁 |
| `CreatedById` | Nullable(Int32) | 创建人ID |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |
| `CustomerId` | Nullable(Int32) | 企业ID |
| `ExtendFields` | Nullable(String) | 扩展字段(JSON) |
| `FactNum` | Nullable(Int32) | 数量 |
| `GoodsCode` | Nullable(String) | 产品编号 |
| `GoodsName` | Nullable(String) | 产品名称 |
| `IsDeleted` | Nullable(UInt8) | 软删除 |
| `MeasureUnitLevel` | Nullable(Int32) | 计量单位级别 |
| `MeasureUnitName` | Nullable(String) | 计量单位名称 |
| `MeasureUnitRelation` | Nullable(String) | 计量单位比例 |
| `OrgnizationId` | Nullable(Int32) | 组织ID |
| `ExitBillNo` | Nullable(String) | 退货单号 |
| `ParentCode` | Nullable(String) | 经销商编号 |
| `ParentName` | Nullable(String) | 经销商名称 |
| `PlanUnitNum` | Nullable(Int32) | 计划出库数量 |
| `UpdatedById` | Nullable(Int32) | 更新人ID |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |
| `UpdatedTime` | Nullable(DateTime64(6)) | 更新时间 |
| `UploadFileName` | Nullable(String) | 物流txt文件 |
| `UpType` | Nullable(Int32) | 上传方式: 1=采集器, 2=小程序 |
| `ClientType` | Nullable(Int32) | 收货单位类型 1 经销商 2 分销商 3 门店 |
| `ExitUnitType` | Nullable(Int32) | 退库单位类型 1分销商 2 门店 |
| `SecondLevelCodeNum` | Nullable(Int32) | 二级码数量 |
| `SecondLevelCodeUnitName` | Nullable(String) | 二级码单位名称 |
| `BatchCode` | Nullable(String) | 批次号 |
| `ParentParentCode` | Nullable(String) | 父级码 |
| `ParentParentName` | Nullable(String) | 父级码的父级码名称 |

---

### 13.7 `lgs_clientallocationdetails` — 经销商调拨明细表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 调拨明细ID |
| `CustomerId` | Nullable(Int32) | 企业ID |
| `AllocationBillNo` | Nullable(String) | 调拨单号 |
| `BillDate` | Nullable(DateTime64(6)) | 调拨时间 |
| `BatchCode` | Nullable(String) | 批次号 |
| `GoodsId` | Nullable(Int32) | 产品ID |
| `GoodsCode` | Nullable(String) | 产品编号 |
| `GoodsName` | Nullable(String) | 产品名称 |
| `ClientId` | Nullable(Int32) | 收货经销商ID |
| `ClientCode` | Nullable(String) | 收货经销商编号 |
| `ClientName` | Nullable(String) | 收货经销商名称 |
| `OutClientId` | Nullable(Int32) | 发货经销商ID |
| `OutClientCode` | Nullable(String) | 发货经销商编号 |
| `OutClientName` | Nullable(String) | 发货经销商名称 |
| `MeasureUnitName` | Nullable(String) | 单位名称 |
| `MeasureUnitLevel` | Nullable(Int32) | 单位级别 |
| `MeasureUnitRelation` | Nullable(String) | 比例关系 |
| `FactNum` | Nullable(Int32) | 数量 |
| `UploadFileName` | Nullable(String) | 上传文件名称 |
| `Batchs` | Nullable(String) | 批次号 |
| `FirstLevelCodeUnitName` | Nullable(String) | 一级码单位名称 |
| `FirstLevelCodeNum` | Nullable(Int32) | 一级码数量 |
| `ExtendFields` | Nullable(String) | 扩展字段(JSON) |
| `OrgnizationId` | Nullable(Int32) | 组织ID |
| `ConcurrencyStamp` | Nullable(String) | 并发锁 |
| `UpdatedTime` | Nullable(DateTime64(6)) | 更新时间 |
| `IsDeleted` | Nullable(UInt8) | 软删除 |
| `CreatedByName` | Nullable(String) | 创建人姓名 |
| `UpdatedByName` | Nullable(String) | 更新人姓名 |
| `CreatedById` | Nullable(Int32) | 创建人ID |
| `UpdatedById` | Nullable(Int32) | 更新人ID |
| `CreatedTime` | Nullable(DateTime64(6)) | 创建时间 |
| `SecondLevelCodeNum` | Nullable(Int32) | 二级码数量 |
| `SecondLevelCodeUnitName` | Nullable(String) | 二级码单位名称 |

---

## 14. 防伪查询

### 14.1 `lgs_fakeqrecs` — 防伪码查询记录表

| 列名 | 类型 | 注释 |
|------|------|------|
| `Id` | Int32 | 查询记录ID |
| `FQryAddress` | Nullable(String) | 查询地址 |
| `FQryAreaCode` | Nullable(String) | 查询地址编号 |
| `FQryStatus` | Nullable(Int32) | 窜货状态: 1=未窜货, 2=窜货, 3=未知 |
| `FQryType` | Nullable(Int32) | 查询类型(FQryType) |
| `FSystime` | Nullable(DateTime64(6)) | 查询时间 |
| `FantiFakeBar` | Nullable(String) | 防伪码 |
| `FlpOrPhone` | Nullable(String) | 查询者标识 |
| `CustomerId` | Nullable(Int32) | 企业ID |
| `QueryStatus` | Nullable(Int32) | 查询状态 1 首次，2多次，3 冻结，4 错误，6未激活 |
| `City` | Nullable(String) | 查询者城市 |
| `NickName` | Nullable(String) | 查询者昵称 |
| `OpenId` | Nullable(String) | 查询者OpenId |
| `Province` | Nullable(String) | 查询者省份 |
| `Sex` | Nullable(Int32) | 查询者性别: 0=未知, 1=男, 2=女 |
| `UnionId` | Nullable(String) | 查询者UnionId |
| `ClientAreaName` | Nullable(String) | 经销商区域名称 |
| `LogisticsCode` | Nullable(String) | 关联物流码 |
| `Logo` | Nullable(String) | 真伪图示Logo |
| `MsgSearchRecord` | Nullable(String) | 查询结果回复语 |
| `Gps` | Nullable(String) | GPS定位 |
| `IpAddress` | Nullable(String) | IP地址 |
| `Phone` | Nullable(String) | 查询者手机号 |
| `IsSuspicious` | Nullable(Int16) | 是否可疑查询: 0=否, 1=是 |
| `RestoreStatus` | Nullable(Int32) | 还原状态 1 为已还原 |
| `FClientCode` | Nullable(String) | 经销商编号 |
| `FClientName` | Nullable(String) | 经销商名称 |
| `FGoodsCode` | Nullable(String) | 产品编号 |
| `FGoodsName` | Nullable(String) | 产品名称 |
| `BatchCode` | Nullable(String) | 批次号 |
| `Description` | Nullable(String) | 描述 |

---

## 附录：关键业务规则速查

| 编号 | 规则 | 说明 |
|------|------|------|
| 1 | **多租户隔离** | 所有业务查询必须带 `CustomerId` |
| 2 | **首购判断** | 只能用 `fls_firstbuy_member`，禁止从扫码表/活动表推断 |
| 3 | **复购判断** | 用 `mka_integraldetails`(PointType=0) + `afe_activity_record`(SuitableTarget='Customer', IsRebate=0) 双源 UNION |
| 4 | **活动参与统计** | 必须排除返利: `IsRebate = 0 OR IsRebate IS NULL` |
| 5 | **ParticipantId 含义** | 取决于 `afe_activity.SuitableTarget`，只有 Customer 时才是会员ID |
| 6 | **积分余额** | `AvailablePoints = TotalPoints - UsePoints`，禁止用 `mka_integraldetails` 累加 |
| 7 | **积分规则优先级** | `mka_clientintegralruels`（经销商专属）> `mka_integralruels`（产品通用） |
| 8 | **扫码 ≠ 购买** | 禁止用 `afe_scanqrcode_record` 分析首购或复购 |
| 9 | **经销商双表** | `bis_client`（蜂铃端）≠ `lgs_clients`（物流端），主键和字段命名不同 |
| 10 | **IsChannelAwarded** | 0=消费者积分扫码（动销），1=渠道奖励扫码 |

---

> 本文档数据直接从 ClickHouse `system.tables` 和 `system.columns` 实时查询生成，反映了线上数据库的实际表结构。
