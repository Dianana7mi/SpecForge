"""Create the tenant-scoped SpecForge schema."""

from alembic import op

revision = "0001_tenant_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE workspaces (
    name VARCHAR(128) NOT NULL, 
    repo_root_path TEXT NOT NULL, 
    current_tree_hash VARCHAR(64) NOT NULL, 
    allowed_mcp_tools JSONB DEFAULT '[]'::jsonb NOT NULL, 
    bm25_index_version BIGINT DEFAULT 0 NOT NULL, 
    id UUID NOT NULL, 
    tenant_id VARCHAR(64) NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id), 
    UNIQUE (tenant_id, id)
)
    """)
    op.execute("""
CREATE TABLE agent_runs (
    workspace_id UUID NOT NULL, 
    user_query TEXT NOT NULL, 
    task_status VARCHAR(32) NOT NULL, 
    verification_status VARCHAR(32) DEFAULT 'unverified' NOT NULL, 
    budget_config_json JSONB NOT NULL, 
    budget_used_json JSONB DEFAULT '{}'::jsonb NOT NULL, 
    provider_protocol VARCHAR(32) NOT NULL, 
    model_name VARCHAR(128) NOT NULL, 
    tool_contract_hash VARCHAR(64) NOT NULL, 
    trace_file_path TEXT NOT NULL, 
    id UUID NOT NULL, 
    tenant_id VARCHAR(64) NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(tenant_id, workspace_id) REFERENCES workspaces (tenant_id, id) ON DELETE CASCADE, 
    UNIQUE (tenant_id, id), 
    CONSTRAINT run_task_status CHECK (task_status IN ('running','waiting_approval','degraded','completed','failed')), 
    CONSTRAINT run_verification_status CHECK (verification_status IN ('unverified','passed','failed','stale')), 
    CONSTRAINT run_provider_protocol CHECK (provider_protocol IN ('responses','chat_completions'))
)
    """)
    op.execute("""
CREATE TABLE spec_documents (
    workspace_id UUID NOT NULL, 
    title VARCHAR(255) NOT NULL, 
    doc_version VARCHAR(64) NOT NULL, 
    file_sha256 VARCHAR(64) NOT NULL, 
    storage_uri TEXT NOT NULL, 
    ingest_status VARCHAR(32) NOT NULL, 
    idempotency_key VARCHAR(128) NOT NULL, 
    id UUID NOT NULL, 
    tenant_id VARCHAR(64) NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(tenant_id, workspace_id) REFERENCES workspaces (tenant_id, id) ON DELETE CASCADE, 
    UNIQUE (tenant_id, workspace_id, id), 
    UNIQUE (workspace_id, idempotency_key), 
    CONSTRAINT ingest_status CHECK (ingest_status IN ('pending','processing','ready','failed'))
)
    """)
    op.execute("""
CREATE TABLE agent_checkpoints (
    run_id UUID NOT NULL, 
    step_seq INTEGER NOT NULL, 
    node_name VARCHAR(64) NOT NULL, 
    workspace_tree_hash VARCHAR(64) NOT NULL, 
    provider_signature VARCHAR(128) NOT NULL, 
    tool_contract_hash VARCHAR(64) NOT NULL, 
    messages_json JSONB NOT NULL, 
    graph_state_json JSONB NOT NULL, 
    pending_calls_json JSONB NOT NULL, 
    id UUID NOT NULL, 
    tenant_id VARCHAR(64) NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(tenant_id, run_id) REFERENCES agent_runs (tenant_id, id) ON DELETE CASCADE, 
    UNIQUE (run_id, step_seq)
)
    """)
    op.execute("""
CREATE TABLE approval_tickets (
    run_id UUID NOT NULL, 
    call_id VARCHAR(128) NOT NULL, 
    tool_name VARCHAR(128) NOT NULL, 
    permission_scope VARCHAR(32) NOT NULL, 
    param_digest VARCHAR(64) NOT NULL, 
    payload_preview JSONB NOT NULL, 
    decision VARCHAR(32) DEFAULT 'pending' NOT NULL, 
    reviewer_id VARCHAR(64), 
    comment TEXT, 
    decided_at TIMESTAMP WITH TIME ZONE, 
    id UUID NOT NULL, 
    tenant_id VARCHAR(64) NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(tenant_id, run_id) REFERENCES agent_runs (tenant_id, id) ON DELETE CASCADE, 
    UNIQUE (run_id, call_id, param_digest), 
    CONSTRAINT approval_decision CHECK (decision IN ('pending','approved','rejected','expired')), 
    CONSTRAINT approval_scope CHECK (permission_scope IN ('file_write','sandbox_exec','mcp_mutate'))
)
    """)
    op.execute("""
CREATE TABLE audit_claims (
    run_id UUID NOT NULL, 
    claim_text TEXT NOT NULL, 
    static_evidence_ids UUID[] DEFAULT '{}' NOT NULL, 
    dynamic_evidence_ids UUID[] DEFAULT '{}' NOT NULL, 
    verify_status VARCHAR(32) NOT NULL, 
    mismatch_detail_json JSONB, 
    human_revision_history JSONB DEFAULT '[]'::jsonb NOT NULL, 
    id UUID NOT NULL, 
    tenant_id VARCHAR(64) NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(tenant_id, run_id) REFERENCES agent_runs (tenant_id, id) ON DELETE CASCADE, 
    CONSTRAINT claim_status CHECK (verify_status IN ('verified','missing_condition','conflict','stale_evidence','ungrounded'))
)
    """)
    op.execute("""
