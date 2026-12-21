import os
import tempfile
from hashlib import sha256
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.api.workspaces import workspace_for
from app.auth import Auth
from app.config import MAX_UPLOAD, settings
from app.db.models import SpecDocument
from app.db.session import DB
from app.knowledge.retriever import search

router = APIRouter(prefix="/api/workspaces/{workspace_id}", tags=["specification library"])


class DocumentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    doc_version: str
    ingest_status: str
    file_sha256: str


class SearchFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doc_version: str | None = None
    domain: str | None = None
    module: str | None = None
    api_name: str | None = None
    severity: str | None = None


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    filters: SearchFilters = Field(default_factory=SearchFilters)
    top_n: int = Field(default=8, ge=1, le=24)


@router.post("/documents", status_code=202, response_model=DocumentView)
def upload(
    workspace_id: UUID,
    file: UploadFile,
    identity: Auth,
    db: DB,
    doc_version: Annotated[str, Form(min_length=1, max_length=64)] = "1",
) -> SpecDocument:
    workspace_for(db, identity.tenant_id, workspace_id)
    filename = Path((file.filename or "specification").replace("\\", "/")).name
    extension = Path(filename).suffix.casefold()
    if extension not in {".pdf", ".docx", ".md"}:
        raise HTTPException(415, "Supported documents: PDF, DOCX, Markdown")
    directory = (
        settings().workspace_dir.resolve().parent / "documents" / identity.tenant_id / str(workspace_id)
    )
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    raw = file.file.read(MAX_UPLOAD + 1)
    if not raw or len(raw) > MAX_UPLOAD:
        raise HTTPException(413, "File is empty or exceeds 25 MiB")
    if (extension == ".pdf" and not raw.startswith(b"%PDF-")) or (
        extension == ".docx" and not raw.startswith(b"PK\x03\x04")
    ):
        raise HTTPException(415, "File contents do not match the extension")
    digest = sha256(raw).hexdigest()
    key = sha256(f"{workspace_id}:{digest}:{doc_version}".encode()).hexdigest()
    destination = directory / f"{digest}{extension}"
    if not destination.exists():
        fd, temp = tempfile.mkstemp(dir=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, destination)
        finally:
            Path(temp).unlink(missing_ok=True)
    db.execute(
        insert(SpecDocument)
        .values(
            id=uuid4(),
            tenant_id=identity.tenant_id,
            workspace_id=workspace_id,
            title=filename[:255],
            doc_version=doc_version,
            file_sha256=digest,
            storage_uri=str(destination),
            ingest_status="pending",
            idempotency_key=key,
        )
        .on_conflict_do_nothing(index_elements=["workspace_id", "idempotency_key"])
    )
    document = db.scalars(
        select(SpecDocument).where(
            SpecDocument.tenant_id == identity.tenant_id,
            SpecDocument.workspace_id == workspace_id,
            SpecDocument.idempotency_key == key,
        )
    ).one()
    db.commit()
    if document.ingest_status in {"pending", "failed"}:
        from app.workers.ingest_tasks import ingest

        try:
            ingest.apply_async(args=(identity.tenant_id, str(document.id)), queue="doc_ingest")
        except Exception as exc:
            raise HTTPException(503, "Document saved. Retry upload to queue ingestion.") from exc
    return document


@router.get("/documents", response_model=list[DocumentView])
def documents(workspace_id: UUID, identity: Auth, db: DB) -> list[SpecDocument]:
    workspace_for(db, identity.tenant_id, workspace_id)
    return list(
        db.scalars(
            select(SpecDocument)
            .where(
                SpecDocument.tenant_id == identity.tenant_id,
                SpecDocument.workspace_id == workspace_id,
            )
            .order_by(SpecDocument.created_at.desc())
        )
    )


@router.get("/documents/{doc_id}/status", response_model=DocumentView)
def status(workspace_id: UUID, doc_id: UUID, identity: Auth, db: DB) -> SpecDocument:
    document = db.scalar(
        select(SpecDocument).where(
            SpecDocument.tenant_id == identity.tenant_id,
            SpecDocument.workspace_id == workspace_id,
            SpecDocument.id == doc_id,
        )
    )
    if document is None:
        raise HTTPException(404, "Document not found")
    return document


@router.post("/search")
def query(workspace_id: UUID, body: SearchRequest, identity: Auth, db: DB):
    workspace = workspace_for(db, identity.tenant_id, workspace_id)
    return search(db, workspace, body.query, body.filters.model_dump(exclude_none=True), body.top_n)
