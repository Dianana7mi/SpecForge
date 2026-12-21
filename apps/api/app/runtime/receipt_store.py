import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from app.db.models import AgentRun, ToolReceipt, VerificationEvidence, Workspace
from app.db.session import engine
from app.runtime.approval_gate import assert_approved
from app.runtime.checkpoint import latest, save
from app.runtime.file_ops import (
    MAX_FILE,
    current_tree,
    file_hashes,
    hash_bytes,
    proposed_content,
    sync_directory,
    target,
    tree_digest,
)
from app.runtime.schema_validator import ToolError, digest


@contextmanager
def workspace_session(workspace_id: UUID) -> Iterator[Session]:
    key = int.from_bytes(workspace_id.bytes[:8], "big", signed=True)
    with engine().connect() as connection:
        connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": key})
        connection.commit()
        try:
            with Session(connection, expire_on_commit=False) as db:
                yield db
        finally:
            if connection.in_transaction():
                connection.rollback()
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
            connection.commit()


def find_receipt(db: Session, run: AgentRun, call_id: str) -> ToolReceipt | None:
    return db.scalar(
        select(ToolReceipt).where(
            ToolReceipt.tenant_id == run.tenant_id,
            ToolReceipt.run_id == run.id,
            ToolReceipt.call_id == call_id,
        )
    )


def commit_write(db: Session, run: AgentRun, workspace: Workspace, receipt: ToolReceipt) -> dict:
    summary = receipt.result_summary_json or {}
    post_tree = summary["post_tree"]
    workspace.current_tree_hash = post_tree
    receipt.status = "committed"
    affected = select(AgentRun.id).where(
        AgentRun.tenant_id == run.tenant_id, AgentRun.workspace_id == workspace.id
    )
    db.execute(
        update(VerificationEvidence)
        .where(
            VerificationEvidence.tenant_id == run.tenant_id,
            VerificationEvidence.run_id.in_(affected),
            VerificationEvidence.is_stale.is_(False),
        )
        .values(is_stale=True, invalidated_by_receipt=receipt.id)
    )
    db.execute(
        update(AgentRun)
        .where(
            AgentRun.id.in_(affected),
            (AgentRun.verification_status != "unverified") | (AgentRun.id == run.id),
        )
        .values(verification_status="stale")
    )
    checkpoint = latest(db, run)
    if checkpoint:
        save(
            db,
            run,
            workspace,
            checkpoint.node_name,
            checkpoint.provider_signature,
            checkpoint.messages_json,
            checkpoint.graph_state_json,
            checkpoint.pending_calls_json,
        )
    db.commit()
    return {"path": receipt.target_path, "sha256": receipt.post_content_hash, "receipt_id": str(receipt.id)}


def reconcile_file(db: Session, run: AgentRun, workspace: Workspace, receipt: ToolReceipt) -> dict | None:
    if receipt.status == "committed":
        return {
            "path": receipt.target_path,
            "sha256": receipt.post_content_hash,
            "receipt_id": str(receipt.id),
        }
    if receipt.status not in {"prepared", "atomic_replaced"} or not receipt.target_path:
        raise ToolError("RECEIPT_UNCERTAIN", "File receipt cannot be safely resumed")
    root = Path(workspace.repo_root_path)
    path = target(root, receipt.target_path)
    temporary = path.with_name(f".specforge.tmp.{receipt.id.hex}")
    actual = current_tree(root)
    info = receipt.result_summary_json or {}
    if (
        actual == info.get("post_tree")
        and path.is_file()
        and hash_bytes(path.read_bytes()) == receipt.post_content_hash
    ):
        sync_directory(path.parent)
        receipt.status = "atomic_replaced"
        db.commit()
        return commit_write(db, run, workspace, receipt)
    if receipt.status == "prepared" and actual == info.get("pre_tree"):
        temporary.unlink(missing_ok=True)
        return None
    raise ToolError("WORKSPACE_DIVERGED", "Workspace differs from both prepared and replaced receipts")


def replace_file(
    db: Session,
    run: AgentRun,
    workspace: Workspace,
    call_id: str,
    name: str,
    params: dict,
    ledger: dict,
    *,
    fault: Callable[[str], None] | None = None,
    on_phase: Callable[[ToolReceipt], None] | None = None,
) -> dict:
    existing = find_receipt(db, run, call_id)
    if existing:
        if (
            existing.param_digest != digest(params)
            or existing.tool_name != name
            or existing.permission_scope != "file_write"
        ):
            raise ToolError("RECEIPT_MISMATCH", "Call ID already belongs to different arguments")
        result = reconcile_file(db, run, workspace, existing)
        if result is not None:
            return result
    assert_approved(db, run, call_id, name, "file_write", params)
    root = Path(workspace.repo_root_path)
    path, new, original = proposed_content(root, name, params, ledger)
    if original == new:
        raise ToolError("NO_CHANGE", "Proposed edit leaves the file unchanged")
    if len(new) > MAX_FILE:
        raise ToolError("FILE_TOO_LARGE", "Write would exceed the managed file size limit")
    entries = file_hashes(root)
    pre_tree = tree_digest(entries)
    if pre_tree != workspace.current_tree_hash:
        raise ToolError("WORKSPACE_DIVERGED", "Workspace changed since the current checkpoint")
    post_hash = hash_bytes(new)
    entries[params["path"]] = post_hash
    post_tree = tree_digest(entries)
    receipt = existing or ToolReceipt(
        tenant_id=run.tenant_id,
        run_id=run.id,
        call_id=call_id,
        tool_name=name,
        permission_scope="file_write",
        param_digest=digest(params),
        target_path=params["path"],
        status="prepared",
        pre_content_hash=hash_bytes(original) if original is not None else None,
        post_content_hash=post_hash,
        result_summary_json={"pre_tree": pre_tree, "post_tree": post_tree},
    )
    if existing and (existing.result_summary_json or {}).get("post_tree") != post_tree:
        raise ToolError("RECEIPT_MISMATCH", "Prepared write no longer has the same result")
    db.add(receipt)
    db.commit()
    temporary = path.with_name(f".specforge.tmp.{receipt.id.hex}")
    with temporary.open("xb") as stream:
        stream.write(new)
        stream.flush()
        os.fsync(stream.fileno())
    if original is not None:
        os.chmod(temporary, path.stat().st_mode & 0o777)
    if on_phase:
        on_phase(receipt)
    if fault:
        fault("prepared")
    if current_tree(root) != pre_tree or target(root, params["path"]) != path:
        raise ToolError("WORKSPACE_DIVERGED", "Workspace changed while the write was prepared")
    os.replace(temporary, path)
    sync_directory(path.parent)
    if fault:
        fault("replaced")
    receipt.status = "atomic_replaced"
    db.commit()
    if on_phase:
        on_phase(receipt)
    if current_tree(root) != post_tree:
        raise ToolError("WORKSPACE_DIVERGED", "Workspace changed after file replacement")
    return commit_write(db, run, workspace, receipt)
