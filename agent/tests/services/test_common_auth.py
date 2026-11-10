import pytest
from fastapi import HTTPException

from app.config import settings
from services.common.auth import require_internal_token


def test_requires_matching_token(monkeypatch):
    monkeypatch.setattr(settings, "internal_token", "secret")
    with pytest.raises(HTTPException) as exc:
        require_internal_token(None)
    assert exc.value.status_code == 401
    assert require_internal_token("secret") is None


def test_empty_token_returns_500(monkeypatch):
    """未配置 INTERNAL_TOKEN 属于部署错误：fail-closed 返回 500 而不是 401。"""
    monkeypatch.setattr(settings, "internal_token", "")
    with pytest.raises(HTTPException) as exc:
        require_internal_token("")
    assert exc.value.status_code == 500