CREATE TABLE spec_evidences (
    workspace_id UUID NOT NULL, 
    doc_id UUID NOT NULL, 
    evidence_type VARCHAR(32) NOT NULL, 
    page_number INTEGER NOT NULL, 
    section_path TEXT, 
    table_id VARCHAR(64), 
    row_index INTEGER, 
    col_index INTEGER, 
    raw_content TEXT NOT NULL, 
    metadata_json JSONB DEFAULT '{}'::jsonb NOT NULL, 
    id UUID NOT NULL, 
    tenant_id VARCHAR(64) NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(tenant_id, workspace_id) REFERENCES workspaces (tenant_id, id) ON DELETE CASCADE, 
    FOREIGN KEY(tenant_id, workspace_id, doc_id) REFERENCES spec_documents (tenant_id, workspace_id, id) ON DELETE CASCADE, 
    UNIQUE (tenant_id, workspace_id, id), 
    CONSTRAINT evidence_type CHECK (evidence_type IN ('text_chunk','table_cell','table_row'))
)
    """)
    op.execute("""
CREATE TABLE tool_receipts (
    run_id UUID NOT NULL, 
    call_id VARCHAR(128) NOT NULL, 
    tool_name VARCHAR(128) NOT NULL, 
    permission_scope VARCHAR(32) NOT NULL, 
    param_digest VARCHAR(64) NOT NULL, 
    target_path TEXT, 
    pre_content_hash VARCHAR(64), 
    post_content_hash VARCHAR(64), 
    status VARCHAR(32) NOT NULL, 
    result_summary_json JSONB, 
    id UUID NOT NULL, 
    tenant_id VARCHAR(64) NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(tenant_id, run_id) REFERENCES agent_runs (tenant_id, id) ON DELETE CASCADE, 
    UNIQUE (run_id, call_id), 
    UNIQUE (tenant_id, id), 
    UNIQUE (tenant_id, run_id, id), 
    CONSTRAINT receipt_status CHECK (status IN ('prepared','atomic_replaced','committed','rolled_back','failed')), 
    CONSTRAINT receipt_scope CHECK (permission_scope IN ('read_only','file_write','sandbox_exec','mcp_mutate'))
)
    """)
    op.execute("""
CREATE TABLE spec_constraints (
    workspace_id UUID NOT NULL, 
    evidence_id UUID NOT NULL, 
    domain VARCHAR(64) NOT NULL, 
    subject_key VARCHAR(128) NOT NULL, 
    constraint_type VARCHAR(64) NOT NULL, 
    expected_value_json JSONB NOT NULL, 
    severity VARCHAR(16) DEFAULT 'must' NOT NULL, 
    id UUID NOT NULL, 
    tenant_id VARCHAR(64) NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(tenant_id, workspace_id) REFERENCES workspaces (tenant_id, id) ON DELETE CASCADE, 
    FOREIGN KEY(tenant_id, workspace_id, evidence_id) REFERENCES spec_evidences (tenant_id, workspace_id, id) ON DELETE CASCADE, 
    CONSTRAINT constraint_severity CHECK (severity IN ('must','should'))
)
    """)
    op.execute("""
CREATE TABLE verification_evidences (
    run_id UUID NOT NULL, 
    receipt_id UUID NOT NULL, 
    workspace_tree_hash VARCHAR(64) NOT NULL, 
    command TEXT NOT NULL, 
    exit_code INTEGER NOT NULL, 
    passed_count INTEGER DEFAULT 0 NOT NULL, 
    failed_count INTEGER DEFAULT 0 NOT NULL, 
    stdout_snippet TEXT, 
    log_artifact_uri TEXT NOT NULL, 
    is_stale BOOLEAN DEFAULT false NOT NULL, 
    invalidated_by_receipt UUID, 
    id UUID NOT NULL, 
    tenant_id VARCHAR(64) NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(tenant_id, run_id) REFERENCES agent_runs (tenant_id, id) ON DELETE CASCADE, 
    FOREIGN KEY(tenant_id, run_id, receipt_id) REFERENCES tool_receipts (tenant_id, run_id, id), 
    FOREIGN KEY(tenant_id, invalidated_by_receipt) REFERENCES tool_receipts (tenant_id, id), 
    UNIQUE (receipt_id)
)
    """)
    op.execute("""
CREATE INDEX idx_agent_runs_ws ON agent_runs (tenant_id, workspace_id, created_at DESC)
    """)
    op.execute("""
CREATE INDEX idx_audit_claims_run ON audit_claims (tenant_id, run_id)
    """)
    op.execute("""
CREATE INDEX idx_spec_evidences_meta_gin ON spec_evidences USING gin (metadata_json)
    """)
    op.execute("""
CREATE INDEX idx_spec_evidences_ws_meta ON spec_evidences (tenant_id, workspace_id, doc_id, evidence_type)
    """)
    op.execute("""
CREATE INDEX idx_spec_constraints_lookup ON spec_constraints (tenant_id, workspace_id, domain, subject_key)
    """)
    op.execute("""
CREATE INDEX idx_verify_evidences_run_fresh ON verification_evidences (tenant_id, run_id, is_stale)
    """)


def downgrade() -> None:
    op.drop_table("verification_evidences")
    op.drop_table("spec_constraints")
    op.drop_table("tool_receipts")
    op.drop_table("spec_evidences")
    op.drop_table("audit_claims")
    op.drop_table("approval_tickets")
    op.drop_table("agent_checkpoints")
    op.drop_table("spec_documents")
    op.drop_table("agent_runs")
    op.drop_table("workspaces")
