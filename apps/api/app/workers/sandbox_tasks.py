import json
import os
from collections.abc import Callable
from pathlib import Path
from uuid import UUID

from sqlalchemy import select

from app.config import settings
from app.db.models import AgentRun, ToolReceipt, VerificationEvidence, Workspace
from app.runtime.approval_gate import assert_approved
from app.runtime.file_ops import current_tree
from app.runtime.receipt_store import workspace_session
from app.runtime.schema_validator import ToolError, digest
from app.sandbox.docker_runner import cleanup, docker_test, test_command
from app.workers.celery_app import celery


def execute_sandbox(tenant: str, receipt_id: str, fault: Callable[[str], None] | None = None) -> dict:
    identity = UUID(receipt_id)
    with workspace_session(identity) as db:
        receipt = db.scalar(
            select(ToolReceipt).where(
                ToolReceipt.tenant_id == tenant,
                ToolReceipt.id == identity,
                ToolReceipt.permission_scope == "sandbox_exec",
            )
        )
        if receipt is None:
            raise ToolError("UNKNOWN_SANDBOX_JOB", "No sandbox receipt for this tenant")
        info = receipt.result_summary_json or {}
        if receipt.status == "committed":
            cleanup(identity.hex)
            return info
        run = db.scalar(select(AgentRun).where(AgentRun.tenant_id == tenant, AgentRun.id == receipt.run_id))
        if run is None or receipt.status != "prepared":
            raise ToolError("SANDBOX_JOB_UNAVAILABLE", "Sandbox receipt cannot be started")
        workspace = db.scalar(
            select(Workspace).where(
                Workspace.tenant_id == tenant,
                Workspace.id == run.workspace_id,
            )
        )
        if workspace is None:
            raise ToolError("WORKSPACE_MISSING", "Workspace disappeared")
        root = Path(workspace.repo_root_path)
        args = info["args"]
        if digest(args) != receipt.param_digest:
            raise ToolError("RECEIPT_MISMATCH", "Sandbox arguments differ from the receipt")
        if test_command(args["suite"])[0] != args["image"]:
            raise ToolError("SANDBOX_IMAGE_CHANGED", "Runner image differs from the approved image")
        assert_approved(db, run, receipt.call_id, receipt.tool_name, "sandbox_exec", args)
        db.commit()
        result = docker_test(identity.hex, root, args["suite"], args["workspace_tree_hash"], fault=fault)
        directory = settings().workspace_dir.resolve().parent / "sandbox-logs" / tenant
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = directory / f"{identity.hex}.log"
        temp = path.with_suffix(".pending")
        with temp.open("wb") as stream:
            stream.write(result.pop("log").encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        live_tree = db.scalar(
            select(Workspace.current_tree_hash)
            .where(
                Workspace.tenant_id == tenant,
                Workspace.id == run.workspace_id,
            )
            .with_for_update()
        )
        stale = live_tree != args["workspace_tree_hash"] or current_tree(root) != live_tree
        with path.open("rb") as stream:
            snippet = stream.read(8000).decode("utf-8", "replace")
        evidence = VerificationEvidence(
            tenant_id=tenant,
            run_id=run.id,
            receipt_id=receipt.id,
            workspace_tree_hash=args["workspace_tree_hash"],
            command=json.dumps(result["command"]),
            exit_code=result["exit_code"],
            passed_count=result["passed_count"],
            failed_count=result["failed_count"],
            stdout_snippet=snippet,
            log_artifact_uri=str(path),
            is_stale=stale,
        )
        db.add(evidence)
        db.flush()
        summary = {
            **result,
            "image": args["image"],
            "evidence_id": str(evidence.id),
            "receipt_id": str(receipt.id),
            "is_stale": stale,
            "stdout_snippet": snippet,
        }
        receipt.result_summary_json = summary
        receipt.status = "committed"
        run.verification_status = "stale" if stale else ("passed" if result["exit_code"] == 0 else "failed")
        db.commit()
        cleanup(identity.hex)
        return summary


@celery.task(name="specforge.sandbox", acks_late=True, reject_on_worker_lost=True)
def execute(tenant: str, receipt_id: str) -> dict:
    return execute_sandbox(tenant, receipt_id)
