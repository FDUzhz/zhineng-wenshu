from pydantic import BaseModel

class TrainRequest(BaseModel):
    question: str
    sql: str

class DBConnectRequest(BaseModel):
    db_type: str
    host: str = None
    port: int = None
    username: str = None
    password: str = None
    database: str = None
    sqlite_path: str = None
    csv_path: str = None
    csv_table_name: str = None
    source_name: str = None
    save_source: bool = True

class LLMConfigRequest(BaseModel):
    api_key: str = None
    base_url: str = None
    model: str = None

class AskRequest(BaseModel):
    query: str
    db_id: str = None
    history: list = []
    llm_id: str = None
    # username 和 tenant_id 已被 JWT Token 接管，从入参中剔除！

class RunSQLRequest(BaseModel):
    sql: str
    db: str = "mysql_sales_db"

class AnalyzeRequest(BaseModel):
    query: str
    data: list
    llm_id: str = None 

class TrainTablesRequest(BaseModel):
    tables: list[str]

class DocRequest(BaseModel):
    content: str
    scope: str = "global"

class LoginRequest(BaseModel):
    username: str
    password: str

class RoleUpdateRequest(BaseModel):
    role: str

class AddUserRequest(BaseModel):
    username: str
    password: str
    role: str

class SystemSettingsRequest(BaseModel):
    api_key: str = None
    base_url: str = None
    model: str = None
    temperature: float = None           
    temperature_analyze: float = None   
    temperature_suggest: float = None   
    context_len: int = None
    max_limit: int = None
    rbac_policies: dict = None
    timeout: int = None
    saved_llms: list = None
    default_llm_id: str = None

class ExtractRuleRequest(BaseModel):
    history: list
    llm_id: str = None
    scope: str = "personal"

class RefreshSuggestionsRequest(BaseModel):
    llm_id: str = None

class AnswerFeedbackRequest(BaseModel):
    query: str
    answer: str
    sql: str = None
    feedback_type: str

class DataSourceSwitchRequest(BaseModel):
    source_id: str


class CreateTenantRequest(BaseModel):
    new_tenant_id: str        # 新企业标识 (如: tenant_aliyun)
    root_username: str        # 分配给该企业的超级管理员账号
    root_password: str        # 初始密码

class SessionSyncRequest(BaseModel):
    id: str
    title: str
    db_name: str
    messages: list = []

class DashboardSyncRequest(BaseModel):
    id: str
    name: str
    db_name: str
    items: list = []