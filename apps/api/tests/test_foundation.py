import asyncio
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from app.auth import Identity, issue_token
from app.config import Settings, settings
from app.main import app


@pytest.mark.parametrize("tenant", ["../outside", "/absolute", "bad/tenant", ".", "a" * 65])
def test_invalid_tenant_cannot_become_filesystem_path(tenant):
    with pytest.raises(ValidationError):
        Identity(tenant_id=tenant, subject="user")


def test_only_postgres_allowed():
    with pytest.raises(ValidationError, match="postgresql"):
        Settings(database_url="sqlite://", signing_key="x" * 32)


def test_liveness_is_independent_of_services():
    async def check():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://specforge"
        ) as client:
            assert (await client.get("/health/live")).json() == {"status": "ok"}
            assert (await client.get(f"/api/workspaces/{uuid4()}")).status_code == 401

    asyncio.run(check())


def test_invalid_signature_is_not_a_tenant_identity(monkeypatch):
    monkeypatch.setenv("SF_DATABASE_URL", "postgresql+psycopg://test@localhost/test")
    monkeypatch.setenv("SF_SIGNING_KEY", "ephemeral-test-signing-key-for-issuer")
    settings.cache_clear()
    token = issue_token(Identity(tenant_id="tenant", subject="test"), 1)
    monkeypatch.setenv("SF_SIGNING_KEY", "different-test-signing-key-for-server")
    settings.cache_clear()

    async def check():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://specforge"
        ) as client:
            response = await client.get("/api/workspaces", headers={"Authorization": f"Bearer {token}"})
            assert response.status_code == 401

    try:
        asyncio.run(check())
    finally:
        settings.cache_clear()
