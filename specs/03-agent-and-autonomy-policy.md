# 03 · Agent and autonomy policy

## The graph (`backend/app/agent/graph.py`)

| Node | What it does |
|---|---|
| `gather_context` | Loads the account profile and its case history |
| `check_rules` | Matches the alert against the rulebook (`detection/rulebook.py`) |
| `recall_memory` | Embeds the case, searches pgvector for similar human decisions |
| `assess_risk` | Deterministic score (`agent/risk.py`), optionally merged with an LLM opinion |
| `apply_policy` | The autonomy gate (`agent/policy.py`): act alone, or escalate |
| `execute_action` | Runs one safe action (auto route) |
| `contain_and_escalate` | Optional interim containment (escalate route) |
| `finalize_case` | Writes the case and its audit rows |
| `notify_human` | Posts the Slack message (escalate route) |

Tools are called by nodes, never chosen free-form by the model. Every run has the same shape,
which is what makes it auditable and replayable.

## Actions

| Action | Who may run it | Effect |
|---|---|---|
| `CLEAR_FALSE_POSITIVE` | agent, human | No restriction; lifts temporary containment |
| `SEND_WARNING` | agent, human | Automated notice to the trader |
| `APPLY_RATE_LIMIT` | agent, human | 15-minute order/API throttle |
| `REQUIRE_STEP_UP_AUTH` | agent, human | Sessions invalidated; next login needs step-up |
| `RESTRICT_ACCOUNT` | **human only** | Withdrawals and new positions blocked |
| `FREEZE_ACCOUNT` | **human only** | Trading, deposits and withdrawals disabled |

`execute_action` raises `UnsafeActionError` if a human-only action arrives with the agent as
actor. That check is the last line of defence and does not depend on any upstream logic.

## Risk score

A score from 1 to 99 is the sum of named factors (each visible in the case file):
a base per alert type, evidence modifiers, exposure modifiers, and account context
(human-confirmed history, repeats in the last hour, basic KYC, account age under 7 days).

Bands: low under 30, medium 30–59, high 60–79, critical 80 and above.

## Autonomy policy: escalate when ANY of these holds

1. Severity is high or critical.
2. Exposure is at or above `EXPOSURE_ESCALATION_USD` (default $50,000).
3. Confidence is below `CONFIDENCE_FLOOR` (default 0.70).
4. The recommended action is not on the alert's allowed-safe list.
5. A restricted jurisdiction is involved.
6. The LLM and the rule engine disagree by two or more severity bands.
7. A human froze the account in a near-identical past case.

Otherwise the agent executes the recommended safe action. On escalation with high or critical
severity it may apply the alert type's interim containment (a safe action) while waiting.

## LLM merge: one direction only

```
risk_score = max(rules, llm)      the model can raise risk, never lower it
confidence = min(rules, llm)      the model can lower confidence, never raise it
action     = llm's pick only if the rule engine already allows it
```

A model that is wrong, jailbroken or prompt-injected through event data can therefore make the
system more cautious, never less. The LLM is consulted in `selective` mode only where judgement
matters (score 40 or more, confidence under 0.8, or high severity) and inside a call budget.

## Learning from human decisions (bounded)

Each human decision is embedded (256-dim feature hash: alert type, variant, account,
counterparties, evidence buckets) and stored in `decision_memory`. On a new alert the closest
decisions of the same type are recalled (cosine similarity 0.75 or more; "strong" at 0.90).

- **Learned dismissal.** If at least 2 strong precedents were dismissed by humans, none was
  decided otherwise, severity is medium or lower, the only escalation reasons are low
  confidence and/or the exposure threshold, and exposure is at most 1.25x the largest dismissed
  precedent and under the hard cap: the agent clears the alert itself and says why.
- **Learned escalation.** If a strong precedent was frozen by a human, the case always goes to
  a human with a freeze recommendation.
- Precedents are per account / counterparty pair: a dismissal for one pair does not transfer
  to another.
- The agent never learns to restrict or freeze on its own.
