import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Annotated, Literal, cast
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.workspaces import workspace_for
from app.audit.trace_logger import append, read_events
from app.auth import Auth
from app.config import settings
from app.db.models import AgentRun, ToolReceipt, VerificationEvidence
from app.db.session import DB
from app.orchestrator.graph import run_graph
from app.orchestrator.state import SpecForgeState
from app.runtime.checkpoint import check_resume, latest, save
from app.runtime.file_ops import current_tree
from app.runtime.llm_adapter import Protocol, signature
from app.runtime.loop import catalog
from app.runtime.receipt_store import reconcile_file, workspace_session
from app.runtime.schema_validator import ToolError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["agent runs"])


class RunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    intent_type: Literal["spec_qa", "spec_to_patch", "compliance_audit", "bugfix"] | None = None
    provider_protocol: Protocol = "responses"
    required_subjects: list[Annotated[str, StringConstraints(min_length=1, max_length=128)]] = Field(
        default_factory=list,
        max_length=12,
    )
    max_tokens: int = Field(default=72000, ge=2000, le=250000)
    max_tool_calls: int = Field(default=18, ge=1, le=48)
    max_retries: int = Field(default=2, ge=0, le=5)
    timeout_seconds: int = Field(default=900, ge=30, le=3600)


def run_for(db: Session, tenant: str, run_id: UUID) -> AgentRun:
    row = db.scalar(select(AgentRun).where(AgentRun.tenant_id == tenant, AgentRun.id == run_id))
    if row is None:
        raise HTTPException(404, "Run not found")
    return row


def view(run: AgentRun) -> dict:
    return {
        "id": run.id,
        "workspace_id": run.workspace_id,
        "user_query": run.user_query,
        "task_status": run.task_status,
        "verification_status": run.verification_status,
        "model_name": run.model_name,
        "provider_protocol": run.provider_protocol,
        "budget_used": run.budget_used_json,
        "created_at": run.created_at,
    }


def prepare_resume(db: Session, run: AgentRun):
    workspace = workspace_for(db, run.tenant_id, run.workspace_id)
    registry = catalog(workspace)
    receipts = list(
        db.scalars(
            select(ToolReceipt)
            .where(
                ToolReceipt.tenant_id == run.tenant_id,
                ToolReceipt.run_id == run.id,
                ToolReceipt.permission_scope == "file_write",
                ToolReceipt.status.in_(["prepared", "atomic_replaced"]),
            )
            .order_by(ToolReceipt.created_at)
        )
    )
    for receipt in receipts:
        result = reconcile_file(db, run, workspace, receipt)
        if result:
            append(run, "tool.receipt", {"status": "committed", "call_id": receipt.call_id, **result})
            append(run, "evidence.invalidated", {"receipt_id": str(receipt.id)})
    checkpoint = latest(db, run)
    if checkpoint is None:
        raise ToolError("CHECKPOINT_MISSING", "Run has no durable checkpoint")
    provider = signature(cast(Protocol, run.provider_protocol), run.model_name)
    check_resume(checkpoint, current_tree(Path(workspace.repo_root_path)), provider, registry.contract)
    return workspace, registry, checkpoint


def advance(tenant: str, workspace_id: UUID, run_id: UUID, *, recovered: bool = False) -> None:
    with workspace_session(workspace_id) as db:
        run = run_for(db, tenant, run_id)
        if run.task_status == "completed":
            return
        try:
            workspace, registry, checkpoint = prepare_resume(db, run)
            initial = cast(SpecForgeState, dict(checkpoint.graph_state_json))
            initial.pop("degraded_reason", None)
            run.task_status = "running"
            db.commit()
            if recovered:
                append(run, "run.recovered", {"checkpoint_id": str(checkpoint.id)})
            run_graph(db, run, workspace, registry, initial)
        except ToolError as exc:
            db.rollback()
            run.task_status = "degraded"
            db.commit()
            append(run, "run.degraded", {"reason": exc.code, "detail": str(exc)})
        except Exception:
            db.rollback()
            logger.exception("Failed to advance run %s", run_id)
            run.task_status = "failed"
            db.commit()
            append(run, "run.error", {"reason": "INTERNAL_ERROR"})


