import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import docker
import pytest
from sqlalchemy import func, select

from app.config import settings
from app.db.models import AgentRun, ToolReceipt, VerificationEvidence, Workspace
from app.runtime.approval_gate import assert_approved, ticket_for
from app.runtime.checkpoint import check_resume, latest, save
from app.runtime.file_ops import current_tree, read_page
from app.runtime.receipt_store import find_receipt, replace_file, workspace_session
from app.runtime.schema_validator import ToolError, digest
from app.sandbox.docker_runner import cleanup, docker_test
from app.sandbox.docker_runner import test_command as command_for

pytestmark = pytest.mark.integration


class Crash(RuntimeError):
    pass


def approve(db, run, call_id, name, scope, params):
    ticket = ticket_for(db, run, call_id, name, scope, params, {"test": True})
    ticket.decision = "approved"
    ticket.reviewer_id = "reviewer"
    ticket.decided_at = datetime.now(UTC)
    db.commit()


@pytest.fixture
def seeded():
    root = settings().workspace_dir.resolve().parent / "test-workspaces" / uuid4().hex
    root.mkdir(parents=True, exist_ok=False)
    (root / "code.py").write_bytes(b"currency = 'USD'\nother = 42\n")
    ws_id, run_id = uuid4(), uuid4()
    with workspace_session(ws_id) as db:
        owner = f"receipt-{ws_id.hex}"
        workspace = Workspace(
            id=ws_id,
            tenant_id=owner,
            name="Fault probe",
            repo_root_path=str(root),
            current_tree_hash=current_tree(root),
        )
        db.add(workspace)
        db.flush()
        run = AgentRun(
            id=run_id,
            tenant_id=owner,
            workspace_id=ws_id,
            user_query="Apply currency contract",
            task_status="running",
            budget_config_json={},
            provider_protocol="responses",
            model_name="test-model",
            tool_contract_hash="a" * 64,
            trace_file_path=str(root / "trace"),
        )
        db.add(run)
        db.flush()
        save(db, run, workspace, "execute_code_runtime", "b" * 64, [], {}, [])
        db.commit()
    yield root, ws_id, run_id
    with workspace_session(ws_id) as db:
        row = db.get(Workspace, ws_id)
        if row:
            db.delete(row)
            db.commit()


@pytest.mark.parametrize("stage", ["approved", "prepared", "replaced"])
def test_three_file_windows_recover_once(seeded, stage):
    root, ws, rid = seeded
    ledger = {}
    value = read_page(root, "code.py", 0, 200, ledger)
    params = {
        "path": "code.py",
        "expected_file_sha256": value["full_sha256"],
        "old_anchor": "'USD'",
        "new_content": "'CNY'",
    }

    def trip(window):
        if window == stage:
            raise Crash(stage)

    with workspace_session(ws) as db:
        run, workspace = db.get(AgentRun, rid), db.get(Workspace, ws)
        approve(db, run, "write-1", "edit_file", "file_write", params)
        if stage != "approved":
            with pytest.raises(Crash):
                replace_file(db, run, workspace, "write-1", "edit_file", params, ledger, fault=trip)
        assert (root / "code.py").read_bytes() == (
            b"currency = 'CNY'\nother = 42\n" if stage == "replaced" else b"currency = 'USD'\nother = 42\n"
        )
    changed_time = (root / "code.py").stat().st_mtime_ns
    with workspace_session(ws) as db:
        run, workspace = db.get(AgentRun, rid), db.get(Workspace, ws)
        first = replace_file(db, run, workspace, "write-1", "edit_file", params, ledger)
        after = (root / "code.py").stat().st_mtime_ns
        assert first == replace_file(db, run, workspace, "write-1", "edit_file", params, ledger)
        assert after == (root / "code.py").stat().st_mtime_ns
        if stage == "replaced":
            assert changed_time == after
        assert (root / "code.py").read_bytes() == b"currency = 'CNY'\nother = 42\n"
        assert find_receipt(db, run, "write-1").status == "committed"
        assert run.verification_status == "stale"
        checkpoint = latest(db, run)
        check_resume(checkpoint, current_tree(root), "b" * 64, "a" * 64)
        for error, tree, provider, contract in (
            ("WORKSPACE_DIVERGED", "x" * 64, "b" * 64, "a" * 64),
            ("PROVIDER_CHANGED", current_tree(root), "x" * 64, "a" * 64),
            ("TOOL_CONTRACT_CHANGED", current_tree(root), "b" * 64, "x" * 64),
        ):
            with pytest.raises(ToolError) as exc:
                check_resume(checkpoint, tree, provider, contract)
            assert exc.value.code == error


