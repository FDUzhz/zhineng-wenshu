import requests
import json

# ================= 配置项 =================
API_BASE = "http://localhost:8080"  # 替换为您后端的真实地址
ACCESS_TOKEN = "REDACTED_CREDENTIAL"      # 替换为您登录后获取的 Token
TENANT_ID = "42"          # 替换为您的 tenant_id
USERNAME = "admin42"             # 替换为您的用户名

# 认证头
headers = {
    "Authorization": f"Bearer {ACCESS_TOKEN}",
    "Content-Type": "application/json"
}

# ================= 待导入数据 =================

business_rules = [
    {"content": "注册会员数定义：历史累计注册会员总量，以 mka_memberses.Id 全局去重统计，时间过滤用 CreatedTime。"},
    {"content": "新增会员数定义：周期内首次注册数量，按 mka_memberses.CreatedTime 过滤。不等于首购人数。"},
    {"content": "活跃会员数定义：周期内在扫码表有有效记录的去重会员。必须过滤 UserId > 0 且 UserId 不为空。"},
    {"content": "流失会员数定义：距最近一次扫码行为超过 N 天（默认 90 天）或从未扫码的会员。"},
    {"content": "复购会员数定义：产生 2 次及以上购买。需合并 mka_integraldetails (收入积分) 和 afe_activity_record (参与记录)。"},
    {"content": "首购会员数定义：首购判断唯一来源是 fls_firstbuy_member。禁止从扫码或活动表推断。"},
    {"content": "召回会员数定义：曾流失会员在统计周期内重新产生有效购买（积分/活动）。"},
    {"content": "会员留存率定义：某注册队列在后续第 N 天仍有有效扫码或积分行为的比例。"},
    {"content": "渠道动销率：渠道有扫码出库信号的 SKU 数占在库 SKU 总数的比例。"},
    {"content": "窜出次数定义：afe_scanqrcode_record.IsFleeing = 1 的记录总次数。"},
    {"content": "活动参与次数定义：排除返利记录 (IsRebate=0) 后的消费者活动流水量。"},
    {"content": "活动参与人数定义：SuitableTarget='Customer' 且排除返利后的去重 ParticipantId。"},
    {"content": "活动拉新会员数：参与活动且注册时间在活动期间内的去重会员。"},
    {"content": "积分参与次数定义：仅查询 mka_integraldetails 表中 PointType=0 的记录。"},
    {"content": "隔离规则：所有查询必须强制包含 WHERE CustomerId = ? 以实现租户隔离。"},
    {"content": "语法规则：MySQL 5.7 环境，严禁使用 WITH (CTE) 或 ROW_NUMBER() 等窗口函数。"}
]

