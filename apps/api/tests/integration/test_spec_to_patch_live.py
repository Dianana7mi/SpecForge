import io
import json
import os
import time
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle
from sqlalchemy.orm import Session

from app.auth import Identity, issue_token
from app.db.models import Workspace
from app.db.session import engine

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("SF_RUN_LIVE"), reason="Requires a configured real Chat Completions provider"
    ),
]


def contract(subject: str, value: str | int, path: str) -> bytes:
    stream = io.BytesIO()
    grid = Table(
        [
            ["domain", "subject_key", "constraint_type", "expected_value_json"],
            ["api_contract", subject, "type_check", json.dumps({"value": value, "path": path})],
        ],
        colWidths=[86, 96, 86, 172],
    )
    grid.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.7, colors.black),
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("TOPPADDING", (0, 0), (-1, -1), 11),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 11),
            ]
        )
    )
    SimpleDocTemplate(stream).build([grid])
    return stream.getvalue()


def wait_document(client: httpx.Client, workspace: str, subject: str, value, version: str) -> None:
    response = client.post(
        f"{workspace}/documents",
        data={"doc_version": version},
        files={"file": (f"{subject}.pdf", contract(subject, value, "contract_app.py"), "application/pdf")},
    )
    assert response.status_code == 202, response.text
    document_id = response.json()["id"]
    deadline = time.monotonic() + 200
    while time.monotonic() < deadline:
        status = client.get(f"{workspace}/documents/{document_id}/status").json()["ingest_status"]
        if status in {"ready", "failed"}:
            assert status == "ready", status
            return
        time.sleep(0.7)
    pytest.fail("Document did not reach ready")


def run_change(client: httpx.Client, workspace: str, subject: str, query: str, previous=None) -> str:
    response = client.post(
        f"{workspace}/runs",
        json={
            "user_query": query,
            "intent_type": "spec_to_patch",
            "provider_protocol": "chat_completions",
            "required_subjects": [subject],
            "max_tool_calls": 16,
            "timeout_seconds": 300,
        },
    )
    assert response.status_code == 202, response.text
    run = f"/api/runs/{response.json()['id']}"
    approved = set()
    stale_seen = previous is None
    for _ in range(310):
        state = client.get(run).json()
        if state["task_status"] in {"completed", "degraded", "failed"}:
            if state["task_status"] != "completed":
                pytest.fail(client.get(f"{run}/trace").text[-6500:])
            break
        if state["task_status"] == "waiting_approval":
            for item in client.get(f"{run}/approvals").json():
                if item["decision"] != "pending" or item["id"] in approved:
                    continue
                if previous and item["permission_scope"] == "sandbox_exec":
                    old = client.get(f"{previous}/audit").json()
                    assert not old["all_verified"]
                    assert any(ev["is_stale"] and ev["invalidated_by_receipt"] for ev in old["verification"])
                    assert any(claim["verify_status"] == "stale_evidence" for claim in old["claims"])
                    stale_seen = True
                result = client.post(f"/api/approvals/{item['id']}/decision", json={"decision": "approved"})
                assert result.status_code == 200, result.text
                approved.add(item["id"])
        time.sleep(0.7)
    else:
        pytest.fail(client.get(f"{run}/trace").text[-6500:])
    assert stale_seen
    tickets = client.get(f"{run}/approvals").json()
    assert {item["permission_scope"] for item in tickets if item["decision"] == "approved"} >= {
        "file_write",
        "sandbox_exec",
    }
    report = client.get(f"{run}/audit").json()
    assert report["all_verified"], report
    assert any(
        item["static"] and item["static"][0]["page_number"] == 1 and item["dynamic"]
        for item in report["claims"]
    )
    assert client.get(report["verification"][0]["log_url"]).status_code == 200
    trace = [json.loads(line) for line in client.get(f"{run}/trace").text.splitlines()]
    assert {"run.started", "approval.required", "sandbox.completed", "audit.completed", "run.completed"} <= {
        record["type"] for record in trace
    }
    assert {"prepared", "atomic_replaced", "committed"} <= {
        record["payload"]["status"] for record in trace if record["type"] == "tool.receipt"
    }
    with client.stream("GET", f"{run}/events", headers={"Last-Event-ID": str(trace[-2]["seq"])}) as stream:
        for line in stream.iter_lines():
            if line.startswith("id: "):
                assert line == f"id: {trace[-1]['seq']}"
                break
    return run


def test_full_real_pdf_edit_approval_sandbox_stale_retest_audit():
    tenant = f"end-to-end-{uuid4().hex}"
    token = issue_token(Identity(tenant_id=tenant, subject="reviewer"), 40)
    with httpx.Client(
        base_url=os.getenv("SF_TEST_API_URL", "http://api:8000"),
        headers={"Authorization": f"Bearer {token}"},
        timeout=20,
        trust_env=False,
    ) as client:
        create = client.post("/api/workspaces", json={"name": "Full contract verification"})
        assert create.status_code == 201, create.text
        workspace_id = create.json()["id"]
        workspace = f"/api/workspaces/{workspace_id}"
        with Session(engine()) as db:
            root = Path(db.get(Workspace, UUID(workspace_id)).repo_root_path)
        (root / "contract_app.py").write_text("currency = 'USD'\nlimit = 10\n", encoding="utf-8")
        (root / "test_contract_app.py").write_text(
            "from contract_app import currency, limit\n"
            "def test_contract():\n"
            "    assert currency == 'CNY'\n"
            "    assert limit in {10, 20}\n",
            encoding="utf-8",
        )
        wait_document(client, workspace, "currency", "CNY", "1")
        first = run_change(
            client,
            workspace,
            "currency",
            "Apply the currency contract to contract_app.py only. Replace 'USD' with 'CNY'. "
            "Read contract_app.py before proposing an exact anchor edit. Leave the tests unchanged, then run Python tests.",
        )
        assert "currency = 'CNY'" in (root / "contract_app.py").read_text(encoding="utf-8")
        wait_document(client, workspace, "limit", 20, "2")
        run_change(
            client,
            workspace,
            "limit",
            "Apply the limit contract to contract_app.py only. Replace limit = 10 with limit = 20. "
            "Leave the currency and tests unchanged, then run Python tests.",
            previous=first,
        )
        assert "limit = 20" in (root / "contract_app.py").read_text(encoding="utf-8")
