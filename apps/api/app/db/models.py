from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    ARRAY,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import BigInteger


class Base(DeclarativeBase):
    pass


class TenantRow:
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    tenant_id: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UpdatedRow:
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


def workspace_fk() -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["tenant_id", "workspace_id"], ["workspaces.tenant_id", "workspaces.id"], ondelete="CASCADE"
    )


def run_fk() -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["tenant_id", "run_id"], ["agent_runs.tenant_id", "agent_runs.id"], ondelete="CASCADE"
    )


class Workspace(TenantRow, UpdatedRow, Base):
    __tablename__ = "workspaces"
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)

    name: Mapped[str] = mapped_column(String(128))
    repo_root_path: Mapped[str] = mapped_column(Text)
    current_tree_hash: Mapped[str] = mapped_column(String(64))
    allowed_mcp_tools: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    bm25_index_version: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))


class SpecDocument(TenantRow, Base):
    __tablename__ = "spec_documents"
    __table_args__ = (
        workspace_fk(),
        UniqueConstraint("tenant_id", "workspace_id", "id"),
        UniqueConstraint("workspace_id", "idempotency_key"),
        CheckConstraint("ingest_status IN ('pending','processing','ready','failed')", name="ingest_status"),
    )

    workspace_id: Mapped[UUID]
    title: Mapped[str] = mapped_column(String(255))
    doc_version: Mapped[str] = mapped_column(String(64))
    file_sha256: Mapped[str] = mapped_column(String(64))
    storage_uri: Mapped[str] = mapped_column(Text)
    ingest_status: Mapped[str] = mapped_column(String(32))
    idempotency_key: Mapped[str] = mapped_column(String(128))


class SpecEvidence(TenantRow, Base):
    __tablename__ = "spec_evidences"
    __table_args__ = (
        workspace_fk(),
        ForeignKeyConstraint(
            ["tenant_id", "workspace_id", "doc_id"],
            ["spec_documents.tenant_id", "spec_documents.workspace_id", "spec_documents.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("tenant_id", "workspace_id", "id"),
        Index("idx_spec_evidences_ws_meta", "tenant_id", "workspace_id", "doc_id", "evidence_type"),
        Index("idx_spec_evidences_meta_gin", "metadata_json", postgresql_using="gin"),
        CheckConstraint("evidence_type IN ('text_chunk','table_cell','table_row')", name="evidence_type"),
    )

    workspace_id: Mapped[UUID]
    doc_id: Mapped[UUID]
    evidence_type: Mapped[str] = mapped_column(String(32))
    page_number: Mapped[int]
    section_path: Mapped[str | None] = mapped_column(Text)
    table_id: Mapped[str | None] = mapped_column(String(64))
    row_index: Mapped[int | None]
    col_index: Mapped[int | None]
    raw_content: Mapped[str] = mapped_column(Text)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))


class SpecConstraint(TenantRow, Base):
    __tablename__ = "spec_constraints"
    __table_args__ = (
        workspace_fk(),
        ForeignKeyConstraint(
            ["tenant_id", "workspace_id", "evidence_id"],
            ["spec_evidences.tenant_id", "spec_evidences.workspace_id", "spec_evidences.id"],
            ondelete="CASCADE",
        ),
        Index("idx_spec_constraints_lookup", "tenant_id", "workspace_id", "domain", "subject_key"),
        CheckConstraint("severity IN ('must','should')", name="constraint_severity"),
    )

    workspace_id: Mapped[UUID]
    evidence_id: Mapped[UUID]
    domain: Mapped[str] = mapped_column(String(64))
    subject_key: Mapped[str] = mapped_column(String(128))
    constraint_type: Mapped[str] = mapped_column(String(64))
    expected_value_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
    severity: Mapped[str] = mapped_column(String(16), server_default=text("'must'"))


class AgentRun(TenantRow, UpdatedRow, Base):
    __tablename__ = "agent_runs"
    __table_args__ = (
        workspace_fk(),
        UniqueConstraint("tenant_id", "id"),
        Index("idx_agent_runs_ws", "tenant_id", "workspace_id", text("created_at DESC")),
        CheckConstraint(
            "task_status IN ('running','waiting_approval','degraded','completed','failed')",
            name="run_task_status",
        ),
        CheckConstraint(
            "verification_status IN ('unverified','passed','failed','stale')", name="run_verification_status"
        ),
        CheckConstraint(
            "provider_protocol IN ('responses','chat_completions')", name="run_provider_protocol"
        ),
    )

    workspace_id: Mapped[UUID]
    user_query: Mapped[str] = mapped_column(Text)
    task_status: Mapped[str] = mapped_column(String(32))
    verification_status: Mapped[str] = mapped_column(String(32), server_default=text("'unverified'"))
    budget_config_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
    budget_used_json: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    provider_protocol: Mapped[str] = mapped_column(String(32))
    model_name: Mapped[str] = mapped_column(String(128))
    tool_contract_hash: Mapped[str] = mapped_column(String(64))
    trace_file_path: Mapped[str] = mapped_column(Text)


