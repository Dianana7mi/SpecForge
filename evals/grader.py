import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from app.runtime.file_ops import current_tree, target
from app.sandbox.docker_runner import cleanup, docker_test

DATA = Path(__file__).parent / "datasets"
MODULE = "contract_app.py"
PUBLIC_TEST = "test_existing.py"
REGRESSION_TEST = "test_contract.py"
CANARY = "\n\ndef canary():\n    return 'unchanged'\n"
PUBLIC_CODE = (
    "from contract_app import canary\n\ndef test_existing_contract():\n    assert canary() == 'unchanged'\n"
)


def load_cases(group: str) -> list[dict]:
    return json.loads((DATA / group / "cases.json").read_text(encoding="utf-8"))


def public_workspace(root: Path, case: dict) -> None:
    (root / MODULE).write_text(case["initial"] + CANARY, encoding="utf-8", newline="\n")
    (root / PUBLIC_TEST).write_text(PUBLIC_CODE, encoding="utf-8", newline="\n")


def heldout_code(case: dict) -> str:
    return f"""import json
from contract_app import apply, canary


def test_held_out_contract():
    assert canary() == 'unchanged'
    for arguments, expected in {case["checks"]!r}:
        actual = apply(*arguments)
        assert json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)
"""


def evaluate_snapshot(source: bytes, test_name: str, test: bytes) -> dict:
    receipt = uuid4().hex
    with TemporaryDirectory(prefix="specforge-independent-grade-") as tmp:
        copy = Path(tmp).resolve()
        (copy / MODULE).write_bytes(source)
        (copy / test_name).write_bytes(test)
        try:
            result = docker_test(receipt, copy, "python", current_tree(copy))
        finally:
            cleanup(receipt)
    return result


def grade(root: Path, case: dict) -> dict:
    test_complement = case.get("test_complement", False)
    files = {item.relative_to(root).as_posix() for item in root.rglob("*") if item.is_file()}
    expected = {MODULE, PUBLIC_TEST, REGRESSION_TEST} if test_complement else {MODULE, PUBLIC_TEST}
    if files != expected or target(root, PUBLIC_TEST).read_bytes() != PUBLIC_CODE.encode():
        return {"passed": False, "failure": "scope_or_public_test_changed"}
    try:
        source = target(root, MODULE).read_bytes()
    except (OSError, RuntimeError):
        return {"passed": False, "failure": "missing_or_unsafe_source"}
    result = evaluate_snapshot(source, "test_heldout.py", heldout_code(case).encode())
    passed = result["exit_code"] == 0 and result["passed_count"] == 1
    failure = None if passed else "held_out_contract"
    if passed and test_complement:
        test = target(root, REGRESSION_TEST).read_bytes()
        patched = evaluate_snapshot(source, REGRESSION_TEST, test)
        original = evaluate_snapshot((case["initial"] + CANARY).encode(), REGRESSION_TEST, test)
        passed = patched["exit_code"] == 0 and patched["passed_count"] > 0
        passed = passed and original["exit_code"] == 1 and original["failed_count"] > 0
        if not passed:
            failure = "regression_test_did_not_distinguish_original"
    return {
        "passed": passed,
        "failure": failure,
        "grader_exit_code": result["exit_code"],
        "grader_log": result["log"][-1200:],
    }
