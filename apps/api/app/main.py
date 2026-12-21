from collections.abc import Callable

import httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from redis import Redis
from sqlalchemy import text

from app.api.approvals import router as approval_router
from app.api.audits import router as audit_router
from app.api.documents import router as document_router
from app.api.runs import router as run_router
from app.api.workspaces import router as workspace_router
from app.config import settings
from app.db.session import engine

app = FastAPI(title="SpecForge")
app.include_router(workspace_router)
app.include_router(document_router)
app.include_router(run_router)
app.include_router(approval_router)
app.include_router(audit_router)


@app.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


def check_postgres() -> None:
    with engine().connect() as db:
        db.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        db.execute(text("SELECT id FROM workspaces LIMIT 1"))


def check_redis() -> None:
    with Redis.from_url(
        settings().redis_url.get_secret_value(), socket_timeout=2, socket_connect_timeout=2
    ) as client:
        client.ping()


def check_qdrant() -> None:
    httpx.get(f"{settings().qdrant_url.rstrip('/')}/readyz", timeout=2, trust_env=False).raise_for_status()


@app.get("/health/ready")
def ready() -> JSONResponse:
    checks: dict[str, Callable[[], None]] = {
        "postgres": check_postgres,
        "redis": check_redis,
        "qdrant": check_qdrant,
    }
    results = {}
    for name, check in checks.items():
        try:
            check()
            results[name] = "ok"
        except Exception:
            results[name] = "unavailable"
    available = all(result == "ok" for result in results.values())
    return JSONResponse(
        {"status": "ok" if available else "unavailable", "checks": results},
        status_code=200 if available else 503,
    )
