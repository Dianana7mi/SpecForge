from pathlib import Path
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import AgentRun, AuditClaim, SpecConstraint, SpecEvidence, VerificationEvidence, Workspace
from app.orchestrator.state import SpecForgeState
from app.runtime.file_ops import current_tree


def verify_claims(
    db: Session, run: AgentRun, workspace: Workspace, state: SpecForgeState
) -> list[AuditClaim]:
    tree = current_tree(Path(workspace.repo_root_path))
    dynamic = list(
        db.scalars(
            select(VerificationEvidence)
            .where(
                VerificationEvidence.run_id == run.id,
                VerificationEvidence.tenant_id == run.tenant_id,
            )
            .order_by(VerificationEvidence.created_at.desc())
        )
    )
    latest = dynamic[0] if dynamic else None
    fresh = bool(
        latest
        and not latest.is_stale
        and latest.exit_code == 0
        and latest.passed_count > 0
        and latest.workspace_tree_hash == tree == workspace.current_tree_hash
    )
    issues = {item["subject_key"]: item["status"] for item in state.get("precheck_issues", [])}
    constraints = {
        str(item.id): item
        for item in db.scalars(
            select(SpecConstraint).where(
                SpecConstraint.tenant_id == run.tenant_id,
                SpecConstraint.workspace_id == workspace.id,
                SpecConstraint.id.in_([UUID(item["id"]) for item in state.get("extracted_constraints", [])]),
            )
        )
    }
    db.execute(
        delete(AuditClaim).where(
            AuditClaim.tenant_id == run.tenant_id,
            AuditClaim.run_id == run.id,
            AuditClaim.human_revision_history == [],
        )
    )
    code = state.get("intent_type") != "spec_qa"
    result = []
    for proposed in state.get("extracted_constraints", []):
        expected = constraints.get(proposed["id"])
        if expected is None or not expected.expected_value_json:
            status = "missing_condition"
        elif proposed["expected_value"] != expected.expected_value_json:
            status = "conflict"
        elif proposed["subject_key"] in issues:
            status = issues[proposed["subject_key"]]
        elif code and not fresh:
            status = (
                "stale_evidence"
                if latest and (latest.is_stale or latest.workspace_tree_hash != tree)
                else "ungrounded"
            )
        else:
            status = "verified"
        evidence_ids = [expected.evidence_id] if expected is not None else []
        if expected is not None:
            source = db.scalar(
                select(SpecEvidence).where(
                    SpecEvidence.id == expected.evidence_id,
                    SpecEvidence.tenant_id == run.tenant_id,
                    SpecEvidence.workspace_id == workspace.id,
                )
            )
            if source is not None and source.table_id is not None:
                cells = list(
                    db.scalars(
                        select(SpecEvidence)
                        .where(
                            SpecEvidence.tenant_id == run.tenant_id,
                            SpecEvidence.workspace_id == workspace.id,
                            SpecEvidence.doc_id == source.doc_id,
                            SpecEvidence.table_id == source.table_id,
                            SpecEvidence.row_index == source.row_index,
                            SpecEvidence.evidence_type == "table_cell",
                        )
                        .order_by(SpecEvidence.col_index)
                    )
                )
                evidence_ids.extend(cell.id for cell in cells)
        result.append(
            AuditClaim(
                tenant_id=run.tenant_id,
                run_id=run.id,
                static_evidence_ids=evidence_ids,
                dynamic_evidence_ids=[latest.id] if code and latest else [],
                verify_status=status,
                claim_text=f"{proposed['subject_key']}: {proposed['expected_value']}",
                mismatch_detail_json={
                    "subject_key": proposed["subject_key"],
                    "expected": proposed["expected_value"],
                },
            )
        )
    for subject, status in issues.items():
        if not any(item["subject_key"] == subject for item in state.get("extracted_constraints", [])):
            result.append(
                AuditClaim(
                    tenant_id=run.tenant_id,
                    run_id=run.id,
                    verify_status=status,
                    claim_text=f"无法验证规范条件 {subject}",
                    mismatch_detail_json={"subject_key": subject},
                )
            )
    if not result:
        result.append(
            AuditClaim(
                tenant_id=run.tenant_id,
                run_id=run.id,
                verify_status="missing_condition",
                claim_text="未找到可进行结构化验证的规范条件。",
            )
        )
    db.add_all(result)
    db.flush()
    return result
