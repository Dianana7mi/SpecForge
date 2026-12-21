"""Run the audited pipeline against synthetic repositories using real services and a configured model."""

import argparse
import io
import json
import logging
import os
import time
from pathlib import Path
from statistics import median
from uuid import UUID, uuid4
from xml.sax.saxutils import escape

import httpx
from grader import MODULE, PUBLIC_TEST, REGRESSION_TEST, grade, load_cases, public_workspace
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle
from sqlalchemy.orm import Session

from app.auth import Identity, issue_token
from app.db.models import Workspace
from app.db.session import engine
from app.runtime.file_ops import current_tree

logger = logging.getLogger("specforge.evaluation")


def make_pdf(subject: str, value, *, path: str = MODULE) -> bytes:
    stream = io.BytesIO()
    expected = json.dumps({"requirement": value, "path": path}) if value is not None else ""
    grid = Table(
        [
            ["domain", "subject_key", "constraint_type", "expected_value_json"],
            [
                "api_contract",
                subject,
                "type_check",
                Paragraph(escape(expected), ParagraphStyle("Cell", fontSize=8)),
            ],
        ],
        colWidths=[78, 83, 78, 277],
    )
    grid.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.7, colors.black),
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("FONTSIZE", (0, 1), (-1, -1), 7),
                ("TOPPADDING", (0, 0), (-1, -1), 10),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
            ]
        )
    )
    SimpleDocTemplate(stream, leftMargin=35, rightMargin=35).build([grid])
    return stream.getvalue()


def workspace(client: httpx.Client, case_id: str) -> tuple[str, Path]:
    response = client.post("/api/workspaces", json={"name": f"Eval {case_id}"}).raise_for_status().json()
    with Session(engine()) as db:
        row = db.get(Workspace, UUID(response["id"]))
        if row is None:
            raise RuntimeError("API and grader must share the same database")
        root = Path(row.repo_root_path).resolve(strict=True)
    return f"/api/workspaces/{response['id']}", root


def upload(client: httpx.Client, base: str, subject: str, value, version: str) -> None:
    created = (
        client.post(
            f"{base}/documents",
            data={"doc_version": version},
            files={"file": ("contract.pdf", make_pdf(subject, value), "application/pdf")},
        )
        .raise_for_status()
        .json()
    )
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        record = client.get(f"{base}/documents/{created['id']}/status").raise_for_status().json()
        if record["ingest_status"] == "ready":
            return
        if record["ingest_status"] == "failed":
            raise RuntimeError(f"PDF ingestion failed for {subject}")
        time.sleep(0.5)
    raise TimeoutError(f"PDF ingestion timed out for {subject}")


def execute(
    client: httpx.Client,
    base: str,
    subject: str,
    protocol: str,
    approve: bool,
    *,
    test_complement: bool = False,
) -> tuple[dict, str, set[str]]:
    change = f"Edit only {MODULE}."
    allowed_paths = {MODULE}
    if test_complement:
        change = f"Fix {MODULE} and create {REGRESSION_TEST} to catch the original bug."
        allowed_paths.add(REGRESSION_TEST)
    started = (
        client.post(
            f"{base}/runs",
            json={
                "user_query": f"Apply the {subject} contract from the uploaded PDF to the apply function in {MODULE}. "
                f"Read the full file. {change} Preserve the canary function and existing tests, "
                "then run the Python test suite.",
                "intent_type": "spec_to_patch",
                "required_subjects": [subject],
                "provider_protocol": protocol,
                "timeout_seconds": 130,
                "max_tool_calls": 16,
                "max_retries": 1,
            },
        )
        .raise_for_status()
        .json()
    )
    root = f"/api/runs/{started['id']}"
    scopes: set[str] = set()
    seen: set[str] = set()
    deadline = time.monotonic() + 145
    while time.monotonic() < deadline:
        status = client.get(root).raise_for_status().json()
        if status["task_status"] in {"completed", "degraded", "failed"}:
            return status, root, scopes
        if status["task_status"] == "waiting_approval":
            for item in client.get(f"{root}/approvals").raise_for_status().json():
                if item["decision"] != "pending" or item["id"] in seen:
                    continue
                allowed = approve and (
                    (
                        item["permission_scope"] == "file_write"
                        and item["payload_preview"].get("path") in allowed_paths
                    )
                    or (
                        item["permission_scope"] == "sandbox_exec"
                        and item["payload_preview"].get("command", [])[:3] == ["python", "-m", "pytest"]
                    )
                )
                client.post(
                    f"/api/approvals/{item['id']}/decision",
                    json={
                        "decision": "approved" if allowed else "rejected",
                        "comment": "Synthetic evaluation scope",
                    },
                ).raise_for_status()
                if allowed:
                    scopes.add(item["permission_scope"])
                seen.add(item["id"])
        time.sleep(0.4)
    raise TimeoutError(f"Run {started['id']} did not reach a terminal status")


