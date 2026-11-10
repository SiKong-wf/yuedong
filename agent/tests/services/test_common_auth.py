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
