from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import AgentCheckpoint, AgentRun, Workspace
from app.runtime.schema_validator import ToolError


def latest(db: Session, run: AgentRun) -> AgentCheckpoint | None:
    return db.scalar(
        select(AgentCheckpoint)
        .where(
            AgentCheckpoint.tenant_id == run.tenant_id,
            AgentCheckpoint.run_id == run.id,
        )
        .order_by(AgentCheckpoint.step_seq.desc())
        .limit(1)
    )


def save(
    db: Session,
    run: AgentRun,
    workspace: Workspace,
    node: str,
    signature: str,
    messages: list[dict],
    state: dict,
    pending: list[dict],
) -> AgentCheckpoint:
    step = (
        db.scalar(
            select(func.max(AgentCheckpoint.step_seq)).where(
                AgentCheckpoint.tenant_id == run.tenant_id,
                AgentCheckpoint.run_id == run.id,
            )
        )
        or 0
    )
    checkpoint = AgentCheckpoint(
        tenant_id=run.tenant_id,
        run_id=run.id,
        step_seq=step + 1,
        node_name=node,
        workspace_tree_hash=workspace.current_tree_hash,
        provider_signature=signature,
        tool_contract_hash=run.tool_contract_hash,
        messages_json=messages,
        graph_state_json=state,
        pending_calls_json=pending,
    )
    db.add(checkpoint)
    return checkpoint


def check_resume(checkpoint: AgentCheckpoint, tree: str, signature: str, contract: str) -> None:
    for what, expected, actual in (
        ("WORKSPACE_DIVERGED", checkpoint.workspace_tree_hash, tree),
        ("PROVIDER_CHANGED", checkpoint.provider_signature, signature),
        ("TOOL_CONTRACT_CHANGED", checkpoint.tool_contract_hash, contract),
    ):
        if actual != expected:
            raise ToolError(what, f"Expected {expected}, found {actual}")