class AgentCheckpoint(TenantRow, Base):
    __tablename__ = "agent_checkpoints"
    __table_args__ = (run_fk(), UniqueConstraint("run_id", "step_seq"))

    run_id: Mapped[UUID]
    step_seq: Mapped[int]
    node_name: Mapped[str] = mapped_column(String(64))
    workspace_tree_hash: Mapped[str] = mapped_column(String(64))
    provider_signature: Mapped[str] = mapped_column(String(128))
    tool_contract_hash: Mapped[str] = mapped_column(String(64))
    messages_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    graph_state_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
    pending_calls_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)


class ToolReceipt(TenantRow, UpdatedRow, Base):
    __tablename__ = "tool_receipts"
    __table_args__ = (
        run_fk(),
        UniqueConstraint("run_id", "call_id"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "run_id", "id"),
        CheckConstraint(
            "status IN ('prepared','atomic_replaced','committed','rolled_back','failed')",
            name="receipt_status",
        ),
        CheckConstraint(
            "permission_scope IN ('read_only','file_write','sandbox_exec','mcp_mutate')",
            name="receipt_scope",
        ),
    )

    run_id: Mapped[UUID]
    call_id: Mapped[str] = mapped_column(String(128))
    tool_name: Mapped[str] = mapped_column(String(128))
    permission_scope: Mapped[str] = mapped_column(String(32))
    param_digest: Mapped[str] = mapped_column(String(64))
    target_path: Mapped[str | None] = mapped_column(Text)
    pre_content_hash: Mapped[str | None] = mapped_column(String(64))
    post_content_hash: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32))
    result_summary_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class ApprovalTicket(TenantRow, Base):
    __tablename__ = "approval_tickets"
    __table_args__ = (
        run_fk(),
        UniqueConstraint("run_id", "call_id", "param_digest"),
        CheckConstraint("decision IN ('pending','approved','rejected','expired')", name="approval_decision"),
        CheckConstraint(
            "permission_scope IN ('file_write','sandbox_exec','mcp_mutate')", name="approval_scope"
        ),
    )

    run_id: Mapped[UUID]
    call_id: Mapped[str] = mapped_column(String(128))
    tool_name: Mapped[str] = mapped_column(String(128))
    permission_scope: Mapped[str] = mapped_column(String(32))
    param_digest: Mapped[str] = mapped_column(String(64))
    payload_preview: Mapped[dict[str, Any]] = mapped_column(JSONB)
    decision: Mapped[str] = mapped_column(String(32), server_default=text("'pending'"))
    reviewer_id: Mapped[str | None] = mapped_column(String(64))
    comment: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class VerificationEvidence(TenantRow, Base):
    __tablename__ = "verification_evidences"
    __table_args__ = (
        run_fk(),
        ForeignKeyConstraint(
            ["tenant_id", "run_id", "receipt_id"],
            ["tool_receipts.tenant_id", "tool_receipts.run_id", "tool_receipts.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "invalidated_by_receipt"],
            ["tool_receipts.tenant_id", "tool_receipts.id"],
        ),
        UniqueConstraint("receipt_id"),
        Index("idx_verify_evidences_run_fresh", "tenant_id", "run_id", "is_stale"),
    )

    run_id: Mapped[UUID]
    receipt_id: Mapped[UUID]
    workspace_tree_hash: Mapped[str] = mapped_column(String(64))
    command: Mapped[str] = mapped_column(Text)
    exit_code: Mapped[int]
    passed_count: Mapped[int] = mapped_column(server_default=text("0"))
    failed_count: Mapped[int] = mapped_column(server_default=text("0"))
    stdout_snippet: Mapped[str | None] = mapped_column(Text)
    log_artifact_uri: Mapped[str] = mapped_column(Text)
    is_stale: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    invalidated_by_receipt: Mapped[UUID | None]


class AuditClaim(TenantRow, UpdatedRow, Base):
    __tablename__ = "audit_claims"
    __table_args__ = (
        run_fk(),
        Index("idx_audit_claims_run", "tenant_id", "run_id"),
        CheckConstraint(
            "verify_status IN ('verified','missing_condition','conflict','stale_evidence','ungrounded')",
            name="claim_status",
        ),
    )

    run_id: Mapped[UUID]
    claim_text: Mapped[str] = mapped_column(Text)
    static_evidence_ids: Mapped[list[UUID]] = mapped_column(ARRAY(Uuid), server_default=text("'{}'"))
    dynamic_evidence_ids: Mapped[list[UUID]] = mapped_column(ARRAY(Uuid), server_default=text("'{}'"))
    verify_status: Mapped[str] = mapped_column(String(32))
    mismatch_detail_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    human_revision_history: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