@router.post("/workspaces/{workspace_id}/runs", status_code=202)
def create_run(workspace_id: UUID, body: RunCreate, identity: Auth, background: BackgroundTasks) -> dict:
    with workspace_session(workspace_id) as db:
        workspace = workspace_for(db, identity.tenant_id, workspace_id)
        tree = current_tree(Path(workspace.repo_root_path))
        if tree != workspace.current_tree_hash:
            out_of_date = select(AgentRun.id).where(
                AgentRun.tenant_id == identity.tenant_id,
                AgentRun.workspace_id == workspace_id,
            )
            db.execute(
                update(VerificationEvidence)
                .where(
                    VerificationEvidence.tenant_id == identity.tenant_id,
                    VerificationEvidence.run_id.in_(out_of_date),
                )
                .values(is_stale=True)
            )
            db.execute(
                update(AgentRun)
                .where(AgentRun.id.in_(out_of_date), AgentRun.verification_status.in_(["passed", "failed"]))
                .values(verification_status="stale")
            )
            workspace.current_tree_hash = tree
        registry = catalog(workspace)
        run_id = uuid4()
        budget = body.model_dump(include={"max_tokens", "max_tool_calls", "max_retries"})
        budget["deadline_ts"] = time.time() + body.timeout_seconds
        trace_path = (
            settings().workspace_dir.resolve().parent / "traces" / identity.tenant_id / f"{run_id}.jsonl"
        )
        run = AgentRun(
            id=run_id,
            tenant_id=identity.tenant_id,
            workspace_id=workspace_id,
            user_query=body.user_query,
            task_status="running",
            budget_config_json=budget,
            provider_protocol=body.provider_protocol,
            model_name=settings().model_name,
            tool_contract_hash=registry.contract,
            trace_file_path=str(trace_path),
        )
        db.add(run)
        db.flush()
        state = {
            "run_id": str(run_id),
            "tenant_id": identity.tenant_id,
            "workspace_id": str(workspace_id),
            "user_query": body.user_query,
            "intent_type": body.intent_type,
            "next_node": "classify_and_plan",
            "required_subjects": body.required_subjects,
            "budget": budget,
        }
        save(
            db,
            run,
            workspace,
            "classify_and_plan",
            signature(body.provider_protocol, run.model_name),
            [],
            state,
            [],
        )
        db.commit()
        append(run, "run.started", {"intent": body.intent_type, "budgets": budget, "model": run.model_name})
        background.add_task(advance, identity.tenant_id, workspace_id, run_id)
        return view(run)


@router.get("/workspaces/{workspace_id}/runs")
def list_runs(workspace_id: UUID, identity: Auth, db: DB) -> list[dict]:
    workspace_for(db, identity.tenant_id, workspace_id)
    rows = db.scalars(
        select(AgentRun)
        .where(
            AgentRun.tenant_id == identity.tenant_id,
            AgentRun.workspace_id == workspace_id,
        )
        .order_by(AgentRun.created_at.desc())
        .limit(100)
    )
    return [view(row) for row in rows]


@router.get("/runs/{run_id}")
def get_run(run_id: UUID, identity: Auth, db: DB) -> dict:
    return view(run_for(db, identity.tenant_id, run_id))


@router.post("/runs/{run_id}/resume", status_code=202)
def resume(run_id: UUID, identity: Auth, db: DB, background: BackgroundTasks) -> dict:
    run = run_for(db, identity.tenant_id, run_id)
    workspace_id = run.workspace_id
    with workspace_session(workspace_id) as locked:
        current = run_for(locked, identity.tenant_id, run_id)
        if current.task_status == "completed":
            return view(current)
        try:
            prepare_resume(locked, current)
        except ToolError as exc:
            raise HTTPException(409, {"code": exc.code, "message": str(exc)}) from exc
        background.add_task(advance, identity.tenant_id, workspace_id, run_id, recovered=True)
        return view(current)


@router.get("/runs/{run_id}/trace")
def trace(run_id: UUID, identity: Auth, db: DB) -> StreamingResponse:
    path = Path(run_for(db, identity.tenant_id, run_id).trace_file_path)

    def records():
        for record in read_events(path):
            yield json.dumps(record, ensure_ascii=False) + "\n"

    return StreamingResponse(records(), media_type="application/x-ndjson")


@router.get("/runs/{run_id}/events")
async def events(
    run_id: UUID,
    identity: Auth,
    db: DB,
    request: Request,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
):
    path = Path(run_for(db, identity.tenant_id, run_id).trace_file_path)
    db.close()
    if last_event_id and not last_event_id.isdecimal():
        raise HTTPException(400, "Last-Event-ID must be a numeric event ID")

    async def stream():
        cursor = int(last_event_id or "0")
        heartbeat = time.monotonic()
        while not await request.is_disconnected():
            records = await asyncio.to_thread(read_events, path, cursor)
            for record in records:
                cursor = record["seq"]
                yield f"id: {cursor}\nevent: {record['type']}\ndata: {json.dumps(record, ensure_ascii=False)}\n\n"
            if time.monotonic() - heartbeat > 12:
                yield ": heartbeat\n\n"
                heartbeat = time.monotonic()
            await asyncio.sleep(0.35)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
