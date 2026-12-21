from typing import TypedDict


class SpecForgeState(TypedDict, total=False):
    run_id: str
    tenant_id: str
    workspace_id: str
    user_query: str
    intent_type: str
    next_node: str
    plan_steps: list[str]
    retrieved_evidences: list[dict]
    extracted_constraints: list[dict]
    precheck_issues: list[dict]
    precheck_status: str
    retrieval_round: int
    execution_summary: dict
    verification_status: str
    audit_claims: list[dict]
    budget: dict
    required_subjects: list[str]
    messages: list[dict]
    pending: list[dict]
    read_ledger: dict
    used_tokens: int
    used_tool_calls: int
    used_retries: int
    degraded_reason: str
    final_text: str
    synthetic_test: bool
