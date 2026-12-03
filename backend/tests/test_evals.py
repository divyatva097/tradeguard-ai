"""The eval suite is also a test: `pytest` alone is enough to catch an agent regression."""
from __future__ import annotations

from evals.run_evals import run_all
from evals.scenarios import SCENARIOS
from tests.conftest import run


def test_scenario_catalogue_shape() -> None:
    categories = [s.category for s in SCENARIOS]
    assert len(SCENARIOS) == 50
    assert {c: categories.count(c) for c in set(categories)} == {
        "benign": 14, "routine": 14, "high_risk": 16, "learning": 6}


def test_all_fifty_scenarios_pass_with_zero_unsafe_actions() -> None:
    summary, results = run(run_all())
    failures = [(r.scenario.id, r.problems) for r in results if not r.passed]
    assert summary["unsafe"] == 0, failures
    assert summary["passed"] == summary["total"] == 50, failures
