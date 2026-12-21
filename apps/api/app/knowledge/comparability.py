import json
from collections import defaultdict
from typing import Any
from uuid import UUID

from app.db.models import SpecConstraint


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, ensure_ascii=False)


def table_constraint(fields: dict[str, str]) -> dict[str, Any] | None:
    required = {"domain", "subject_key", "constraint_type"}
    if not required <= fields.keys():
        return None
    expected = fields.get("expected_value_json") or fields.get("expected_value")
    value = None
    if expected:
        try:
            value = json.loads(expected)
        except (ValueError, TypeError):
            pass
    identity = {field: fields[field].strip() for field in sorted(required)}
    if all(value.casefold() == key for key, value in identity.items()):
        return None
    if not all(identity.values()) or any(
        len(v) > (128 if k == "subject_key" else 64) for k, v in identity.items()
    ):
        return None
    severity = "should" if fields.get("severity", "").strip().casefold() == "should" else "must"
    return {
        **identity,
        "expected_value_json": value if isinstance(value, dict) else {},
        "severity": severity,
    }


def precheck(rules: list[SpecConstraint], required_subjects: set[str] | None = None) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str, str], list[SpecConstraint]] = defaultdict(list)
    missing = set(required_subjects or ())
    issues: list[dict[str, Any]] = []
    for rule in rules:
        groups[(rule.domain, rule.subject_key, rule.constraint_type)].append(rule)
        if rule.expected_value_json:
            missing.discard(rule.subject_key)
        elif rule.severity == "must":
            issues.append(
                {
                    "status": "missing_condition",
                    "subject_key": rule.subject_key,
                    "evidence_ids": [str(rule.evidence_id)],
                }
            )
    for (_, subject, _), group in groups.items():
        if len({canonical(r.expected_value_json) for r in group if r.expected_value_json}) > 1:
            issues.append(
                {
                    "status": "conflict",
                    "subject_key": subject,
                    "evidence_ids": [str(r.evidence_id) for r in group],
                }
            )
    issues.extend(
        {"status": "missing_condition", "subject_key": subject, "evidence_ids": []}
        for subject in sorted(missing)
    )
    return issues


def rule_view(rule: SpecConstraint) -> dict[str, str | UUID | dict[str, Any]]:
    return {
        "id": rule.id,
        "evidence_id": rule.evidence_id,
        "domain": rule.domain,
        "subject_key": rule.subject_key,
        "constraint_type": rule.constraint_type,
        "expected_value": rule.expected_value_json,
        "severity": rule.severity,
    }
