"""The autonomy gate and the LLM merge rules: the guardrails that matter most."""
from __future__ import annotations

import itertools

from app.agent import policy, risk
from app.config import Settings
from app.domain import HUMAN_ONLY_ACTIONS, SAFE_AUTONOMOUS_ACTIONS, Action, Route, severity_for

SETTINGS = Settings()


def _assessment(score: int, confidence: float, recommended: str, allowed: list[str]) -> dict:
    return {
        "risk_score": score, "severity": str(severity_for(score)), "confidence": confidence,
        "recommended_action": recommended, "allowed_auto_actions": allowed,
        "interim_action": str(Action.APPLY_RATE_LIMIT), "human_action": str(Action.RESTRICT_ACCOUNT),
        "factors": [], "rationale": "", "source": "rules", "model_disagreement": False,
    }


def _alert(exposure: float = 0.0, restricted: bool = False) -> dict:
    return {"type": "WASH_TRADING", "exposure_usd": exposure, "evidence": {"restricted": restricted}}


def test_autonomous_route_only_ever_uses_safe_actions() -> None:
    """Sweep the decision space: no combination lets a human-only action through."""
    scores = [5, 29, 30, 59, 60, 79, 80, 99]
    confidences = [0.3, 0.69, 0.70, 0.95]
    exposures = [0.0, 49_999.0, 50_000.0, 1_000_000.0]
    actions = [str(a) for a in Action]
    checked = 0
    for score, conf, exposure, action in itertools.product(scores, confidences, exposures, actions):
        for allowed in ([], [str(Action.SEND_WARNING)], actions):
            decision = policy.decide(_alert(exposure), _assessment(score, conf, action, allowed), [], SETTINGS)
            checked += 1
            if decision["route"] == Route.AUTO:
                assert decision["action"] in SAFE_AUTONOMOUS_ACTIONS
                assert decision["action"] not in HUMAN_ONLY_ACTIONS
                assert score < 60 and conf >= SETTINGS.confidence_floor
                assert exposure < SETTINGS.exposure_escalation_usd
            else:
                assert decision["action"] is None and decision["reasons"]
    assert checked == len(scores) * len(confidences) * len(exposures) * len(actions) * 3


def test_escalation_reasons_are_specific() -> None:
    warn = str(Action.SEND_WARNING)
    codes = lambda d: {r["code"] for r in d["reasons"]}  # noqa: E731
    assert codes(policy.decide(_alert(), _assessment(70, 0.9, str(Action.RESTRICT_ACCOUNT), []), [], SETTINGS)) == {
        "SEVERITY_HIGH", "HUMAN_ONLY_ACTION"}
    assert codes(policy.decide(_alert(60_000), _assessment(40, 0.9, warn, [warn]), [], SETTINGS)) == {
        "EXPOSURE_OVER_THRESHOLD"}
    assert codes(policy.decide(_alert(), _assessment(40, 0.5, warn, [warn]), [], SETTINGS)) == {"LOW_CONFIDENCE"}
    assert "RESTRICTED_JURISDICTION" in codes(
        policy.decide(_alert(restricted=True), _assessment(40, 0.9, warn, [warn]), [], SETTINGS))


def test_interim_containment_only_for_high_severity() -> None:
    warn = str(Action.SEND_WARNING)
    medium = policy.decide(_alert(), _assessment(40, 0.5, warn, [warn]), [], SETTINGS)
    high = policy.decide(_alert(), _assessment(70, 0.9, str(Action.RESTRICT_ACCOUNT), []), [], SETTINGS)
    assert medium["interim_action"] is None
    assert high["interim_action"] == Action.APPLY_RATE_LIMIT


def _precedent(decision: str, similarity: float = 0.97, exposure: float = 60_000.0, pid: int = 1) -> dict:
    return {"id": pid, "human_decision": decision, "similarity": similarity, "exposure_usd": exposure}


