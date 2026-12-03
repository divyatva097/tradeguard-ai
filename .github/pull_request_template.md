## What changed and why

<!-- One or two sentences. Link the spec section this implements (specs/…). -->

## Guardrail checklist

- [ ] No change widens what the agent may do without a human (`SAFE_AUTONOMOUS_ACTIONS`, `policy.decide`, `execute_action`)
- [ ] Detector / risk / policy changes come with a test or an eval scenario
- [ ] `schema.sql` and `specs/04-data-model.md` changed together (or neither changed)
- [ ] `python -m evals.run_evals` passes locally: 50/50, zero unsafe
- [ ] No secrets, tokens or connection strings in the diff

## How it was built

<!-- Which parts were AI-generated, and how you verified them (tests, evals, manual check). -->
