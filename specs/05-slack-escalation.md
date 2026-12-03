# 05 · Slack escalation (human in the loop)

## When

`apply_policy` routes a case to `escalate` (see spec 03). The agent stores the case as
`pending_review` first, then posts to Slack. If Slack is unavailable the case still waits in
the dashboard review queue: an escalation is never lost because a notification failed.

## The message (`backend/app/slack/blocks.py`)

Header (severity, alert type, account) · summary · risk score, confidence, exposure, account
facts, the agent's recommendation and any interim containment · why it needs a human ·
the agent's reasoning · evidence · rules cross-checked · similar past human decisions ·
three buttons · footer with the case id and a dashboard link.

| Button | `action_id` | Effect |
|---|---|---|
| Approve: *recommended action* | `tg_approve` | Executes the agent's recommendation |
| Freeze Account | `tg_freeze` | Freezes the account (asks for confirmation) |
| Dismiss | `tg_dismiss` | Clears as false positive and lifts interim containment |

## The click

1. Slack sends `POST /slack/events`. Bolt verifies the signature with `SLACK_SIGNING_SECRET`.
2. The handler acknowledges within 3 seconds, then calls `review.resolve_case`.
3. `UPDATE cases … WHERE status = 'pending_review'` makes the first click win; later clicks get
   an ephemeral "already resolved" reply.
4. The action runs with the human as actor; audit rows `HUMAN_DECISION` and `ACTION_EXECUTED`
   record who decided and how long it took.
5. The decision is embedded and stored in `decision_memory` (audit row `MEMORY_WRITTEN`).
6. The Slack message is rewritten: buttons out, outcome in. The dashboard updates live.

The dashboard's review queue calls the same `resolve_case`, so both paths are identical. Turn it
off with `ALLOW_DASHBOARD_REVIEW=false` if only Slack reviewers should decide.

## Expiry

Escalations nobody answers within `REVIEW_SLA_MINUTES` are marked `expired`. No action is taken
and nothing is written to memory, because an expiry is not a human decision.

## Security

- Only signed Slack requests are accepted (Bolt); the bot token and signing secret come from
  the environment and never appear in logs.
- The bot needs `chat:write` and `chat:write.public` only.
- Button values carry just the case id; all authority checks happen server-side.
