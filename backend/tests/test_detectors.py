from __future__ import annotations

from app.detection.engine import DetectionEngine
from app.geo import distance_km
from app.sim import patterns as P
from tests.conftest import replay

BTC, PRICE = "BTCUSDT", 95_000.0


def test_linked_accounts_need_two_round_trips(engine: DetectionEngine) -> None:
    assert replay(engine, P.wash_trades("L1", "L2", BTC, PRICE, round_trips=1, notional_per_leg=1_000)) == []
    alerts = replay(engine, P.wash_trades("L1", "L2", BTC, PRICE, round_trips=2, notional_per_leg=1_000), start=2e6)
    assert [a["type"] for a in alerts] == ["WASH_TRADING"]
    assert alerts[0]["variant"] == "same_beneficial_owner"
    assert alerts[0]["exposure_usd"] == 4_000


def test_unlinked_accounts_need_five_round_trips(engine: DetectionEngine) -> None:
    assert replay(engine, P.wash_trades("R1", "R2", BTC, PRICE, round_trips=4, notional_per_leg=1_000)) == []
    alerts = replay(engine, P.wash_trades("R1", "R2", BTC, PRICE, round_trips=5, notional_per_leg=1_000), start=2e6)
    assert len(alerts) == 1 and alerts[0]["evidence"]["linked"] is False


def test_burst_is_debounced_into_one_alert_with_final_size(engine: DetectionEngine) -> None:
    timeline = P.wash_trades("L1", "L2", BTC, PRICE, round_trips=3, notional_per_leg=1_000, gap=1.0)
    alerts = replay(engine, timeline)
    assert len(alerts) == 1
    assert alerts[0]["evidence"]["round_trips"] == 3  # not the 2 that first crossed the threshold


def test_cooldown_suppresses_repeats_but_not_fourfold_growth(engine: DetectionEngine) -> None:
    small = P.wash_trades("L1", "L2", BTC, PRICE, round_trips=2, notional_per_leg=1_000)
    assert len(replay(engine, small, start=1_000.0)) == 1
    assert replay(engine, small, start=1_030.0, tag="again") == []  # same size, inside the cooldown
    big = P.wash_trades("L1", "L2", BTC, PRICE, round_trips=4, notional_per_leg=20_000)
    assert len(replay(engine, big, start=1_060.0, tag="big")) == 1  # grew far more than 4x


def test_leverage_spike_and_cap(engine: DetectionEngine) -> None:
    within = replay(engine, P.leverage_jump("R1", BTC, PRICE, baseline=3, leverage=12, notional=8_000))
    assert within[0]["variant"] == "spike_within_cap" and within[0]["evidence"]["ratio_to_baseline"] == 4.0
    over = replay(engine, P.leverage_jump("R3", BTC, PRICE, baseline=10, leverage=24, notional=5_000))
    assert over[0]["variant"] == "over_tier_cap" and over[0]["evidence"]["over_cap"] is True


def test_geo_velocity_variants(engine: DetectionEngine) -> None:
    assert distance_km("DE", "NL") < 500 < distance_km("DE", "SG")
    vpn = replay(engine, P.logins("R1", [(0.0, "DE", "dev-r1"), (120.0, "SG", "dev-r1")]))
    assert vpn[0]["evidence"]["same_device"] is True and vpn[0]["evidence"]["new_device"] is False
    restricted = replay(engine, P.logins("R2", [(0.0, "KP", "dev-r2")]))
    assert restricted[0]["variant"] == "restricted_jurisdiction"


def test_takeover_needs_new_device_and_new_destination(engine: DetectionEngine) -> None:
    known_destination = P.account_takeover(
        "R2", home="US", foreign="JP", known_device="dev-r2", new_device="dev-x", amount=40_000,
        destination_new=False,
    )
    variants = [a["variant"] for a in replay(engine, known_destination)]
    assert "takeover_withdrawal" not in variants
    new_destination = P.account_takeover(
        "R1", home="DE", foreign="BR", known_device="dev-r1", new_device="dev-y", amount=40_000,
    )
    variants = [a["variant"] for a in replay(engine, new_destination)]
    assert variants == ["impossible_travel", "takeover_withdrawal"]


def test_api_abuse_scales_with_tier(engine: DetectionEngine) -> None:
    assert replay(engine, P.api_burst("P1", total_requests=600)) == []  # exactly the pro limit
    alerts = replay(engine, P.api_burst("R1", total_requests=600))  # 6x the retail limit
    assert alerts[0]["evidence"]["ratio_to_limit"] == 6.0


def test_spoofing_requires_fast_large_cancels(engine: DetectionEngine) -> None:
    assert replay(engine, P.spoof_orders("P1", BTC, PRICE, count=6, notional_each=80_000, lifetime=30.0)) == []
    assert replay(engine, P.spoof_orders("P1", BTC, PRICE, count=6, notional_each=500), start=2e6) == []
    alerts = replay(
        engine,
        P.spoof_orders("P2", BTC, PRICE, count=5, notional_each=120_000, opposite_fills=2, fill_notional=10_000),
        start=3e6,
    )
    assert alerts[0]["variant"] == "with_opposite_fills" and alerts[0]["exposure_usd"] == 20_000


def test_pass_through_ignores_accounts_that_trade(engine: DetectionEngine) -> None:
    quiet = replay(engine, P.pass_through("R2", amount=2_500))
    assert quiet[0]["variant"] == "pass_through" and quiet[0]["evidence"]["traded_ratio"] == 0
    active = P.merge(
        [(0.0, P.deposit("R1", 4_000))],
        [(60.0, P.trade("R1", BTC, "buy", 2_000, PRICE))],
        [(600.0, P.withdrawal("R1", 3_800, destination_new=True))],
    )
    assert replay(engine, active, start=2e6) == []


def test_structuring_needs_three_deposits_in_band(engine: DetectionEngine) -> None:
    assert replay(engine, P.structuring("R2", count=2)) == []
    alerts = replay(engine, P.structuring("R1", count=3), start=2e6)
    assert alerts[0]["variant"] == "structuring" and alerts[0]["evidence"]["deposits_in_band"] == 3
