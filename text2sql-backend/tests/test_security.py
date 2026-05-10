"""
测试安全模块：JWT 认证、SQL 安全校验。
"""
import pytest
from fastapi.testclient import TestClient

from core.security import create_access_token, get_current_user, SECRET_KEY


class TestJWT:
    """JWT 令牌签发与校验。"""

    def test_create_and_decode_token(self):
        """签发令牌后能解码出原始数据。"""
        import jwt
        data = {"username": "admin", "role": "admin", "tenant_id": "test"}
        token = create_access_token(data)
        payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
        assert payload["username"] == "admin"
        assert payload["tenant_id"] == "test"
        assert "exp" in payload

    def test_expired_token_raises(self):
        """过期令牌应抛出 401。"""
        import jwt
        from datetime import datetime, timedelta
        expire = datetime.utcnow() - timedelta(hours=1)
        token = jwt.encode(
            {"username": "admin", "exp": expire},
            SECRET_KEY,
            algorithm="HS256"
        )
        from fastapi import HTTPException
        from fastapi.security import HTTPAuthorizationCredentials
        creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
        with pytest.raises(HTTPException) as exc:
            get_current_user(creds)
        assert exc.value.status_code == 401

    def test_invalid_token_raises(self):
        """伪造令牌应抛出 401。"""
        from fastapi import HTTPException
        from fastapi.security import HTTPAuthorizationCredentials
        creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials="not.a.valid.token")
        with pytest.raises(HTTPException) as exc:
            get_current_user(creds)
        assert exc.value.status_code == 401


class TestSQLSafety:
    """SQL 安全校验。"""

    def _make_mock_vn(self):
        from unittest.mock import MagicMock
        vn = MagicMock()
        # Import and use the real is_sql_safe from CustomizedVanna
        from core.vanna_custom import CustomizedVanna
        vn.is_sql_safe = CustomizedVanna.is_sql_safe
        vn._is_sql_safe_instance = vn
        return vn

    def test_safe_select_passes(self):
        """正常 SELECT 应通过安全校验。"""
        from core.vanna_custom import CustomizedVanna
        vn = self._make_mock_vn()
        assert vn.is_sql_safe(vn, "SELECT * FROM users") is True

    def test_drop_table_blocked(self):
        """DROP TABLE 应被拦截。"""
        vn = self._make_mock_vn()
        assert vn.is_sql_safe(vn, "DROP TABLE users") is False

    def test_delete_blocked(self):
        """DELETE 应被拦截。"""
        vn = self._make_mock_vn()
        assert vn.is_sql_safe(vn, "DELETE FROM users WHERE id = 1") is False

    def test_insert_blocked(self):
        """INSERT 应被拦截。"""
        vn = self._make_mock_vn()
        assert vn.is_sql_safe(vn, "INSERT INTO users VALUES (1)") is False

    def test_update_blocked(self):
        """UPDATE 应被拦截。"""
        vn = self._make_mock_vn()
        assert vn.is_sql_safe(vn, "UPDATE users SET name = 'test'") is False

    def test_merge_blocked(self):
        """MERGE 应被拦截（Phase 3 安全加固新增）。"""
        vn = self._make_mock_vn()
        assert vn.is_sql_safe(vn, "MERGE INTO users USING source ON users.id = source.id WHEN MATCHED THEN UPDATE SET name = source.name") is False

    def test_create_blocked(self):
        """CREATE 应被拦截（Phase 3 安全加固新增）。"""
        vn = self._make_mock_vn()
        assert vn.is_sql_safe(vn, "CREATE TABLE hack (id INT)") is False

    def test_exec_blocked(self):
        """EXEC 应被拦截（Phase 3 安全加固新增）。"""
        vn = self._make_mock_vn()
        assert vn.is_sql_safe(vn, "EXEC sp_configure 'xp_cmdshell'") is False
