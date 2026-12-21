import os
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import delete, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import Identity, issue_token
from app.db.models import Base, SpecDocument, Workspace
from app.db.session import engine

pytestmark = pytest.mark.integration


def headers(tenant: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_token(Identity(tenant_id=tenant, subject='tester'), 10)}"}


def test_postgres_migration_matches_models():
    schema = inspect(engine())
    assert set(Base.metadata.tables) <= set(schema.get_table_names())
    for table in Base.metadata.sorted_tables:
        database_columns = {column["name"] for column in schema.get_columns(table.name)}
        assert database_columns == {column.name for column in table.columns}


def test_workspace_creation_readback_and_tenant_isolation():
    tenant, other = f"test-{uuid4().hex}", f"other-{uuid4().hex}"
    url = os.getenv("SF_TEST_API_URL", "http://api:8000")
    try:
        with httpx.Client(base_url=url, timeout=10, trust_env=False) as client:
            assert client.get("/health/ready").json()["checks"] == dict.fromkeys(
                ("postgres", "redis", "qdrant"), "ok"
            )
            assert client.post("/api/workspaces", json={"name": "Contract demo"}).status_code == 401
            assert (
                client.post(
                    "/api/workspaces",
                    headers=headers(tenant),
                    json={"name": "Bad path", "repo_root_path": "/"},
                ).status_code
                == 422
            )
            create = client.post("/api/workspaces", headers=headers(tenant), json={"name": "Contract demo"})
            assert create.status_code == 201, create.text
            workspace_id = UUID(create.json()["id"])
            path = f"/api/workspaces/{workspace_id}"
            assert client.get(path, headers=headers(tenant)).json() == create.json()
            assert client.get(path, headers={**headers(other), "X-Tenant-ID": tenant}).status_code == 404
            assert client.get("/api/workspaces", headers=headers(other)).json() == []
            assert client.get("/api/workspaces", headers=headers(tenant)).json() == [create.json()]

        with Session(engine()) as db:
            workspace = db.get(Workspace, workspace_id)
            assert workspace is not None and workspace.tenant_id == tenant
            assert Path(workspace.repo_root_path).is_dir()
            db.add(
                SpecDocument(
                    tenant_id=other,
                    workspace_id=workspace_id,
                    title="wrong tenant",
                    doc_version="1",
                    file_sha256="0" * 64,
                    storage_uri="private://wrong-tenant",
                    ingest_status="pending",
                    idempotency_key="cross-tenant",
                )
            )
            with pytest.raises(IntegrityError):
                db.commit()
    finally:
        with Session(engine()) as db:
            paths = db.scalars(select(Workspace.repo_root_path).where(Workspace.tenant_id == tenant)).all()
            db.execute(delete(Workspace).where(Workspace.tenant_id == tenant))
            db.commit()
        for path in paths:
            Path(path).rmdir()
            Path(path).parent.rmdir()


@pytest.mark.parametrize("queue", ["doc_ingest", "sandbox_exec"])
def test_real_celery_worker_consumes_queue(queue):
    from app.workers.celery_app import probe

    result = probe.apply_async(queue=queue)
    assert result.get(timeout=30) == "ok"
