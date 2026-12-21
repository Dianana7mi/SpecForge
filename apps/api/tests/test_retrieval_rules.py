from uuid import uuid4

from app.db.models import SpecConstraint
from app.knowledge.comparability import precheck, table_constraint
from app.knowledge.retriever import compile_index, fuse, lexical_search


def rule(value, subject="order:amount"):
    return SpecConstraint(
        domain="api_contract",
        subject_key=subject,
        constraint_type="type_check",
        severity="must",
        evidence_id=uuid4(),
        expected_value_json=value,
    )


def test_comparability_finds_conflict_and_missing():
    issues = precheck([rule({"unit": "CNY"}), rule({"unit": "USD"}), rule({}, "order:tax")], {"order:id"})
    assert {issue["subject_key"]: issue["status"] for issue in issues} == {
        "order:amount": "conflict",
        "order:tax": "missing_condition",
        "order:id": "missing_condition",
    }


def test_missing_value_stays_missing():
    data = table_constraint({"domain": "api_contract", "subject_key": "amount", "constraint_type": "range"})
    assert data and data["expected_value_json"] == {}


def test_rrf_combines_branch_ranks():
    assert fuse(["dense", "both"], ["bm25", "both"])[0] == "both"


def test_lexical_excludes_unmatched_filter_and_terms():
    index = compile_index(
        [
            ["a", ["password", "policy"], {"doc_version": "1"}],
            ["b", ["password", "column"], {"doc_version": "2"}],
            ["c", ["taxonomy"], {"doc_version": "1"}],
        ]
    )
    assert lexical_search(index, "password", {"doc_version": "1"}, 10) == ["a"]
