"""
pytest fixtures: 测试 DB、租户、用户、HTTP 客户端、Mock LLM。
"""
import pytest
import os
import sys
from unittest.mock import MagicMock, patch

# 确保 backend 根目录在 path 中
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from core.db import Base
from core.models import Tenant, User


@pytest.fixture(scope="function")
def test_db():
    """内存 SQLite 测试数据库，每次测试隔离。"""
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)


@pytest.fixture(scope="function")
def test_tenant(test_db):
    """创建测试租户和 admin 用户。"""
    tenant = Tenant(id="test_tenant", customer_id="test_tenant", settings={
        "temperature": 0.1,
        "context_len": 4,
        "max_limit": 500,
        "timeout": 30,
        "saved_llms": [{"id": "test_llm", "model": "gpt-4o-mini", "api_key": "sk-test", "base_url": "https://api.openai.com/v1"}],
        "default_llm_id": "test_llm",
        "saved_data_sources": [],
        "default_data_source_id": "",
    })
    user = User(username="admin", tenant_id="test_tenant", password_hash="admin123", role="admin")
    test_db.add(tenant)
    test_db.add(user)
    test_db.commit()
    return {"tenant": tenant, "user": user}


@pytest.fixture(scope="function")
def mock_llm_client():
    """Mock OpenAI client，返回预制的 SQL 响应。"""
    mock = MagicMock()
    # 默认成功响应
    mock_response = MagicMock()
    mock_response.choices = [
        MagicMock(message=MagicMock(content="<think>\n1. 业务意图：测试查询\n2. 取数步骤：先查表\n3. 技术映射：SELECT * FROM test\n</think>\n```sql\nSELECT 1 AS val\n```"))
    ]
    mock.chat.completions.create.return_value = mock_response
    return mock


@pytest.fixture(scope="function")
def mock_vanna():
    """Mock CustomizedVanna 实例，避免真实 ChromaDB/LLM 调用。"""
    vn = MagicMock()
    vn.is_sql_safe.return_value = True
    vn.run_sql.return_value = None  # 子类测试中覆盖
    vn.get_related_ddl.return_value = "CREATE TABLE test (id INT);"
    vn.get_related_documentation.return_value = []
    vn.get_similar_question_sql.return_value = []
    vn.get_training_data.return_value = None
    vn.dialect = "sqlite"
    vn.isolation_customer_id = None
    vn.config = {"dialect": "sqlite"}
    vn.model = "gpt-4o-mini"
    return vn


@pytest.fixture(scope="function")
def auth_headers():
    """生成测试 JWT token 和 headers。"""
    from core.security import create_access_token
    token = create_access_token({
        "username": "admin",
        "role": "admin",
        "tenant_id": "test_tenant",
    })
    return {"Authorization": f"Bearer {token}"}
