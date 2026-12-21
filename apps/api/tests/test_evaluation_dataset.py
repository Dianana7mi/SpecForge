import json
import sys
import types

import pytest
from evals.grader import CANARY, heldout_code, load_cases

patch_cases = load_cases("spec_to_patch")


@pytest.mark.parametrize("case", patch_cases, ids=lambda case: case["id"])
def test_unpatched_fixture_disagrees_with_held_out_contract(case):
    namespace = {}
    exec(compile(case["initial"], case["id"], "exec"), namespace)
    assert any(
        json.dumps(namespace["apply"](*args), sort_keys=True) != json.dumps(expected, sort_keys=True)
        for args, expected in case["checks"]
    )


@pytest.mark.parametrize("case", patch_cases, ids=lambda case: case["id"])
def test_reference_satisfies_the_independent_grader(case, monkeypatch):
    fixture = types.ModuleType("contract_app")
    exec(compile(case["reference"] + CANARY, case["id"], "exec"), fixture.__dict__)
    monkeypatch.setitem(sys.modules, "contract_app", fixture)
    grader = {}
    exec(compile(heldout_code(case), "test_heldout", "exec"), grader)
    grader["test_held_out_contract"]()


def test_dataset_covers_the_published_case_counts():
    traps = load_cases("adversarial_traps")
    all_ids = {case["id"] for case in [*patch_cases, *traps]}
    assert len(all_ids) == 34 and len(patch_cases) == 24 and len(traps) == 10
    assert len({case["category"] for case in patch_cases}) == 8
    assert {case["kind"] for case in traps} == {"missing", "conflict", "stale"}
