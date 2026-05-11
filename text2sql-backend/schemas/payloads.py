from typing import Optional
from pydantic import BaseModel

class TrainRequest(BaseModel):
    question: str
    sql: str

class DBConnectRequest(BaseModel):
    db_type: str
    host: Optional[str] = None
    port: Optional[int] = None
    username: Optional[str] = None
    password: Optional[str] = None
    database: Optional[str] = None
    sqlite_path: Optional[str] = None
    csv_path: Optional[str] = None
    csv_table_name: Optional[str] = None
    source_name: Optional[str] = None
    save_source: bool = True

class LLMConfigRequest(BaseModel):
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    model: Optional[str] = None

class AskRequest(BaseModel):
    query: str
    db_id: Optional[str] = None
    history: list = []
    llm_id: Optional[str] = None
    force_refresh: bool = False # 告诉后端是否跳过缓存

class RunSQLRequest(BaseModel):
    sql: str
    db: str = "mysql_sales_db"

class AnalyzeRequest(BaseModel):
    query: str
    data: list = []
    llm_id: Optional[str] = None
    sub_results: Optional[list] = None

class TrainTablesRequest(BaseModel):
    tables: list[str]

class DocRequest(BaseModel):
    content: str
    scope: str = "global"

class LoginRequest(BaseModel):
    tenant_id: Optional[str] = None
    username: str
    password: str

class RoleUpdateRequest(BaseModel):
    role: str

class AddUserRequest(BaseModel):
    username: str
    password: str
    role: str

class SystemSettingsRequest(BaseModel):
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    model: Optional[str] = None
    temperature: Optional[float] = None           
    temperature_analyze: Optional[float] = None   
    temperature_suggest: Optional[float] = None   
    context_len: Optional[int] = None
    max_limit: Optional[int] = None
    rbac_policies: Optional[dict] = None
    timeout: Optional[int] = None
    saved_llms: Optional[list] = None
    default_llm_id: Optional[str] = None

class ExtractRuleRequest(BaseModel):
    history: list
    llm_id: Optional[str] = None
    scope: str = "personal"

class RefreshSuggestionsRequest(BaseModel):
    llm_id: Optional[str] = None

class AnswerFeedbackRequest(BaseModel):
    query: str
    answer: str
    sql: Optional[str] = None
    feedback_type: str

class DataSourceSwitchRequest(BaseModel):
    source_id: str


class CreateTenantRequest(BaseModel):
    new_tenant_id: str        # 新企业标识 (如: tenant_aliyun)
    root_username: str        # 分配给该企业的超级管理员账号
    root_password: str        # 初始密码

class UpdateTenantRequest(BaseModel):
    name: Optional[str] = None
    root_username: Optional[str] = None
    root_password: Optional[str] = None

class SessionSyncRequest(BaseModel):
    id: str
    title: str
    db_name: str
    messages: Optional[list] = []

class DashboardSyncRequest(BaseModel):
    id: str
    name: str
    db_name: str
    items: Optional[list] = []

# ====== 复杂问题多智能体管线数据模型 ======

class SubTaskResult(BaseModel):
    """单个子任务的执行结果"""
    id: int
    query: str
    title: str = ""
    dependencies: Optional[list] = None
    execution: Optional[str] = None
    post_process: Optional[dict] = None
    derived_from: Optional[list] = None
    sql: Optional[str] = None
    data: Optional[list] = None
    chart_suggestion: Optional[str] = None
    error: Optional[str] = None
    elapsed_time: Optional[float] = None
    token_usage: Optional[dict] = None
    thought_process: Optional[str] = None
    sql_generation_prompt: Optional[str] = None
    matched_rules: Optional[list] = None