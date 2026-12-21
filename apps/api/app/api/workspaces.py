from hashlib import sha256
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import Auth
from app.config import settings
from app.db.models import Workspace
from app.db.session import DB

router = APIRouter(prefix="/api/workspaces", tags=["workspaces"])


class WorkspaceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class WorkspaceView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    current_tree_hash: str
    bm25_index_version: int


def workspace_for(db: Session, tenant_id: str, workspace_id: UUID) -> Workspace:
    row = db.scalar(select(Workspace).where(Workspace.tenant_id == tenant_id, Workspace.id == workspace_id))
    if row is None:
        raise HTTPException(404, "Workspace not found")
    return row


def create_repo_directory(tenant_id: str, workspace_id: UUID) -> Path:
    base = settings().workspace_dir.resolve()
    tenant_dir = base / tenant_id
    tenant_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    if tenant_dir.resolve() != tenant_dir:
        raise HTTPException(409, "Invalid workspace directory")
    repo = tenant_dir / str(workspace_id)
    repo.mkdir(mode=0o700)
    return repo


@router.post("", status_code=201, response_model=WorkspaceView)
def create_workspace(body: WorkspaceCreate, identity: Auth, db: DB) -> Workspace:
    workspace_id = uuid4()
    root = create_repo_directory(identity.tenant_id, workspace_id)
    row = Workspace(
        id=workspace_id,
        tenant_id=identity.tenant_id,
        name=body.name,
        repo_root_path=str(root),
        current_tree_hash=sha256(b"").hexdigest(),
    )
    try:
        db.add(row)
        db.flush()
    except Exception:
        root.rmdir()
        raise
    db.commit()
    return row


@router.get("", response_model=list[WorkspaceView])
def list_workspaces(identity: Auth, db: DB) -> list[Workspace]:
    return list(
        db.scalars(
            select(Workspace).where(Workspace.tenant_id == identity.tenant_id).order_by(Workspace.created_at)
        )
    )


@router.get("/{workspace_id}", response_model=WorkspaceView)
def get_workspace(workspace_id: UUID, identity: Auth, db: DB) -> Workspace:
    return workspace_for(db, identity.tenant_id, workspace_id)
