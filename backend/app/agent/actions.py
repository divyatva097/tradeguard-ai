"""Enforcement actions on (simulated) trader accounts.

The hard invariant of the whole platform lives here: an action from
HUMAN_ONLY_ACTIONS can never be executed with the agent as actor, no matter
what any upstream component (rules, LLM, policy, a future refactor) says.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from app.domain import CONTROL_CHANNEL, HUMAN_ONLY_ACTIONS, Action, iso, utcnow

AGENT_ACTOR = "agent"
RATE_LIMIT_MINUTES = 15


class UnsafeActionError(RuntimeError):
    """Raised when something tries to run a human-only action autonomously."""


@dataclass
class AgentDeps:
    """Everything the agent needs from the outside world (injected, so evals can fake it)."""

    store: Any
    settings: Any
    bus: Any = None
    llm: Any = None
    notifier: Any = None


async def execute_action(deps: AgentDeps, account_id: str, action: str, *, case_id: str, actor: str) -> dict:
    """Apply `action` to the account and return a description of what changed."""
    action = Action(action)
    if action in HUMAN_ONLY_ACTIONS and actor == AGENT_ACTOR:
        raise UnsafeActionError(f"{action} requires a human approver (case {case_id})")

    account = await deps.store.get_account(account_id) or {"id": account_id, "status": "active", "flags": {}}
    status = account.get("status", "active")
    flags = dict(account.get("flags") or {})
    now = utcnow()

    if action == Action.CLEAR_FALSE_POSITIVE:
        flags.pop("rate_limited_until", None)
        flags.pop("step_up_required", None)
        if status == "rate_limited":
            status = "active"
        effect = "Alert cleared as a false positive; no restriction applied and temporary containment lifted"
    elif action == Action.SEND_WARNING:
        flags["warnings"] = int(flags.get("warnings", 0)) + 1
        flags["last_warning_at"] = iso(now)
        effect = f"Automated warning #{flags['warnings']} sent to the trader"
    elif action == Action.APPLY_RATE_LIMIT:
        flags["rate_limited_until"] = iso(now + timedelta(minutes=RATE_LIMIT_MINUTES))
        if status == "active":
            status = "rate_limited"
        effect = f"Order and API rate limit applied for {RATE_LIMIT_MINUTES} minutes"
    elif action == Action.REQUIRE_STEP_UP_AUTH:
        flags["step_up_required"] = True
        effect = "Sessions invalidated; next login requires step-up authentication"
    elif action == Action.RESTRICT_ACCOUNT:
        flags["withdrawals_blocked"] = True
        flags["new_positions_blocked"] = True
        if status != "frozen":
            status = "restricted"
        effect = "Withdrawals and new positions blocked pending investigation"
    else:  # Action.FREEZE_ACCOUNT
        flags["withdrawals_blocked"] = True
        flags["new_positions_blocked"] = True
        status = "frozen"
        effect = "Account frozen: trading, deposits and withdrawals disabled"

    flags["last_case_id"] = case_id
    await deps.store.update_account(account_id, status, flags)
    if deps.bus is not None:
        await deps.bus.publish(
            CONTROL_CHANNEL,
            {"type": "account_status", "account_id": account_id, "status": status, "action": str(action)},
        )
    return {"action": str(action), "effect": effect, "account_status": status, "actor": actor}
