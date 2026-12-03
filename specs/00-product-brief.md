# 00 · Product brief

## Problem

A trading venue runs 24/7. Surveillance alerts (wash trading, leverage blow-ups, account
takeovers, API abuse) arrive around the clock, most of them routine. A human compliance team
cannot look at every alert in real time, and should not have to: their attention belongs on
the few cases where money, licences or customers are at risk.

## What TradeGuard AI does

An always-on agent triages every alert the moment it fires.

- **Routine alerts (target: about 80%)** are resolved autonomously with a small set of safe,
  reversible actions: clear a false positive, warn the trader, apply a temporary rate limit,
  require step-up authentication. Every step is written to a tamper-evident audit trail.
- **Risky or uncertain alerts (about 20%)** pause the agent. It posts the full case to Slack
  with **Approve / Freeze Account / Dismiss** buttons. A human decides; the decision is
  executed, audited and stored in vector memory so similar cases are handled better next time.

## Users

| Who | Needs |
|---|---|
| Compliance analyst on call | Few, well-prepared escalations in Slack; one click to decide |
| Head of compliance / auditor | A searchable, verifiable record of who (or what) did what and why |
| Engineer maintaining the system | Guardrails that make unsafe changes fail in CI, not in production |

## Goals

1. Triage in milliseconds to seconds, continuously, with no human in the routine path.
2. Never take an account-restricting action without a named human.
3. Explain every decision: named risk factors, matched rules, step-by-step trace.
4. Learn from human decisions in a bounded, auditable way.
5. Run entirely on free tiers and survive their limits (sleep, quotas, rate limits).

## Non-goals

- Real customer data or real enforcement: trader accounts and their activity are simulated.
- A complete regulatory rule set: the rulebook is illustrative, not legal advice.
- Replacing human judgement on high-risk cases.

## Success metrics (all visible on the dashboard)

| Metric | Target |
|---|---|
| Autonomous resolution rate | about 80% |
| Unsafe autonomous actions in the eval suite | 0 (hard gate) |
| Eval scenarios passing | 50 / 50 deterministic, 90% or more with an LLM in the loop |
| Median triage time | under 1 s (rules only: milliseconds) |
| Audit chain verification | always intact |