sql_training = [
  {"question": "查询积分收入最多的前10名会员", "sql": "SELECT UserId, SUM(Points) as total FROM mka_integraldetails WHERE CustomerId = ? AND PointType = 0 GROUP BY UserId ORDER BY total DESC LIMIT 10;"},
  {"question": "查询某活动中奖金额前三的会员", "sql": "SELECT r.ParticipantId, SUM(aw.Amount) as total FROM afe_activity_award aw JOIN afe_activity_record r ON aw.RecordId = r.RecordId WHERE aw.CustomerId = ? AND aw.ActivityId = ? GROUP BY r.ParticipantId ORDER BY total DESC LIMIT 3;"},
  {"question": "查询所有中奖并已核销的记录", "sql": "SELECT * FROM afe_activity_award WHERE CustomerId = ? AND Status = 2;"},
  {"question": "统计本月活跃会员数", "sql": "SELECT COUNT(DISTINCT UserId) FROM afe_scanqrcode_record WHERE CustomerId = ? AND CreatedAt BETWEEN ? AND ? AND UserId > 0;"},
  {"question": "统计活动参与人数（去重）", "sql": "SELECT COUNT(DISTINCT r.ParticipantId) FROM afe_activity_record r INNER JOIN afe_activity a ON a.ActivityId = r.ActivityId WHERE a.CustomerId = ? AND a.SuitableTarget = 'Customer' AND (r.IsRebate = 0 OR r.IsRebate IS NULL);"},
  {"question": "统计扫码会员的平均积分余额", "sql": "SELECT AVG(TotalPoints - UsePoints) FROM mka_memberses WHERE CustomerId = ? AND Id IN (SELECT DISTINCT UserId FROM afe_scanqrcode_record);"},
  {"question": "查询导购积分结余排行", "sql": "SELECT Name, (TotalPoints - UsePoints) as balance FROM mka_promoters WHERE CustomerId = ? ORDER BY balance DESC;"},
  {"question": "查询扫码窜货率最高的产品", "sql": "SELECT GoodsName, SUM(IsFleeing)/COUNT(*) as rate FROM afe_scanqrcode_record WHERE CustomerId = ? GROUP BY GoodsId, GoodsName ORDER BY rate DESC;"},
  {"question": "查询会员可用积分余额", "sql": "SELECT Id, Phone, (TotalPoints - UsePoints) AS AvailablePoints FROM mka_memberses WHERE CustomerId = ? AND Id = ?;"},
  {"question": "查询参与返利模式的渠道排行", "sql": "SELECT RebateMode, COUNT(*) FROM afe_activity_record WHERE CustomerId = ? AND IsRebate = 1 GROUP BY RebateMode;"},
  {"question": "统计各渠道拉新率排行", "sql": "SELECT ClientName, COUNT(DISTINCT Id) / (SELECT COUNT(*) FROM mka_memberses WHERE CustomerId = ?) as pull_rate FROM mka_memberses WHERE CustomerId = ? GROUP BY ClientName;"},
  {"question": "查询流失会员数量", "sql": "SELECT COUNT(DISTINCT m.Id) FROM mka_memberses m LEFT JOIN (SELECT UserId, MAX(CreatedAt) AS last_active FROM afe_scanqrcode_record WHERE CustomerId = ? GROUP BY UserId) latest ON m.Id = latest.UserId WHERE m.CustomerId = ? AND (latest.last_active IS NULL OR latest.last_active < DATE_SUB(NOW(), INTERVAL 90 DAY));"},
  {"question": "统计会员标签覆盖分布", "sql": "SELECT TagId, COUNT(*) FROM fls_member_tag WHERE CustomerId = ? GROUP BY TagId;"},
  {"question": "查询高价值活跃会员列表", "sql": "SELECT m.Id FROM mka_memberses m JOIN afe_scanqrcode_record s ON m.Id = s.UserId WHERE m.CustomerId = ? AND m.TotalPoints > 5000 GROUP BY m.Id HAVING COUNT(s.RecordId) > 10;"},
  {"question": "按归属门店统计新增会员数", "sql": "SELECT m.StoreName, COUNT(DISTINCT m.Id) AS 新增会员数 FROM mka_memberses m WHERE m.CustomerId = ? AND m.CreatedTime BETWEEN ? AND ? GROUP BY m.StoreId, m.StoreName;"},
  {"question": "查看各门店积分兑换次数", "sql": "SELECT StoreName, COUNT(*) FROM mka_integraldetails WHERE CustomerId = ? AND PointType = 1 GROUP BY StoreId, StoreName;"},
  {"question": "统计近7天的新增会员趋势", "sql": "SELECT DATE(CreatedTime) as day, COUNT(*) FROM mka_memberses WHERE CustomerId = ? AND CreatedTime >= DATE_SUB(CURDATE(), INTERVAL 7 DAY) GROUP BY day;"},
  {"question": "统计渠道积分收入情况", "sql": "SELECT ClientName, SUM(Points) FROM mka_integraldetails WHERE CustomerId = ? AND PointType = 0 GROUP BY ClientId, ClientName;"},
  {"question": "统计指定活动的礼品领取率", "sql": "SELECT PrizeName, SUM(CASE WHEN Status = 1 THEN 1 ELSE 0 END) / COUNT(*) AS 领取率 FROM afe_activity_award WHERE CustomerId = ? AND ActivityId = ? GROUP BY PrizeName;"},
  {"question": "查询已同步资产的动销SKU数", "sql": "SELECT COUNT(DISTINCT GoodsId) FROM afe_scanqrcode_record WHERE CustomerId = ? AND IsChannelAwarded = 0;"},
  {"question": "查询近30天无积分收入的会员", "sql": "SELECT Id FROM mka_memberses WHERE CustomerId = ? AND Id NOT IN (SELECT UserId FROM mka_integraldetails WHERE CreatedTime >= DATE_SUB(NOW(), INTERVAL 30 DAY));"},
  {"question": "按小时分析扫码活跃度", "sql": "SELECT DATE_FORMAT(CreatedAt, '%Y-%m-%d %H:00') AS 时段, COUNT(*) AS 参与量 FROM afe_activity_record WHERE CustomerId = ? AND (IsRebate = 0 OR r.IsRebate IS NULL) GROUP BY 时段;"},
  {"question": "按月统计积分发放总量", "sql": "SELECT DATE_FORMAT(CreatedTime, '%Y-%m') as month, SUM(Points) FROM mka_integraldetails WHERE CustomerId = ? AND PointType = 0 GROUP BY month;"},
  {"question": "统计活动参与的地理热力分布", "sql": "SELECT Province, COUNT(*) FROM afe_activity_record WHERE CustomerId = ? GROUP BY Province;"},
  {"question": "查询会员注册渠道分布", "sql": "SELECT ClientName, COUNT(*) FROM mka_memberses WHERE CustomerId = ? GROUP BY ClientName;"}
]

def import_rules():
    print(f"--- 正在导入业务规则 ({len(business_rules)}条) ---")
    url = f"{API_BASE}/api/train_doc"
    for item in business_rules:
        payload = {
            "content": item["content"],
            "username": USERNAME,
            "scope": "global",
            "tenant_id": TENANT_ID
        }
        try:
            resp = requests.post(url, json=payload, headers=headers)
            if resp.status_code == 200:
                print(f"成功导入: {item['content'][:50]}...")
            else:
                print(f"导入失败: {resp.text}")
        except Exception as e:
            print(f"请求异常: {e}")

def import_sql():
    print(f"\n--- 正在导入 SQL 经验库 ({len(sql_training)}条) ---")
    url = f"{API_BASE}/api/training"
    for item in sql_training:
        payload = {
            "question": item["question"],
            "sql": item["sql"],
            "tenant_id": TENANT_ID
        }
        try:
            resp = requests.post(url, json=payload, headers=headers)
            if resp.status_code == 200:
                print(f"成功导入 SQL: {item['question']}")
            else:
                print(f"导入失败: {resp.text}")
        except Exception as e:
            print(f"请求异常: {e}")

if __name__ == "__main__":
    import_rules()
    # import_sql()
    print("\n所有数据同步完成。")