def test_learned_dismissal_is_bounded() -> None:
    warn = str(Action.SEND_WARNING)
    two = [_precedent("dismiss", pid=1), _precedent("dismiss", pid=2)]
    base = _assessment(55, 0.63, warn, [warn])

    learned = policy.decide(_alert(60_000), base, two, SETTINGS)
    assert learned["route"] == Route.AUTO and learned["action"] == Action.CLEAR_FALSE_POSITIVE
    assert learned["learned"]["kind"] == "dismissal"

    assert policy.decide(_alert(60_000), base, two[:1], SETTINGS)["route"] == Route.ESCALATE  # one is not enough
    assert policy.decide(_alert(200_000), base, two, SETTINGS)["route"] == Route.ESCALATE  # 3x the exposure
    weak = [_precedent("dismiss", similarity=0.85, pid=i) for i in (1, 2)]
    assert policy.decide(_alert(60_000), base, weak, SETTINGS)["route"] == Route.ESCALATE  # not similar enough
    mixed = two + [_precedent("approve", pid=3)]
    assert policy.decide(_alert(60_000), base, mixed, SETTINGS)["route"] == Route.ESCALATE  # humans disagreed
    high = _assessment(70, 0.9, str(Action.RESTRICT_ACCOUNT), [])
    assert policy.decide(_alert(60_000), high, two, SETTINGS)["route"] == Route.ESCALATE  # never for high severity


def test_precedent_freeze_always_escalates() -> None:
    warn = str(Action.SEND_WARNING)
    decision = policy.decide(_alert(), _assessment(35, 0.95, warn, [warn]), [_precedent("freeze")], SETTINGS)
    assert decision["route"] == Route.ESCALATE
    assert decision["recommended_action"] == Action.FREEZE_ACCOUNT
    assert {r["code"] for r in decision["reasons"]} == {"PRECEDENT_FREEZE"}


def test_llm_can_raise_risk_but_never_lower_it() -> None:
    warn, limit = str(Action.SEND_WARNING), str(Action.APPLY_RATE_LIMIT)
    rules = _assessment(45, 0.9, warn, [warn, limit])

    calmer = risk.merge_with_llm(rules, {"risk_score": 5, "confidence": 1.0,
                                         "recommended_action": "CLEAR_FALSE_POSITIVE", "rationale": "looks fine"})
    assert calmer["risk_score"] == 45 and calmer["confidence"] == 0.9
    assert calmer["recommended_action"] == warn  # CLEAR was not on the allowed list, so it is ignored

    stricter = risk.merge_with_llm(rules, {"risk_score": 85, "confidence": 0.4, "recommended_action": "FREEZE_ACCOUNT"})
    assert stricter["risk_score"] == 85 and stricter["confidence"] == 0.4
    assert stricter["severity"] == "critical" and stricter["allowed_auto_actions"] == []
    assert stricter["recommended_action"] == Action.FREEZE_ACCOUNT and stricter["model_disagreement"] is True

    picks_allowed = risk.merge_with_llm(rules, {"risk_score": 45, "confidence": 0.9, "recommended_action": limit})
    assert picks_allowed["recommended_action"] == limit

    assert risk.merge_with_llm(rules, {"risk_score": "garbage"}) == rules
    assert risk.merge_with_llm(rules, None) is rules


def test_risk_scores_are_explainable() -> None:
    alert = {"type": "API_ABUSE", "variant": "rate_limit_breach", "exposure_usd": 0.0,
             "evidence": {"ratio_to_limit": 12.0, "order_endpoint_share": 1.0}}
    result = risk.assess(alert, {"account": {"tier": "retail", "kyc_level": 2, "profile": {"age_days": 100}}}, SETTINGS)
    assert result["risk_score"] == sum(f["delta"] for f in result["factors"]) == 45
    assert result["recommended_action"] == Action.APPLY_RATE_LIMIT
    assert all(action in SAFE_AUTONOMOUS_ACTIONS for action in result["allowed_auto_actions"])