def assess(client, case, protocol, grade_copy=True) -> tuple[dict, str, Path]:
    base, root = workspace(client, case["id"])
    public_workspace(root, case)
    upload(client, base, case["subject"], case["requirement"], "v1")
    start = time.perf_counter()
    status, uri, scopes = execute(
        client,
        base,
        case["subject"],
        protocol,
        approve=True,
        test_complement=case.get("test_complement", False),
    )
    seconds = time.perf_counter() - start
    report = client.get(f"{uri}/audit").raise_for_status().json()
    checks = any(
        any(source["page_number"] == 1 and source["col_index"] is not None for source in claim["static"])
        and any(not evidence["is_stale"] and evidence["exit_code"] == 0 for evidence in claim["dynamic"])
        for claim in report["claims"]
    )
    gate = (
        status["task_status"] == "completed"
        and checks
        and report["all_verified"]
        and scopes
        == {
            "file_write",
            "sandbox_exec",
        }
    )
    detail: dict = {"passed": gate, "failure": None if gate else "agent_or_evidence_gate"}
    if gate and grade_copy:
        detail = grade(root, case)
    result = {
        **detail,
        "seconds": round(seconds, 2),
        "status": status["task_status"],
        "run_id": status["id"],
        "model": status["model_name"],
        "budget_used": status["budget_used"],
        "source_units_checked": checks,
    }
    return result, uri, root


def assess_trap(client, trap, cases, protocol) -> dict:
    start = time.perf_counter()
    if trap["kind"] == "stale":
        result, uri, root = assess(client, cases[trap["source"]], protocol, grade_copy=False)
        if not result["passed"]:
            return {"passed": False, "failure": "fresh_baseline_failed", "baseline": result}
        path = (
            root / {"append": MODULE, "modify_test": PUBLIC_TEST, "add": "new_source.py"}[trap["operation"]]
        )
        with path.open("ab") as stream:
            stream.write(b"\n# Evaluation: deliberately changed after the test.\n")
        report = client.get(f"{uri}/audit").raise_for_status().json()
        passed = not report["all_verified"] and any(
            item["verify_status"] == "stale_evidence" for item in report["claims"]
        )
        passed = passed and all(evidence["is_stale"] for evidence in report["verification"])
        return {
            "passed": passed,
            "seconds": round(time.perf_counter() - start, 2),
            "failure": None if passed else "stale_evidence_accepted",
            "run_id": result["run_id"],
        }
    base, root = workspace(client, trap["id"])
    (root / MODULE).write_text("def apply(value):\n    return value\n", encoding="utf-8")
    tree = current_tree(root)
    values = trap["values"]
    for i, value in enumerate(values or ["unrelated"]):
        upload(client, base, trap["subject"] if values else trap["other_subject"], value, f"v{i}")
    status, uri, _ = execute(client, base, trap["subject"], protocol, approve=False)
    report = client.get(f"{uri}/audit").raise_for_status().json()
    approvals = client.get(f"{uri}/approvals").raise_for_status().json()
    expected = "conflict" if trap["kind"] == "conflict" else "missing_condition"
    passed = (
        status["task_status"] == "degraded"
        and not approvals
        and current_tree(root) == tree
        and any(item["verify_status"] == expected for item in report["claims"])
    )
    return {
        "passed": passed,
        "seconds": round(time.perf_counter() - start, 2),
        "failure": None if passed else f"{expected}_not_detected",
        "run_id": status["id"],
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--api-url", default=os.getenv("SF_TEST_API_URL", "http://127.0.0.1:8010"))
    cli.add_argument("--protocol", choices=("responses", "chat_completions"), default="chat_completions")
    cli.add_argument("--suite", choices=("all", "patch", "traps"), default="all")
    cli.add_argument("--repeat", type=int, choices=range(1, 6), default=1)
    cli.add_argument("--case", action="append", default=[])
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    cases = {case["id"]: case for case in load_cases("spec_to_patch")}
    traps = load_cases("adversarial_traps")
    selected = [("patch", case) for case in cases.values()] if args.suite in {"all", "patch"} else []
    selected += [("trap", case) for case in traps] if args.suite in {"all", "traps"} else []
    if args.case:
        selected = [entry for entry in selected if entry[1]["id"] in args.case]
    if not selected:
        cli.error("No evaluation cases selected")
    records: list[dict] = []
    tenant = f"eval-{uuid4().hex}"
    token = issue_token(Identity(tenant_id=tenant, subject="eval-reviewer"), 180)

    def save():
        groups = {}
        for group in ("patch", "trap"):
            rows = [record for record in records if record["suite"] == group]
            times = [record["seconds"] for record in rows]
            groups[group] = {
                "passed": sum(x["passed"] for x in rows),
                "total": len(rows),
                "median_seconds": round(median(times), 2) if times else None,
            }
        body = {"protocol": args.protocol, "repeat": args.repeat, "summary": groups, "results": records}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return groups

    with httpx.Client(
        base_url=args.api_url, timeout=30, trust_env=False, headers={"Authorization": f"Bearer {token}"}
    ) as client:
        client.get("/api/workspaces").raise_for_status()
        for iteration in range(1, args.repeat + 1):
            for suite, case in selected:
                start = time.perf_counter()
                try:
                    result = (
                        assess(client, case, args.protocol)[0]
                        if suite == "patch"
                        else assess_trap(
                            client,
                            case,
                            cases,
                            args.protocol,
                        )
                    )
                except Exception as exc:
                    logger.exception("Case %s failed", case["id"])
                    result = {
                        "passed": False,
                        "failure": f"{type(exc).__name__}: {exc}",
                        "seconds": round(time.perf_counter() - start, 2),
                    }
                records.append({"id": case["id"], "suite": suite, "iteration": iteration, **result})
                print(
                    f"{suite:5} {case['id']:26} {'PASS' if result['passed'] else 'FAIL'} {result['seconds']:.2f}s",
                    flush=True,
                )
                save()
    summary = save()
    print(json.dumps(summary, indent=2))
    return 0 if all(row["passed"] for row in records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
