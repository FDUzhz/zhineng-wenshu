from pydantic import BaseModel

class TrainRequest(BaseModel):
    question: str
    sql: str

class DBConnectRequest(BaseModel):
    db_type: str
    host: str
    port: int
    username: str
    password: str
    database: str

class LLMConfigRequest(BaseModel):
    api_key: str = None
    base_url: str = None
    model: str = None

class AskRequest(BaseModel):
    query: str
    db: str = "mysql_sales_db"
    history: list = []
    username: str = None

class RunSQLRequest(BaseModel):
    sql: str
    db: str = "mysql_sales_db"
    username: str = None

class AnalyzeRequest(BaseModel):
    query: str
    data: list

class TrainTablesRequest(BaseModel):
    tables: list[str]

class DocRequest(BaseModel):
    content: str

class LoginRequest(BaseModel):
    username: str
    password: str

class RoleUpdateRequest(BaseModel):
    role: str

class AddUserRequest(BaseModel):
    username: str
    password: str
    role: str
    hide_sql_source: bool = False

class HideSQLSettingRequest(BaseModel):
    hide_sql_source: bool
    operator_username: str = None

# 新增：全局系统配置请求体
class SystemSettingsRequest(BaseModel):
    api_key: str = None
    base_url: str = None
    model: str = None
    temperature: float = None
    context_len: int = None
    max_limit: int = None
    rbac_policies: dict = None
    timeout: int = None