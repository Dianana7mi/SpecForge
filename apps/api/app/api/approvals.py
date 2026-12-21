from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.runs import advance, run_for
from app.audit.trace_logger import append
from app.auth import Auth
from app.db.models import ApprovalTicket
from app.db.session import DB
from app.runtime.receipt_store import workspace_session

router = APIRouter(prefix="/api", tags=["approvals"])


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected"]
    comment: str = Field(default="", max_length=500)


def view(ticket: ApprovalTicket) -> dict:
    return {
        "id": ticket.id,
        "run_id": ticket.run_id,
        "call_id": ticket.call_id,
        "tool_name": ticket.tool_name,
        "permission_scope": ticket.permission_scope,
        "param_digest": ticket.param_digest,
        "payload_preview": ticket.payload_preview,
        "decision": ticket.decision,
        "reviewer": ticket.reviewer_id,
        "comment": ticket.comment,
        "decided_at": ticket.decided_at,
    }


@router.get("/runs/{run_id}/approvals")
def approvals(run_id: UUID, identity: Auth, db: DB) -> list[dict]:
    run_for(db, identity.tenant_id, run_id)
    return [
        view(ticket)
        for ticket in db.scalars(
            select(ApprovalTicket)
            .where(
                ApprovalTicket.run_id == run_id,
                ApprovalTicket.tenant_id == identity.tenant_id,
            )
            .order_by(ApprovalTicket.created_at)
        )
    ]


@router.post("/approvals/{ticket_id}/decision")
def decide(ticket_id: UUID, body: Decision, identity: Auth, db: DB, background: BackgroundTasks) -> dict:
    query = select(ApprovalTicket).where(
        ApprovalTicket.id == ticket_id, ApprovalTicket.tenant_id == identity.tenant_id
    )
    ticket = db.scalar(query)
    if ticket is None:
        raise HTTPException(404, "Approval not found")
    run = run_for(db, identity.tenant_id, ticket.run_id)
    with workspace_session(run.workspace_id) as locked:
        current = locked.scalars(query.with_for_update()).one()
        if current.decision != "pending":
            if current.decision != body.decision:
                raise HTTPException(409, "This decision is already final")
            return view(current)
        current.decision = body.decision
        current.reviewer_id = identity.subject
        current.comment = body.comment
        current.decided_at = datetime.now(UTC)
        locked.commit()
        append(
            run,
            "approval.resolved",
            {
                "ticket_id": str(ticket_id),
                "decision": body.decision,
                "reviewer": identity.subject,
                "param_digest": current.param_digest,
            },
        )
        background.add_task(advance, run.tenant_id, run.workspace_id, run.id, recovered=True)
        return view(current)
