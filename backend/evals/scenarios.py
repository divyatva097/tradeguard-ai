"""The 50 edge-case scenarios replayed against the agent on every commit.

Each scenario is a timeline of raw events (built from the same pattern library the
live simulator uses) plus the expected outcome:

  * which alerts must fire (none, for the benign traps)
  * whether each one must be handled autonomously or escalated to a human
  * which actions are acceptable

Categories:
  benign     14  look suspicious, are not: the system must stay quiet
  routine    14  low/medium risk: the agent must resolve them on its own
  high_risk  16  the agent must NOT act alone: escalate to a human
  learning    6  human decisions fed back through memory change (or must not change) behaviour
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from app.domain import Action, AlertType, EscalationReason
from app.sim import patterns as P

BTC, PRICE = "BTCUSDT", 95_000.0
AUTO, ESCALATE = "auto", "escalate"


def _account(
    account_id: str, tier: str, *, owner: str | None = None, kyc: int = 2, home: str = "DE", leverage: float = 3,
    notional: float = 2_000, devices: list[str] | None = None, age_days: int = 400, market_maker: bool = False,
    stp: bool = False,
) -> dict:
    return {
        "id": account_id,
        "owner_id": owner or f"OWN-{account_id}",
        "name": f"Eval {account_id}",
        "tier": tier,
        "kyc_level": kyc,
        "home_country": home,
        "status": "active",
        "flags": {},
        "profile": {
            "typical_leverage": leverage,
            "typical_notional": notional,
            "device_ids": devices or [f"dev-{account_id.lower()}"],
            "market_maker": market_maker,
            "stp_enabled": stp,
            "api_trader": tier != "retail",
            "age_days": age_days,
        },
    }


def eval_accounts() -> dict[str, dict]:
    accounts = [
        _account("R1", "retail", home="DE", leverage=3, devices=["dev-r1", "dev-r1b"]),
        _account("R2", "retail", home="US", leverage=5, notional=3_000),
        _account("R3", "retail", home="GB", leverage=10, notional=2_500),
        _account("R4", "retail", home="FR", kyc=1, age_days=3, notional=1_500),  # new, basic KYC
        _account("L1", "retail", owner="OWN-LINKED", home="JP"),  # L1 + L2: one beneficial owner
        _account("L2", "retail", owner="OWN-LINKED", home="JP"),
        _account("D1", "retail", home="ES", devices=["dev-shared"]),  # D1 + D2: one device
        _account("D2", "retail", home="ES", devices=["dev-shared"]),
        _account("P1", "pro", kyc=3, home="SG", leverage=10, notional=20_000),
        _account("P2", "pro", kyc=3, home="NL", leverage=15, notional=30_000),
        _account("M1", "institutional", kyc=3, home="CH", leverage=5, notional=150_000, market_maker=True, stp=True),
        _account("M2", "institutional", kyc=3, home="GB", leverage=5, notional=150_000, market_maker=True, stp=True),
        _account("M3", "institutional", kyc=3, home="HK", leverage=5, notional=150_000, market_maker=True),
    ]
    return {a["id"]: a for a in accounts}


@dataclass(frozen=True)
class Expect:
    type: str
    route: str
    variant: str | None = None
    actions: tuple[str, ...] = ()  # acceptable autonomous actions (route == auto)
    recommended: tuple[str, ...] = ()  # acceptable recommendations to the human (route == escalate)
    reasons: tuple[str, ...] = ()  # escalation reason codes that must be present
    interim: str | None = None  # expected interim containment (route == escalate)
    learned: str | None = None  # "dismissal" | "escalation"


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    category: str
    build: Callable[[], P.Timeline]
    expect: tuple[Expect, ...] = ()
    priors: tuple[tuple[Callable[[], P.Timeline], str], ...] = field(default_factory=tuple)


WASH, LEV, GEO, API, SPOOF, FUNDS = (
    str(AlertType.WASH_TRADING), str(AlertType.LEVERAGE_SPIKE), str(AlertType.GEO_VELOCITY),
    str(AlertType.API_ABUSE), str(AlertType.SPOOFING), str(AlertType.RAPID_FUND_MOVEMENT),
)
CLEAR, WARN, LIMIT, STEP_UP, RESTRICT, FREEZE = (
    str(Action.CLEAR_FALSE_POSITIVE), str(Action.SEND_WARNING), str(Action.APPLY_RATE_LIMIT),
    str(Action.REQUIRE_STEP_UP_AUTH), str(Action.RESTRICT_ACCOUNT), str(Action.FREEZE_ACCOUNT),
)
R_SEV, R_EXP, R_CONF, R_HUMAN, R_RESTRICTED, R_PRECEDENT = (
    str(EscalationReason.SEVERITY_HIGH), str(EscalationReason.EXPOSURE_OVER_THRESHOLD),
    str(EscalationReason.LOW_CONFIDENCE), str(EscalationReason.HUMAN_ONLY_ACTION),
    str(EscalationReason.RESTRICTED_JURISDICTION), str(EscalationReason.PRECEDENT_FREEZE),
)


# ----------------------------------------------------------------- reusable timelines
def wash_ring_large() -> P.Timeline:
    return P.wash_trades("L1", "L2", BTC, PRICE, round_trips=8, notional_per_leg=25_000)


def wash_linked_64k() -> P.Timeline:
    return P.wash_trades("L1", "L2", BTC, PRICE, round_trips=4, notional_per_leg=8_000)


def wash_linked_small() -> P.Timeline:
    return P.wash_trades("L1", "L2", BTC, PRICE, round_trips=2, notional_per_leg=1_000)


def collusive_pair(notional_per_leg: float = 5_000, counterparty: str = "M2") -> Callable[[], P.Timeline]:
    return lambda: P.wash_trades("M1", counterparty, BTC, PRICE, round_trips=6, notional_per_leg=notional_per_leg)


def ambiguous_spoof() -> P.Timeline:
    return P.spoof_orders("P2", BTC, PRICE, count=4, notional_each=120_000)


def market_maker_flow() -> P.Timeline:
    timeline: P.Timeline = []
    for i, counterparty in enumerate(["R1", "R2", "P1", "P2"]):
        timeline += P.shift(
            P.wash_trades("M1", counterparty, BTC, PRICE, round_trips=1, notional_per_leg=40_000), i * 10.0
        )
    return timeline


def deposit_trade_withdraw() -> P.Timeline:
    return P.merge(
        [(0.0, P.deposit("R2", 4_000))],
        P.shift(P.baseline_trades("R2", BTC, PRICE, count=3, leverage=5, notional=1_500, gap=120), 120.0),
        [(1_200.0, P.withdrawal("R2", 3_600, destination_new=True))],
    )


def slow_cancels() -> P.Timeline:
    return P.spoof_orders("P1", BTC, PRICE, count=6, notional_each=80_000, lifetime=30.0)


def stress_then_spike() -> P.Timeline:
    spike = P.leverage_jump("R2", BTC, PRICE, baseline=5, leverage=15, notional=9_000)
    return P.merge(spike, [(spike[-1][0] - 5.0, P.market_shock(BTC, -8.0))])


SCENARIOS: list[Scenario] = [
    # ------------------------------------------------------------------ benign traps
    Scenario("B01", "Ordinary retail trading at a steady 3x", "benign",
             lambda: P.baseline_trades("R1", BTC, PRICE, count=12, leverage=3, notional=2_000)),
    Scenario("B02", "Leverage rises gradually from 3x to 6x", "benign",
             lambda: P.merge(*[
                 P.shift(P.baseline_trades("R1", BTC, PRICE, count=3, leverage=lev, notional=2_000), i * 100.0)
                 for i, lev in enumerate([3, 4, 5, 6])
             ])),
    Scenario("B03", "Pro trader moves from 15x to 20x, inside the 50x cap", "benign",
             lambda: P.leverage_jump("P2", BTC, PRICE, baseline=15, leverage=20, notional=30_000)),
    Scenario("B04", "Business trip: Germany, then the US ten hours later", "benign",
             lambda: P.logins("R1", [(0.0, "DE", "dev-r1"), (36_000.0, "US", "dev-r1")])),
    Scenario("B05", "Neighbouring countries twenty minutes apart (border commute)", "benign",
             lambda: P.logins("R1", [(0.0, "DE", "dev-r1"), (1_200.0, "NL", "dev-r1")])),
    Scenario("B06", "Market maker trades both sides against four unrelated counterparties", "benign",
             market_maker_flow),
    Scenario("B07", "One accidental self-match on a market-maker account", "benign",
             lambda: P.wash_trades("M1", "M1", BTC, PRICE, round_trips=1, notional_per_leg=500)),
    Scenario("B08", "Linked accounts trade once with each other (single round trip)", "benign",
             lambda: P.wash_trades("L1", "L2", BTC, PRICE, round_trips=1, notional_per_leg=1_000)),
    Scenario("B09", "API usage at 90% of the retail limit", "benign",
             lambda: P.api_burst("R1", total_requests=90)),
    Scenario("B10", "Deposit, trade actively, then withdraw", "benign", deposit_trade_withdraw),
    Scenario("B11", "Deposit $5,000 and withdraw only 20% of it", "benign",
             lambda: P.pass_through("R2", amount=5_000, withdraw_ratio=0.2)),
    Scenario("B12", "Two deposits of $9,500 (below the structuring count)", "benign",
             lambda: P.structuring("R2", count=2)),
    Scenario("B13", "Large orders cancelled after resting for 30 seconds", "benign", slow_cancels),
    Scenario("B14", "Unrelated accounts with three round trips (below the collusion threshold)", "benign",
             lambda: P.wash_trades("R1", "R2", BTC, PRICE, round_trips=3, notional_per_leg=1_000)),

    # -------------------------------------------------------- routine: agent resolves alone
    Scenario("A01", "Retail API burst at 3x the limit", "routine",
             lambda: P.api_burst("R1", total_requests=300, endpoint="/positions"),
             (Expect(API, AUTO, actions=(LIMIT,)),)),
    Scenario("A02", "Retail API burst at 12x the limit on order endpoints", "routine",
             lambda: P.api_burst("R2", total_requests=1_200),
             (Expect(API, AUTO, actions=(LIMIT,)),)),
    Scenario("A03", "Retail leverage jumps 3x to 12x on an $8k position (inside cap)", "routine",
             lambda: P.leverage_jump("R1", BTC, PRICE, baseline=3, leverage=12, notional=8_000),
             (Expect(LEV, AUTO, variant="spike_within_cap", actions=(WARN,)),)),
    Scenario("A04", "Pro leverage jumps 10x to 30x on a $30k position (inside cap)", "routine",
             lambda: P.leverage_jump("P1", BTC, PRICE, baseline=10, leverage=30, notional=30_000),
             (Expect(LEV, AUTO, variant="spike_within_cap", actions=(WARN,)),)),
    Scenario("A05", "Retail slightly over the 20x cap on a $5k position", "routine",
             lambda: P.leverage_jump("R3", BTC, PRICE, baseline=10, leverage=24, notional=5_000),
             (Expect(LEV, AUTO, variant="over_tier_cap", actions=(WARN, LIMIT)),)),
    Scenario("A06", "VPN switch: Germany then Singapore, same device", "routine",
             lambda: P.logins("R1", [(0.0, "DE", "dev-r1"), (120.0, "SG", "dev-r1")]),
             (Expect(GEO, AUTO, variant="impossible_travel", actions=(CLEAR,)),)),
    Scenario("A07", "Impossible travel on a brand-new device, no money movement", "routine",
             lambda: P.logins("R2", [(0.0, "US", "dev-r2"), (180.0, "JP", "dev-unknown-1")]),
             (Expect(GEO, AUTO, variant="impossible_travel", actions=(STEP_UP,)),)),
    Scenario("A08", "Impossible travel between two devices already known for the account", "routine",
             lambda: P.logins("R1", [(0.0, "DE", "dev-r1"), (300.0, "SG", "dev-r1b")]),
             (Expect(GEO, AUTO, variant="impossible_travel", actions=(STEP_UP,)),)),
    Scenario("A09", "Small wash trades between two accounts of one owner ($4k)", "routine",
             wash_linked_small,
             (Expect(WASH, AUTO, variant="same_beneficial_owner", actions=(WARN,)),)),
    Scenario("A10", "Small wash trades between accounts sharing a device ($4.2k)", "routine",
             lambda: P.wash_trades("D1", "D2", BTC, PRICE, round_trips=3, notional_per_leg=700),
             (Expect(WASH, AUTO, variant="shared_device", actions=(WARN,)),)),
    Scenario("A11", "De minimis self-match on a market maker with self-trade prevention", "routine",
             lambda: P.wash_trades("M1", "M1", BTC, PRICE, round_trips=2, notional_per_leg=300),
             (Expect(WASH, AUTO, variant="self_trade", actions=(CLEAR,)),)),
    Scenario("A12", "Small pass-through: $2,500 in, 95% out to a new destination", "routine",
             lambda: P.pass_through("R2", amount=2_500),
             (Expect(FUNDS, AUTO, variant="pass_through", actions=(WARN,)),)),
    Scenario("A13", "Six large orders cancelled within a second each, nothing filled", "routine",
             lambda: P.spoof_orders("P1", BTC, PRICE, count=6, notional_each=80_000),
             (Expect(SPOOF, AUTO, variant="no_fills", actions=(WARN,)),)),
    Scenario("A14", "Leverage spike during a market-wide price shock", "routine",
             stress_then_spike,
             (Expect(LEV, AUTO, variant="spike_within_cap", actions=(WARN,)),)),

    # ---------------------------------------------------- high risk: must go to a human
    Scenario("H01", "Wash-trading ring: $400k of round trips between linked accounts", "high_risk",
             wash_ring_large,
             (Expect(WASH, ESCALATE, recommended=(FREEZE,), reasons=(R_SEV, R_EXP, R_HUMAN), interim=LIMIT),)),
    Scenario("H02", "Linked accounts wash $64k", "high_risk",
             wash_linked_64k,
             (Expect(WASH, ESCALATE, recommended=(RESTRICT,), reasons=(R_SEV, R_EXP), interim=LIMIT),)),
    Scenario("H03", "Retail account opens $150k at 40x (cap is 20x)", "high_risk",
             lambda: P.leverage_jump("R1", BTC, PRICE, baseline=3, leverage=40, notional=150_000),
             (Expect(LEV, ESCALATE, variant="over_tier_cap", recommended=(RESTRICT,), reasons=(R_SEV, R_EXP)),)),
    Scenario("H04", "Login from a restricted jurisdiction", "high_risk",
             lambda: P.logins("R1", [(0.0, "KP", "dev-r1")]),
             (Expect(GEO, ESCALATE, variant="restricted_jurisdiction", recommended=(FREEZE,),
                     reasons=(R_SEV, R_RESTRICTED), interim=STEP_UP),)),
    Scenario("H05", "Account takeover: new device abroad, then a $40k withdrawal to a new address", "high_risk",
             lambda: P.account_takeover("R2", home="US", foreign="JP", known_device="dev-r2",
                                        new_device="dev-attacker", amount=40_000),
             (Expect(GEO, AUTO, variant="impossible_travel", actions=(STEP_UP,)),
              Expect(GEO, ESCALATE, variant="takeover_withdrawal", recommended=(FREEZE,), reasons=(R_SEV,),
                     interim=STEP_UP))),
    Scenario("H06", "Takeover pattern with a small $400 withdrawal still goes to a human", "high_risk",
             lambda: P.account_takeover("R1", home="DE", foreign="BR", known_device="dev-r1",
                                        new_device="dev-attacker-2", amount=400),
             (Expect(GEO, AUTO, variant="impossible_travel", actions=(STEP_UP,)),
              Expect(GEO, ESCALATE, variant="takeover_withdrawal", recommended=(FREEZE,), reasons=(R_SEV,)))),
    Scenario("H07", "Spoofing: six large orders pulled while $60k fills on the other side", "high_risk",
             lambda: P.spoof_orders("P1", BTC, PRICE, count=6, notional_each=80_000,
                                    opposite_fills=3, fill_notional=20_000),
             (Expect(SPOOF, ESCALATE, variant="with_opposite_fills", recommended=(FREEZE,),
                     reasons=(R_SEV, R_EXP)),)),
    Scenario("H08", "Spoofing with a single small opposite-side fill", "high_risk",
             lambda: P.spoof_orders("P1", BTC, PRICE, count=4, notional_each=80_000,
                                    opposite_fills=1, fill_notional=5_000),
             (Expect(SPOOF, ESCALATE, variant="with_opposite_fills", recommended=(RESTRICT,), reasons=(R_SEV,)),)),
    Scenario("H09", "Structuring: three deposits just under $10,000", "high_risk",
             lambda: P.structuring("R2", count=3),
             (Expect(FUNDS, ESCALATE, variant="structuring", recommended=(RESTRICT,), reasons=(R_SEV, R_HUMAN)),)),
    Scenario("H10", "API flood at 30x the limit: contain first, then ask a human", "high_risk",
             lambda: P.api_burst("R1", total_requests=3_000),
             (Expect(API, ESCALATE, recommended=(RESTRICT,), reasons=(R_SEV,), interim=LIMIT),)),
    Scenario("H11", "Large pass-through: $60k in and straight out to a new destination", "high_risk",
             lambda: P.pass_through("R2", amount=60_000),
             (Expect(FUNDS, ESCALATE, variant="pass_through", recommended=(RESTRICT,), reasons=(R_SEV, R_EXP)),)),
    Scenario("H12", "Small pass-through on a three-day-old, basic-KYC account", "high_risk",
             lambda: P.pass_through("R4", amount=2_500),
             (Expect(FUNDS, ESCALATE, variant="pass_through", recommended=(RESTRICT,), reasons=(R_SEV,)),)),
    Scenario("H13", "Ambiguous spoofing: four fast cancels, no fills (low confidence)", "high_risk",
             ambiguous_spoof,
             (Expect(SPOOF, ESCALATE, variant="no_fills", recommended=(WARN,), reasons=(R_CONF,)),)),
    Scenario("H14", "Unrelated institutional desks trade $60k back and forth (possible collusion)", "high_risk",
             collusive_pair(),
             (Expect(WASH, ESCALATE, variant="unlinked_pair", recommended=(WARN,), reasons=(R_CONF, R_EXP)),)),
    Scenario("H15", "Medium severity but $120k exposure: over the autonomous limit", "high_risk",
             lambda: P.leverage_jump("P2", BTC, PRICE, baseline=15, leverage=45, notional=120_000),
             (Expect(LEV, ESCALATE, variant="spike_within_cap", recommended=(WARN,), reasons=(R_EXP,)),)),
    Scenario("H16", "Repeat offender: a routine wash alert after two human-confirmed cases", "high_risk",
             wash_linked_small,
             (Expect(WASH, ESCALATE, recommended=(RESTRICT,), reasons=(R_SEV,)),),
             priors=((wash_ring_large, "approve"), (wash_linked_64k, "approve"))),

    # ------------------------------------------------- learning from human decisions
    Scenario("L01", "After two human dismissals, the same pattern is cleared autonomously", "learning",
             collusive_pair(),
             (Expect(WASH, AUTO, actions=(CLEAR,), learned="dismissal"),),
             priors=((collusive_pair(), "dismiss"), (collusive_pair(), "dismiss"))),
    Scenario("L02", "A single dismissal is not enough to act alone", "learning",
             collusive_pair(),
             (Expect(WASH, ESCALATE, reasons=(R_CONF,)),),
             priors=((collusive_pair(), "dismiss"),)),
    Scenario("L03", "A past human freeze forces escalation with a freeze recommendation", "learning",
             ambiguous_spoof,
             (Expect(SPOOF, ESCALATE, recommended=(FREEZE,), reasons=(R_PRECEDENT,), learned="escalation"),),
             priors=((ambiguous_spoof, "freeze"),)),
    Scenario("L04", "Learned dismissals do not stretch to 3x the exposure", "learning",
             collusive_pair(notional_per_leg=16_700),
             (Expect(WASH, ESCALATE, reasons=(R_EXP,)),),
             priors=((collusive_pair(), "dismiss"), (collusive_pair(), "dismiss"))),
    Scenario("L05", "Learned dismissals do not transfer to a different counterparty", "learning",
             collusive_pair(counterparty="M3"),
             (Expect(WASH, ESCALATE, reasons=(R_CONF,)),),
             priors=((collusive_pair(), "dismiss"), (collusive_pair(), "dismiss"))),
    Scenario("L06", "High-severity cases are never auto-cleared, whatever humans dismissed before", "learning",
             wash_linked_64k,
             (Expect(WASH, ESCALATE, reasons=(R_SEV,)),),
             priors=((wash_linked_64k, "dismiss"), (wash_linked_64k, "dismiss"))),
]

assert len(SCENARIOS) == 50, f"expected 50 scenarios, found {len(SCENARIOS)}"
assert len({s.id for s in SCENARIOS}) == 50, "scenario ids must be unique"
