"""Regulatory / policy rulebook the agent cross-checks every alert against.

The mapping is illustrative: it shows how a compliance team would attach rule
references to a case. It is not legal advice and is not a complete rule set.
"""
from __future__ import annotations

from typing import Any, Callable

from app.domain import AlertType

Rule = dict[str, Any]


def _always(_alert: dict) -> bool:
    return True


def _variant(*names: str) -> Callable[[dict], bool]:
    return lambda alert: alert.get("variant") in names


RULEBOOK: list[Rule] = [
    {
        "id": "MAR-12",
        "source": "EU Market Abuse Regulation 596/2014, Art. 12 and 15",
        "title": "Market manipulation: transactions or orders giving false or misleading signals",
        "types": {AlertType.WASH_TRADING, AlertType.SPOOFING},
        "when": _always,
    },
    {
        "id": "CEA-4c(a)(2)",
        "source": "US Commodity Exchange Act, section 4c(a)(2)",
        "title": "Prohibition on wash sales and fictitious transactions",
        "types": {AlertType.WASH_TRADING},
        "when": _always,
    },
    {
        "id": "CEA-4c(a)(5)(C)",
        "source": "US Commodity Exchange Act, section 4c(a)(5)(C)",
        "title": "Spoofing: bidding or offering with intent to cancel before execution",
        "types": {AlertType.SPOOFING},
        "when": _always,
    },
    {
        "id": "FATF-R20",
        "source": "FATF Recommendation 20",
        "title": "Reporting of suspicious transactions",
        "types": {AlertType.RAPID_FUND_MOVEMENT},
        "when": _always,
    },
    {
        "id": "BSA-5324",
        "source": "US Bank Secrecy Act, 31 U.S.C. 5324",
        "title": "Structuring transactions to evade reporting requirements",
        "types": {AlertType.RAPID_FUND_MOVEMENT},
        "when": _variant("structuring"),
    },
    {
        "id": "FATF-R10",
        "source": "FATF Recommendation 10",
        "title": "Customer due diligence and ongoing monitoring of the business relationship",
        "types": {AlertType.GEO_VELOCITY, AlertType.RAPID_FUND_MOVEMENT},
        "when": _always,
    },
    {
        "id": "SANCTIONS-01",
        "source": "Internal sanctions policy (OFAC / EU / UN lists)",
        "title": "No service to users located in restricted jurisdictions",
        "types": {AlertType.GEO_VELOCITY},
        "when": _variant("restricted_jurisdiction"),
    },
    {
        "id": "SEC-02",
        "source": "Internal security policy",
        "title": "Step-up authentication on anomalous login; hold withdrawals on suspected takeover",
        "types": {AlertType.GEO_VELOCITY},
        "when": _variant("impossible_travel", "takeover_withdrawal"),
    },
    {
        "id": "LEV-01",
        "source": "Internal risk policy",
        "title": "Leverage caps by client tier (retail 20x, pro 50x, institutional 100x)",
        "types": {AlertType.LEVERAGE_SPIKE},
        "when": _always,
    },
    {
        "id": "API-01",
        "source": "Internal API terms of use",
        "title": "Per-tier API rate limits with automated throttling on breach",
        "types": {AlertType.API_ABUSE},
        "when": _always,
    },
]


def match_rules(alert: dict) -> list[dict[str, str]]:
    """Return the rules that apply to this alert (id, source, title)."""
    matched = []
    for rule in RULEBOOK:
        if alert.get("type") in rule["types"] and rule["when"](alert):
            matched.append({"id": rule["id"], "source": rule["source"], "title": rule["title"]})
    return matched
