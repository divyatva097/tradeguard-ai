"""Slack Block Kit messages for escalations. Pure functions: easy to unit test."""
from __future__ import annotations

import json
from typing import Any

from app.domain import ACTION_LABELS, ALERT_LABELS, CaseStatus

_SEVERITY_EMOJI = {"low": ":large_green_circle:", "medium": ":large_yellow_circle:",
                   "high": ":large_orange_circle:", "critical": ":red_circle:"}
_DECISION_EMOJI = {"approve": ":white_check_mark:", "freeze": ":ice_cube:", "dismiss": ":no_entry_sign:"}


def _label(action: str | None) -> str:
    return ACTION_LABELS.get(action, str(action)) if action else "None"


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _mrkdwn(text: str) -> dict[str, Any]:
    return {"type": "section", "text": {"type": "mrkdwn", "text": _truncate(text, 2900)}}


def _context_blocks(case: dict, dashboard_url: str) -> list[dict[str, Any]]:
    account = (case.get("context") or {}).get("account") or {}
    severity = str(case.get("severity", "")).lower()
    title = (
        f"{severity.upper()} · {ALERT_LABELS.get(case.get('alert_type'), case.get('alert_type'))} "
        f"· {case.get('account_id')}"
    )
    fields = [
        f"*Risk score*\n{case.get('risk_score')} / 100",
        f"*Agent confidence*\n{float(case.get('confidence') or 0):.0%}",
        f"*Exposure*\n${float(case.get('exposure_usd') or 0):,.0f}",
        f"*Account*\n{case.get('account_id')} · {account.get('tier', '?')} · KYC {account.get('kyc_level', '?')} "
        f"· {account.get('home_country', '?')}",
        f"*Agent recommends*\n{_label(case.get('recommended_action'))}",
        f"*Interim containment*\n{_label(case.get('interim_action')) if case.get('interim_action') else 'None applied'}",
    ]
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": _truncate(title, 148), "emoji": True}},
        _mrkdwn(f"{_SEVERITY_EMOJI.get(severity, ':warning:')} *{case.get('summary')}*"),
        {"type": "section", "fields": [{"type": "mrkdwn", "text": _truncate(f, 1900)} for f in fields]},
    ]
    reasons = case.get("escalation_reasons") or []
    if reasons:
        blocks.append(_mrkdwn("*Why this needs a human*\n" + "\n".join(f"• {r.get('text')}" for r in reasons)))
    blocks.append(_mrkdwn(f"*Agent reasoning*\n{case.get('rationale')}"))
    evidence = json.dumps(case.get("evidence") or {}, indent=2, default=str)
    blocks.append(_mrkdwn(f"*Evidence*\n```{_truncate(evidence, 2400)}```"))
    rules = case.get("rules") or []
    if rules:
        blocks.append(_mrkdwn("*Rules cross-checked*\n" + "\n".join(f"• `{r['id']}` {r['title']}" for r in rules[:6])))
    precedents = case.get("precedents") or []
    if precedents:
        lines = [
            f"• {float(p.get('similarity', 0)):.0%} similar: *{p.get('human_decision')}* by {p.get('decided_by')}"
            for p in precedents[:3]
        ]
        blocks.append(_mrkdwn("*Similar past human decisions*\n" + "\n".join(lines)))
    return blocks


def _footer(case: dict, dashboard_url: str) -> dict[str, Any]:
    return {
        "type": "context",
        "elements": [{
            "type": "mrkdwn",
            "text": (
                f"Case `{case.get('id')}` · triage {case.get('triage_ms')} ms · "
                f"<{dashboard_url}/?case={case.get('id')}|Open in dashboard> · TradeGuard AI"
            ),
        }],
    }


def escalation_blocks(case: dict, dashboard_url: str) -> tuple[str, list[dict[str, Any]]]:
    """Message posted when the agent pauses for a human. Returns (fallback_text, blocks)."""
    case_id = str(case.get("id"))
    blocks = _context_blocks(case, dashboard_url)
    blocks.append({
        "type": "actions",
        "block_id": "tg_review",
        "elements": [
            {
                "type": "button", "action_id": "tg_approve", "style": "primary", "value": case_id,
                "text": {"type": "plain_text",
                         "text": _truncate(f"Approve: {_label(case.get('recommended_action'))}", 72), "emoji": True},
            },
            {
                "type": "button", "action_id": "tg_freeze", "style": "danger", "value": case_id,
                "text": {"type": "plain_text", "text": "Freeze Account", "emoji": True},
                "confirm": {
                    "title": {"type": "plain_text", "text": "Freeze this account?"},
                    "text": {"type": "mrkdwn",
                             "text": f"Trading, deposits and withdrawals stop for *{case.get('account_id')}*."},
                    "confirm": {"type": "plain_text", "text": "Freeze"},
                    "deny": {"type": "plain_text", "text": "Cancel"},
                },
            },
            {
                "type": "button", "action_id": "tg_dismiss", "value": case_id,
                "text": {"type": "plain_text", "text": "Dismiss", "emoji": True},
            },
        ],
    })
    blocks.append(_footer(case, dashboard_url))
    fallback = (
        f"[{str(case.get('severity', '')).upper()}] {case.get('summary')} "
        f"(case {case_id}; agent recommends {_label(case.get('recommended_action'))})"
    )
    return fallback, blocks


def resolved_blocks(case: dict, reviewer: str, dashboard_url: str) -> tuple[str, list[dict[str, Any]]]:
    """Same message with the buttons replaced by the outcome."""
    blocks = _context_blocks(case, dashboard_url)
    if case.get("status") == CaseStatus.EXPIRED:
        outcome = ":hourglass: *Expired* — nobody answered inside the review window. No action was taken."
    else:
        decision = str(case.get("human_decision") or "")
        outcome = (
            f"{_DECISION_EMOJI.get(decision, ':white_check_mark:')} *{decision.upper()}* by *{reviewer}* — "
            f"{_label(case.get('action'))}. Decision saved to the agent's memory."
        )
    blocks.append(_mrkdwn(outcome))
    blocks.append(_footer(case, dashboard_url))
    return f"Case {case.get('id')} resolved: {outcome}", blocks
