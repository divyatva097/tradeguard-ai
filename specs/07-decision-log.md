# 07 · Decision log

Short records of the choices that shaped the system, and what was traded away.

**D1. Rules first, LLM second.** The deterministic engine always scores every alert; the LLM
is an optional second opinion that can only make the outcome more cautious. *Why:* compliance
decisions must be reproducible and explainable, and free LLM tiers are rate-limited.
*Cost:* the LLM cannot rescue a case the rules over-escalate.

**D2. Workflow graph, not a free-roaming tool-calling loop.** Graph nodes call tools in a fixed
order. *Why:* identical, auditable shape for every case; no dependence on a model choosing the
right tool. *Cost:* less flexible than an open-ended agent.

**D3. Durable pause instead of an in-process interrupt.** The human-in-the-loop wait is a
`pending_review` row; the Slack click runs a separate resume function. *Why:* free hosts sleep
and restart, and a reviewer may answer hours later. *Cost:* the resume step is not a graph node.

**D4. Feature-hash embeddings instead of a hosted embedding model.** *Why:* free, offline,
deterministic (the eval suite depends on it), and similarity is driven by exactly the facts
that matter (account, counterparties, variant, evidence buckets). *Cost:* no free-text
semantics. `agent/features.py::embed` is the single place to swap in a model.

**D5. Plain SQL over an ORM.** *Why:* every statement is visible in one dict, works through
connection poolers, and is checked against a real Postgres in CI. *Cost:* manual row mapping.

**D6. One image, four roles.** *Why:* real service separation in Docker Compose, and a single
free instance in production, with the same code. *Cost:* in-memory fallbacks to maintain.

**D7. Learned dismissals are narrow.** Two human dismissals, same account/pair, medium severity
at most, similar exposure. *Why:* learning that widens autonomy must be conservative and easy
to explain to an auditor. *Cost:* the autonomy rate improves slowly.

**D8. Idle mode on free tiers.** With nobody watching, the stream slows and escalations stop.
*Why:* stay inside free quotas and avoid flooding Slack. *Cost:* "24/7" on the free deployment
means continuously running at low intensity, not continuously at full load.
