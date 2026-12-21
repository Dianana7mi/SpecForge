from datetime import UTC, datetime, timedelta
from difflib import unified_diff

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AgentRun, ApprovalTicket
from app.runtime.schema_validator import ToolError, digest


def preview_diff(path: str, old: bytes | None, new: bytes) -> dict:
    old_lines = (old or b"").decode().splitlines(keepends=True)
    new_lines = new.decode().splitlines(keepends=True)
    return {"path": path, "diff": "".join(unified_diff(old_lines, new_lines, f"a/{path}", f"b/{path}"))}


def ticket_for(
    db: Session, run: AgentRun, call_id: str, name: str, scope: str, params: dict, preview: dict | None = None
) -> ApprovalTicket:
    param_digest = digest(params)
    ticket = db.scalar(
        select(ApprovalTicket).where(
            ApprovalTicket.tenant_id == run.tenant_id,
            ApprovalTicket.run_id == run.id,
            ApprovalTicket.call_id == call_id,
            ApprovalTicket.tool_name == name,
            ApprovalTicket.permission_scope == scope,
            ApprovalTicket.param_digest == param_digest,
        )
    )
    if ticket is None:
        if preview is None:
            raise ToolError("APPROVAL_REQUIRED", "Exact tool arguments require a separate approval")
        ticket = ApprovalTicket(
            tenant_id=run.tenant_id,
            run_id=run.id,
            call_id=call_id,
            tool_name=name,
            permission_scope=scope,
            param_digest=param_digest,
            payload_preview=preview,
        )
        db.add(ticket)
        db.flush()
    return ticket


def assert_approved(
    db: Session, run: AgentRun, call_id: str, name: str, scope: str, params: dict
) -> ApprovalTicket:
    ticket = ticket_for(db, run, call_id, name, scope, params)
    if (
        ticket.decision != "approved"
        or ticket.decided_at is None
        or datetime.now(UTC) - ticket.decided_at > timedelta(hours=4)
    ):
        raise ToolError("APPROVAL_REQUIRED", "Approval is pending, expired or rejected")
    return ticket
