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
    username: str = "default_user"

class RunSQLRequest(BaseModel):
    sql: str
    db: str = "mysql_sales_db"

class AnalyzeRequest(BaseModel):
    query: str
    data: list
    llm_id: str = None # 已支持多租户令牌

class TrainTablesRequest(BaseModel):
    tables: list[str]

class DocRequest(BaseModel):
    content: str
    username: str = "default_user" 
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
    temperature: float = None           # 基础SQL与总结 (默认 0.1)
    temperature_analyze: float = None   # 深度洞察 (默认 0.2)
    temperature_suggest: float = None   # 推荐问题 (默认 0.8)
    context_len: int = None
    max_limit: int = None
    rbac_policies: dict = None
    timeout: int = None
    saved_llms: list = None
    default_llm_id: str = None

class ExtractRuleRequest(BaseModel):
    history: list
    llm_id: str = None
    username: str = "default_user" 
    scope: str = "personal"

class RefreshSuggestionsRequest(BaseModel):
    llm_id: str = None

class AnswerFeedbackRequest(BaseModel):
    username: str = "default_user"
    query: str
    answer: str
    sql: str = None
    feedback_type: str

class DataSourceSwitchRequest(BaseModel):
    source_id: str