def test_approval_does_not_transfer_to_different_parameters_or_scope(seeded):
    _, ws, rid = seeded
    with workspace_session(ws) as db:
        run = db.get(AgentRun, rid)
        approve(db, run, "w1", "edit_file", "file_write", {"path": "code.py"})
        for name, scope, params in (
            ("edit_file", "file_write", {"path": "other.py"}),
            ("run_tests", "sandbox_exec", {"path": "code.py"}),
            ("edit_file", "file_write", {"path": "code.py", "contents": "new"}),
        ):
            with pytest.raises(ToolError) as error:
                assert_approved(db, run, "w1", name, scope, params)
            assert error.value.code == "APPROVAL_REQUIRED"


def test_sandbox_recovery_reuses_container_and_checks_isolation(seeded):
    from app.workers.sandbox_tasks import execute, execute_sandbox

    root, ws, rid = seeded
    (root / "test_boundaries.py").write_text(
        "import os\n"
        "from pathlib import Path\n"
        "def test_sandbox():\n"
        "    assert os.getuid() == 1000\n"
        "    assert set(os.listdir('/sys/class/net')) == {'lo'}\n"
        "    assert os.statvfs('/').f_flag & os.ST_RDONLY\n"
        "    assert os.statvfs('/workspace').f_flag & os.ST_RDONLY\n"
        "    Path('/tmp/allowed').write_text('ok')\n",
        encoding="utf-8",
    )
    receipt_id = uuid4()
    with workspace_session(ws) as db:
        run, workspace = db.get(AgentRun, rid), db.get(Workspace, ws)
        workspace.current_tree_hash = current_tree(root)
        args = {
            "suite": "python",
            "workspace_tree_hash": workspace.current_tree_hash,
            "image": command_for("python")[0],
        }
        approve(db, run, "sandbox-1", "run_tests", "sandbox_exec", args)
        db.add(
            ToolReceipt(
                id=receipt_id,
                tenant_id=run.tenant_id,
                run_id=rid,
                call_id="sandbox-1",
                tool_name="run_tests",
                permission_scope="sandbox_exec",
                param_digest=digest(args),
                status="prepared",
                result_summary_json={"args": args},
            )
        )
        db.commit()
        tenant = run.tenant_id

    def fault(stage):
        assert stage == "sandbox_started"
        raise Crash(stage)

    try:
        with pytest.raises(Crash):
            execute_sandbox(tenant, str(receipt_id), fault)
        container = docker.from_env().containers.get(f"specforge-test-{receipt_id.hex}")
        assert container.attrs["HostConfig"]["NetworkMode"] == "none"
        assert container.attrs["HostConfig"]["CapDrop"] == ["ALL"]
        result = execute.apply_async(args=(tenant, str(receipt_id)), queue="sandbox_exec").get(timeout=35)
        assert result["exit_code"] == 0 and result["passed_count"] == 1, result
        assert result == execute_sandbox(tenant, str(receipt_id))
        with workspace_session(ws) as db:
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(VerificationEvidence)
                    .where(VerificationEvidence.receipt_id == receipt_id)
                )
                == 1
            )
            evidence = db.scalar(
                select(VerificationEvidence).where(VerificationEvidence.receipt_id == receipt_id)
            )
            assert Path(evidence.log_artifact_uri).is_file()
    finally:
        cleanup(receipt_id.hex)


@pytest.mark.skipif(os.getenv("SF_RUN_NODE") != "1", reason="requires the optional Node sandbox image")
@pytest.mark.parametrize("suite", ["vitest", "jest"])
def test_node_runner_executes_a_real_repository_suite(tmp_path, suite):
    if suite == "vitest":
        (tmp_path / "contract.test.mjs").write_text(
            'import { expect, test } from "vitest";\n'
            'test("rounds cents", () => expect(Math.round(12.34 * 100)).toBe(1234));\n'
        )
    else:
        (tmp_path / "jest.config.cjs").write_text('module.exports = { testEnvironment: "node" };\n')
        (tmp_path / "contract.test.js").write_text(
            'test("rounds cents", () => expect(Math.round(12.34 * 100)).toBe(1234));\n'
        )
    receipt_id = uuid4().hex
    try:
        result = docker_test(receipt_id, tmp_path, suite, current_tree(tmp_path))
        assert result["exit_code"] == 0 and result["passed_count"] == 1, result["log"]
    finally:
        cleanup(receipt_id)
