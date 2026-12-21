from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.runs import run_for
from app.api.workspaces import workspace_for
from app.auth import Auth
from app.db.models import AuditClaim, SpecDocument, SpecEvidence, VerificationEvidence
from app.db.session import DB
from app.knowledge.retriever import evidence_view
from app.runtime.file_ops import current_tree

router = APIRouter(prefix="/api", tags=["audit and provenance"])


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["verified", "conflict", "missing_condition", "stale_evidence", "ungrounded"]
    note: str = Field(min_length=1, max_length=1000)


def test_view(row: VerificationEvidence, tree: str) -> dict:
    return {
        "id": row.id,
        "receipt_id": row.receipt_id,
        "exit_code": row.exit_code,
        "passed_count": row.passed_count,
        "failed_count": row.failed_count,
        "command": row.command,
        "stdout_snippet": row.stdout_snippet,
        "workspace_tree_hash": row.workspace_tree_hash,
        "is_stale": row.is_stale or row.workspace_tree_hash != tree,
        "invalidated_by_receipt": row.invalidated_by_receipt,
        "log_url": f"/api/runs/{row.run_id}/verification/{row.id}/log",
        "created_at": row.created_at,
    }


@router.get("/runs/{run_id}/audit")
def audit(run_id: UUID, identity: Auth, db: DB) -> dict:
    run = run_for(db, identity.tenant_id, run_id)
    ws = workspace_for(db, identity.tenant_id, run.workspace_id)
    tree = current_tree(Path(ws.repo_root_path))
    evidence_rows = list(
        db.scalars(
            select(VerificationEvidence)
            .where(
                VerificationEvidence.tenant_id == identity.tenant_id,
                VerificationEvidence.run_id == run_id,
            )
            .order_by(VerificationEvidence.created_at.desc())
        )
    )
    dynamic = {item.id: test_view(item, tree) for item in evidence_rows}
    rows = list(
        db.scalars(
            select(AuditClaim)
            .where(
                AuditClaim.tenant_id == identity.tenant_id,
                AuditClaim.run_id == run_id,
            )
            .order_by(AuditClaim.created_at)
        )
    )
    ids = {id_ for row in rows for id_ in row.static_evidence_ids}
    static = {
        row.id: evidence_view(row)
        for row in db.scalars(
            select(SpecEvidence).where(
                SpecEvidence.tenant_id == identity.tenant_id,
                SpecEvidence.workspace_id == ws.id,
                SpecEvidence.id.in_(ids),
            )
        )
    }
    claims = []
    for row in rows:
        verification = [dynamic[id_] for id_ in row.dynamic_evidence_ids if id_ in dynamic]
        status = row.verify_status
        if (
            status == "verified"
            and row.dynamic_evidence_ids
            and not any(
                not item["is_stale"] and item["exit_code"] == 0 and item["passed_count"] > 0
                for item in verification
            )
        ):
            status = "stale_evidence"
        claims.append(
            {
                "id": row.id,
                "claim_text": row.claim_text,
                "verify_status": status,
                "mismatch": row.mismatch_detail_json,
                "history": row.human_revision_history,
                "static": [static[id_] for id_ in row.static_evidence_ids if id_ in static],
                "dynamic": verification,
            }
        )
    return {
        "run_id": run_id,
        "task_status": run.task_status,
        "workspace_tree_hash": tree,
        "all_verified": bool(claims) and all(item["verify_status"] == "verified" for item in claims),
        "verification": list(dynamic.values()),
        "claims": claims,
    }


@router.patch("/audit-claims/{claim_id}/revision")
def revise(claim_id: UUID, body: Revision, identity: Auth, db: DB) -> dict:
    claim = db.scalar(
        select(AuditClaim)
        .where(
            AuditClaim.tenant_id == identity.tenant_id,
            AuditClaim.id == claim_id,
        )
        .with_for_update()
    )
    if claim is None:
        raise HTTPException(404, "Audit claim not found")
    previous = claim.human_revision_history
    item = {
        "reviewer_id": identity.subject,
        "timestamp": datetime.now(UTC).isoformat(),
        "previous_status": previous[-1]["new_status"] if previous else claim.verify_status,
        "new_status": body.status,
        "note": body.note,
    }
    claim.human_revision_history = [*previous, item]
    db.commit()
    return item


@router.get("/runs/{run_id}/verification/{evidence_id}/log")
def verification_log(run_id: UUID, evidence_id: UUID, identity: Auth, db: DB) -> FileResponse:
    row = db.scalar(
        select(VerificationEvidence).where(
            VerificationEvidence.tenant_id == identity.tenant_id,
            VerificationEvidence.run_id == run_id,
            VerificationEvidence.id == evidence_id,
        )
    )
    if row is None:
        raise HTTPException(404, "Verification log not found")
    return FileResponse(row.log_artifact_uri, media_type="text/plain", filename="verification.log")


@router.get("/workspaces/{workspace_id}/documents/{doc_id}/source")
def source(workspace_id: UUID, doc_id: UUID, identity: Auth, db: DB) -> FileResponse:
    row = db.scalar(
        select(SpecDocument).where(
            SpecDocument.tenant_id == identity.tenant_id,
            SpecDocument.workspace_id == workspace_id,
            SpecDocument.id == doc_id,
        )
    )
    if row is None:
        raise HTTPException(404, "Spec document not found")
    return FileResponse(row.storage_uri, filename=row.title)
