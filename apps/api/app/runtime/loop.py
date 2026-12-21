import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from app.db.models import AgentRun, ToolReceipt, Workspace
from app.runtime.approval_gate import assert_approved, preview_diff, ticket_for
from app.runtime.file_ops import proposed_content, read_page, search_text
from app.runtime.llm_adapter import Call
from app.runtime.mcp_client import RemoteTool, discover, invoke
from app.runtime.receipt_store import find_receipt, reconcile_file, replace_file
from app.runtime.schema_validator import ToolError, digest, validate
from app.runtime.skills_loader import load_skill
from app.sandbox.docker_runner import test_command

PATH = {"type": "string", "minLength": 1, "maxLength": 512}
TEXT = {"type": "string", "maxLength": 250000}
HASH = {"type": "string", "pattern": "^[a-f0-9]{64}$"}


def make_tool(name: str, description: str, properties: dict) -> dict:
    return {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


BUILTINS = [
    make_tool(
        "read_file",
        "Read text at character offset. Continue from end until complete before edits.",
        {
            "path": PATH,
            "offset": {"type": "integer", "minimum": 0},
            "length": {"type": "integer", "minimum": 1, "maximum": 12000},
        },
    ),
    make_tool(
        "search_text",
        "Search the managed repository for literal text.",
        {
            "query": {"type": "string", "minLength": 1, "maxLength": 200},
            "limit": {"type": "integer", "minimum": 1, "maximum": 25},
        },
    ),
    make_tool(
        "edit_file",
        "Propose replacing one unique exact anchor. Requires a complete-read SHA and separate approval.",
        {
            "path": PATH,
            "expected_file_sha256": HASH,
            "old_anchor": {**TEXT, "minLength": 1},
            "new_content": TEXT,
        },
    ),
    make_tool(
        "write_file",
        "Propose replacing a fully read file or creating a new file with an empty expected SHA.",
        {
            "path": PATH,
            "expected_file_sha256": {**HASH, "pattern": "^([a-f0-9]{64})?$"},
            "content": TEXT,
        },
    ),
    make_tool(
        "run_tests",
        "Propose a separately approved sandbox test suite for this workspace.",
        {
            "suite": {"type": "string", "enum": ["python", "vitest", "jest"]},
        },
    ),
    make_tool("load_skill", "Load one skill by its catalog name.", {"name": PATH}),
]


@dataclass
class Catalog:
    tools: list[dict]
    mcp: dict[str, RemoteTool]

    @property
    def contract(self) -> str:
        return digest(
            {
                "schemas": sorted(self.tools, key=lambda item: item["name"]),
                "mcp_scope": {key: item.scope for key, item in self.mcp.items()},
            }
        )


def catalog(workspace: Workspace) -> Catalog:
    remote = asyncio.run(discover(workspace.allowed_mcp_tools)) if workspace.allowed_mcp_tools else {}
    tools = BUILTINS + [
        {"name": item.exposed_name, "description": item.description, "parameters": item.schema}
        for item in sorted(remote.values(), key=lambda item: item.exposed_name)
    ]
    return Catalog(tools, remote)


def dispatch(
    db: Session,
    run: AgentRun,
    workspace: Workspace,
    registry: Catalog,
    call: Call,
    ledger: dict,
    on_phase: Callable[[ToolReceipt], None] | None = None,
) -> dict:
    entry = next((item for item in registry.tools if item["name"] == call.name), None)
    if entry is None:
        raise ToolError("TOOL_NOT_ALLOWED", f"Tool is outside the current catalog: {call.name}")
    name = call.name
    params = validate(entry["parameters"], call.arguments)
    root = Path(workspace.repo_root_path)
    if name == "search_text":
        return {"matches": search_text(root, params["query"], params["limit"])}
    if name == "read_file":
        return read_page(root, params["path"], params["offset"], params["length"], ledger)
    if name == "load_skill":
        return {"skill": params["name"], "content": load_skill(params["name"])}
    remote = registry.mcp.get(name)
    if remote and remote.scope == "read_only":
        return asyncio.run(invoke(remote, params))
    existing = find_receipt(db, run, call.call_id)
    if existing and existing.permission_scope == "file_write" and existing.status != "committed":
        return replace_file(db, run, workspace, call.call_id, name, params, ledger, on_phase=on_phase)
    if existing and existing.status == "committed":
        if existing.tool_name != name:
            raise ToolError("RECEIPT_MISMATCH", "Call ID already belongs to another tool")
        if name == "run_tests":
            params = {
                **params,
                "workspace_tree_hash": (existing.result_summary_json or {})["workspace_tree_hash"],
                "image": (existing.result_summary_json or {})["image"],
            }
        if existing.param_digest != digest(params):
            raise ToolError("RECEIPT_MISMATCH", "Stored receipt does not match these arguments")
        if existing.permission_scope == "file_write":
            return reconcile_file(db, run, workspace, existing) or {}
        return existing.result_summary_json or {}
    if name in {"edit_file", "write_file"}:
        _, new, old = proposed_content(root, name, params, ledger)
        scope = "file_write"
        preview = preview_diff(params["path"], old, new)
    elif name == "run_tests":
        params = {**params, "workspace_tree_hash": workspace.current_tree_hash}
        scope = "sandbox_exec"
        image, command = test_command(params["suite"])
        params = {**params, "image": image}
        preview = {"command": command, "image": image, "workspace_tree_hash": params["workspace_tree_hash"]}
    elif remote:
        scope = "mcp_mutate"
        preview = {"server": remote.server, "tool": remote.name, "arguments": params}
    else:
        raise ToolError("TOOL_NOT_ALLOWED", "Tool has no registered handler")
    ticket = ticket_for(db, run, call.call_id, name, scope, params, preview)
    if ticket.decision == "pending":
        return {
            "waiting_approval": str(ticket.id),
            "call_id": call.call_id,
            "param_digest": ticket.param_digest,
            "permission_scope": scope,
        }
    if ticket.decision != "approved":
        return {"error": "APPROVAL_REJECTED", "message": f"Decision: {ticket.decision}"}
    assert_approved(db, run, call.call_id, name, scope, params)
    if scope == "file_write":
        return replace_file(db, run, workspace, call.call_id, name, params, ledger, on_phase=on_phase)
    if existing and (existing.tool_name != name or existing.param_digest != digest(params)):
        raise ToolError("RECEIPT_MISMATCH", "Existing receipt binds a different call")
    if scope == "sandbox_exec":
        from app.workers.sandbox_tasks import execute

        receipt = existing or ToolReceipt(
            tenant_id=run.tenant_id,
            run_id=run.id,
            call_id=call.call_id,
            tool_name=name,
            permission_scope=scope,
            param_digest=digest(params),
            status="prepared",
            result_summary_json={"args": params},
        )
        db.add(receipt)
        db.commit()
        if receipt.status != "prepared":
            raise ToolError("SANDBOX_JOB_UNAVAILABLE", receipt.status)
        execute.apply_async(args=(run.tenant_id, str(receipt.id)), queue="sandbox_exec")
        return {"waiting_sandbox": str(receipt.id)}
    if existing:
        raise ToolError(
            "MCP_OUTCOME_UNKNOWN", "External write may have executed; verify outside before retry"
        )
    receipt = ToolReceipt(
        tenant_id=run.tenant_id,
        run_id=run.id,
        call_id=call.call_id,
        tool_name=name,
        permission_scope=scope,
        param_digest=digest(params),
        status="prepared",
    )
    db.add(receipt)
    db.commit()
    assert remote is not None
    outcome = asyncio.run(invoke(remote, params))
    receipt.result_summary_json = outcome
    receipt.status = "committed"
    db.commit()
    return outcome
