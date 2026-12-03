"""Event builders for benign activity and for every anomaly pattern.

Each builder returns a list of `(seconds_from_start, event)` pairs with no ids or
timestamps. The live simulator and the eval harness stamp and replay the same
patterns, so what is tested offline is exactly what runs in production.
"""
from __future__ import annotations

import random
from typing import Any

Event = dict[str, Any]
Timeline = list[tuple[float, Event]]


# ---------------------------------------------------------------- primitives
def trade(
    account_id: str,
    symbol: str,
    side: str,
    notional: float,
    price: float,
    *,
    leverage: float | None = None,
    counterparty_id: str = "MKT",
) -> Event:
    event: Event = {
        "kind": "trade",
        "account_id": account_id,
        "symbol": symbol,
        "side": side,
        "price": round(price, 2),
        "qty": round(notional / max(price, 1e-9), 6),
        "notional": round(notional, 2),
        "counterparty_id": counterparty_id,
    }
    if leverage is not None:
        event["leverage"] = leverage
    return event


def order(account_id: str, symbol: str, side: str, notional: float, order_id: str) -> Event:
    return {"kind": "order", "account_id": account_id, "symbol": symbol, "side": side,
            "notional": round(notional, 2), "order_id": order_id}


def cancel(account_id: str, symbol: str, order_id: str) -> Event:
    return {"kind": "cancel", "account_id": account_id, "symbol": symbol, "order_id": order_id}


def login(account_id: str, country: str, device_id: str, ip: str | None = None) -> Event:
    return {"kind": "login", "account_id": account_id, "country": country, "device_id": device_id,
            "ip": ip or "203.0.113.%d" % (sum(map(ord, country + device_id)) % 250 + 1)}


def deposit(account_id: str, amount: float, method: str = "bank") -> Event:
    return {"kind": "deposit", "account_id": account_id, "amount": round(amount, 2), "method": method}


def withdrawal(account_id: str, amount: float, *, destination_new: bool = False, method: str = "crypto") -> Event:
    return {"kind": "withdrawal", "account_id": account_id, "amount": round(amount, 2),
            "destination_new": destination_new, "method": method}


def api_usage(account_id: str, requests: int, endpoint: str = "/orders") -> Event:
    return {"kind": "api_usage", "account_id": account_id, "requests": int(requests), "endpoint": endpoint}


def market_shock(symbol: str, pct: float) -> Event:
    return {"kind": "market_shock", "account_id": "MARKET", "symbol": symbol, "pct": pct}


def shift(timeline: Timeline, offset: float) -> Timeline:
    return [(t + offset, event) for t, event in timeline]


def merge(*timelines: Timeline) -> Timeline:
    merged: Timeline = [item for timeline in timelines for item in timeline]
    merged.sort(key=lambda item: item[0])
    return merged


# ------------------------------------------------------------------ patterns
def wash_trades(
    a: str, b: str, symbol: str, price: float, *, round_trips: int, notional_per_leg: float, gap: float = 2.0
) -> Timeline:
    """`a` buys from `b`, then sells the same quantity back. Repeat. `a == b` is a self-trade."""
    timeline: Timeline = []
    for i in range(round_trips):
        start = i * gap
        timeline.append((start, trade(a, symbol, "buy", notional_per_leg, price, counterparty_id=b)))
        if a != b:
            timeline.append((start + gap / 2, trade(a, symbol, "sell", notional_per_leg, price, counterparty_id=b)))
    return timeline


def baseline_trades(
    account_id: str, symbol: str, price: float, *, count: int, leverage: float, notional: float, gap: float = 30.0
) -> Timeline:
    """Ordinary leveraged trades that establish an account's baseline."""
    return [
        (i * gap, trade(account_id, symbol, "buy" if i % 2 == 0 else "sell", notional, price, leverage=leverage))
        for i in range(count)
    ]


def leverage_jump(
    account_id: str, symbol: str, price: float, *, baseline: float, leverage: float, notional: float,
    baseline_notional: float | None = None,
) -> Timeline:
    history = baseline_trades(
        account_id, symbol, price, count=6, leverage=baseline, notional=baseline_notional or max(notional / 6, 200.0)
    )
    jump_at = history[-1][0] + 30.0
    return history + [(jump_at, trade(account_id, symbol, "buy", notional, price, leverage=leverage))]


def logins(account_id: str, steps: list[tuple[float, str, str]]) -> Timeline:
    """steps: (seconds_from_start, country, device_id)."""
    return [(t, login(account_id, country, device)) for t, country, device in steps]


def api_burst(account_id: str, *, total_requests: int, seconds: int = 5, endpoint: str = "/orders") -> Timeline:
    per_second = max(1, total_requests // seconds)
    return [(float(i), api_usage(account_id, per_second, endpoint)) for i in range(seconds)]


def spoof_orders(
    account_id: str, symbol: str, price: float, *, count: int, notional_each: float, side: str = "buy",
    lifetime: float = 0.6, opposite_fills: int = 0, fill_notional: float = 0.0, tag: str = "o",
) -> Timeline:
    """Large orders cancelled almost immediately, optionally with fills on the other side."""
    timeline: Timeline = []
    opposite = "sell" if side == "buy" else "buy"
    for i in range(count):
        start = i * 1.5
        order_id = f"{tag}-{account_id}-{i}"
        timeline.append((start, order(account_id, symbol, side, notional_each, order_id)))
        if i < opposite_fills:
            timeline.append((start + lifetime / 2, trade(account_id, symbol, opposite, fill_notional, price)))
        timeline.append((start + lifetime, cancel(account_id, symbol, order_id)))
    return timeline


def pass_through(
    account_id: str, *, amount: float, withdraw_ratio: float = 0.95, minutes: float = 6.0,
    destination_new: bool = True,
) -> Timeline:
    return [
        (0.0, deposit(account_id, amount)),
        (minutes * 60.0, withdrawal(account_id, amount * withdraw_ratio, destination_new=destination_new)),
    ]


def structuring(account_id: str, *, count: int, gap_minutes: float = 8.0, rng: random.Random | None = None) -> Timeline:
    rng = rng or random.Random(count)
    return [(i * gap_minutes * 60.0, deposit(account_id, rng.uniform(9000, 9900))) for i in range(count)]


def account_takeover(
    account_id: str, *, home: str, foreign: str, known_device: str, new_device: str, amount: float,
    destination_new: bool = True,
) -> Timeline:
    return [
        (0.0, login(account_id, home, known_device)),
        (240.0, login(account_id, foreign, new_device)),
        (420.0, withdrawal(account_id, amount, destination_new=destination_new)),
    ]
