# 02 · Detection rules

Detectors live in `backend/app/detection/engine.py`. They are pure Python with no I/O and take
time from the event (`event["ts"]`), so replayed scenarios behave exactly like the live stream.
Detectors state facts (evidence + exposure). They never score risk or choose an action.

Thresholds are fields of the `Thresholds` dataclass; change them there and add an eval scenario.

| Alert | Fires when | Variants | Exposure |
|---|---|---|---|
| `WASH_TRADING` | Opposite trades between the same two accounts, same symbol, quantities within 10%, inside 120 s. Linked accounts (same owner, shared device, or self-trade): 2 round trips. Unlinked accounts: 5. | `self_trade`, `same_beneficial_owner`, `shared_device`, `unlinked_pair` | matched volume |
| `LEVERAGE_SPIKE` | Leverage is at least 2.5x the account's median of its last trades (5 or more on record) and at least 10x; or above the tier cap (retail 20x, pro 50x, institutional 100x). | `spike_within_cap`, `over_tier_cap` | position notional |
| `GEO_VELOCITY` | Two logins from different countries within 6 h whose implied speed is 1,000 km/h or more over 500 km or more; or a login from a restricted jurisdiction; or a withdrawal to a new destination within 15 min of an impossible-travel login on a new device. | `impossible_travel`, `restricted_jurisdiction`, `takeover_withdrawal` | withdrawal amount |
| `API_ABUSE` | Requests in a 10 s window reach 1.5x the tier limit (retail 100, pro 600, institutional 2,000). | `rate_limit_breach` | none |
| `SPOOFING` | 4 or more large orders (at least max($25k, 3x typical size)) cancelled within 2 s each inside 30 s, with a cancel ratio of 80% or more. | `no_fills`, `with_opposite_fills` (same symbol, other side, while the orders rested) | opposite-side fills |
| `RAPID_FUND_MOVEMENT` | Pass-through: 80% or more of the latest deposit ($1k or more) withdrawn within 30 min with trading under 10% of it. Structuring: 3 or more deposits between $8,000 and $9,999.99 within 60 min. | `pass_through`, `structuring` | amount moved |

## Alert hygiene

- **Debounce.** Growing bursts (wash trades, API floods, spoofing, structuring) are held until
  2 s of quiet, at most 8 s, then emitted once with their final magnitude.
- **Cooldown.** The same pattern on the same account or pair is suppressed for 90 s unless it
  grew 4x.
- **Market stress.** A `market_shock` event marks a 180 s window; leverage alerts inside it
  carry `market_stress: true`.

## Known limits (honest list)

- Country centroids stand in for IP geolocation.
- Linked accounts are known only through `owner_id` and `device_ids`.
- No order-book reconstruction: spoofing is inferred from order/cancel timing and size.
