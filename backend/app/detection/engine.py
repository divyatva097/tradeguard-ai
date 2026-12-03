"""Stateful anomaly detectors over the account-activity stream.

Design rules (see specs/02-detection-rules.md):
  * Pure Python, standard library only, no I/O. The same engine runs in
    production, in unit tests and in the eval harness.
  * Time comes from the event (`event["ts"]`), never from the wall clock, so a
    replayed scenario behaves exactly like the live stream.
  * Detectors only state facts (evidence + exposure). They never score risk and
    never decide what to do: that is the agent's job.
  * Bursts are debounced: a pattern that keeps growing (more round trips, more
    requests) is emitted once, with its final magnitude, after it goes quiet.
"""
from __future__ import annotations

import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from statistics import median
from typing import Any

from app.domain import AlertType
from app.geo import distance_km

Event = dict[str, Any]
Alert = dict[str, Any]


@dataclass(frozen=True)
class Thresholds:
    # wash trading
    wash_window_s: float = 120.0
    wash_min_round_trips_linked: int = 2
    wash_min_round_trips_unlinked: int = 5
    wash_qty_tolerance: float = 0.10
    # leverage
    lev_min_history: int = 5
    lev_spike_ratio: float = 2.5
    lev_spike_min: float = 10.0
    tier_leverage_cap: dict[str, float] = field(
        default_factory=lambda: {"retail": 20.0, "pro": 50.0, "institutional": 100.0}
    )
    # geo velocity
    geo_window_s: float = 21_600.0  # compare logins up to 6 hours apart
    geo_speed_kmh: float = 1000.0
    geo_min_distance_km: float = 500.0
    geo_withdrawal_followup_s: float = 900.0
    # api abuse
    api_window_s: float = 10.0
    api_tier_limit: dict[str, int] = field(
        default_factory=lambda: {"retail": 100, "pro": 600, "institutional": 2000}
    )
    api_trigger_ratio: float = 1.5
    # spoofing
    spoof_window_s: float = 30.0
    spoof_max_lifetime_s: float = 2.0
    spoof_min_orders: int = 4
    spoof_min_notional: float = 25_000.0
    spoof_cancel_ratio: float = 0.8
    # fund movement
    fund_window_s: float = 1800.0
    fund_passthrough_ratio: float = 0.8
    fund_max_traded_ratio: float = 0.10
    fund_min_amount: float = 1_000.0
    structuring_low: float = 8_000.0
    structuring_high: float = 9_999.99
    structuring_min_count: int = 3
    structuring_window_s: float = 3600.0
    # alert hygiene
    settle_s: float = 2.0  # quiet time before a growing burst is emitted
    max_hold_s: float = 8.0  # never hold a pending alert longer than this
    cooldown_s: float = 90.0  # suppress repeats of the same pattern
    realert_growth: float = 4.0  # ...unless it grew by this factor
    stress_window_s: float = 180.0


def _prune(dq: deque, cutoff: float) -> None:
    while dq and dq[0][0] < cutoff:
        dq.popleft()


class DetectionEngine:
    """Feed events with `process()`; get back zero or more alerts."""

    def __init__(
        self,
        accounts: dict[str, dict],
        thresholds: Thresholds | None = None,
        restricted_countries: list[str] | tuple[str, ...] | set[str] = (),
    ) -> None:
        self.accounts = accounts  # live reference: the simulator may add accounts
        self.t = thresholds or Thresholds()
        self.restricted = {c.upper() for c in restricted_countries}
        self._trades: dict[str, deque] = defaultdict(deque)
        self._pair_trades: dict[tuple, deque] = defaultdict(deque)
        self._leverage: dict[str, deque] = defaultdict(lambda: deque(maxlen=20))
        self._logins: dict[str, deque] = defaultdict(deque)
        self._seen_devices: dict[str, set] = defaultdict(set)
        self._geo_flags: dict[str, dict] = {}
        self._api: dict[str, deque] = defaultdict(deque)
        self._open_orders: dict[str, dict] = defaultdict(dict)
        self._order_log: dict[str, deque] = defaultdict(deque)
        self._spoof_cancels: dict[str, deque] = defaultdict(deque)
        self._funds: dict[str, deque] = defaultdict(deque)
        self._pending: dict[tuple, dict] = {}
        self._cooldowns: dict[tuple, tuple[float, float]] = {}
        self._stress_until = 0.0
        self._handlers = {
            "trade": self._on_trade,
            "order": self._on_order,
            "cancel": self._on_cancel,
            "login": self._on_login,
            "deposit": self._on_deposit,
            "withdrawal": self._on_withdrawal,
            "api_usage": self._on_api,
            "market_shock": self._on_market_shock,
        }

    # ------------------------------------------------------------------ API
    def process(self, event: Event) -> list[Alert]:
        handler = self._handlers.get(event.get("kind", ""))
        if handler is not None:
            handler(event)
        return self.flush(float(event.get("ts", 0.0)))

    def flush(self, now: float) -> list[Alert]:
        """Emit pending alerts whose burst has settled as of `now`."""
        ready: list[Alert] = []
        for key, pending in list(self._pending.items()):
            quiet = now - pending["updated"] >= pending["settle"]
            too_long = now - pending["first"] >= self.t.max_hold_s
            if quiet or too_long:
                del self._pending[key]
                self._cooldowns[key] = (pending["updated"], pending["magnitude"])
                ready.append(pending["alert"])
        return ready

    # -------------------------------------------------------------- helpers
    def _profile(self, account_id: str) -> dict:
        return self.accounts.get(account_id, {}).get("profile", {})

    def _tier(self, account_id: str) -> str:
        return self.accounts.get(account_id, {}).get("tier", "retail")

    def _link(self, a: str, b: str) -> tuple[bool, str | None]:
        if a == b:
            return True, "self_trade"
        acc_a, acc_b = self.accounts.get(a, {}), self.accounts.get(b, {})
        if acc_a.get("owner_id") and acc_a.get("owner_id") == acc_b.get("owner_id"):
            return True, "same_beneficial_owner"
        dev_a = set(acc_a.get("profile", {}).get("device_ids", []))
        dev_b = set(acc_b.get("profile", {}).get("device_ids", []))
        if dev_a & dev_b:
            return True, "shared_device"
        return False, None

    def _raise(
        self,
        *,
        key: tuple,
        alert_type: AlertType,
        variant: str,
        account_id: str,
        ts: float,
        magnitude: float,
        exposure: float,
        evidence: dict,
        summary: str,
        event_ids: list[str],
        settle: float | None = None,
    ) -> None:
        magnitude = max(float(magnitude), 1.0)
        cooled = self._cooldowns.get(key)
        if cooled and ts - cooled[0] < self.t.cooldown_s and magnitude < cooled[1] * self.t.realert_growth:
            return
        pending = self._pending.get(key)
        alert: Alert = {
            "id": pending["alert"]["id"] if pending else "ALR-" + uuid.uuid4().hex[:12].upper(),
            "type": str(alert_type),
            "variant": variant,
            "account_id": account_id,
            "detected_at": ts,
            "exposure_usd": round(float(exposure), 2),
            "evidence": evidence,
            "summary": summary,
            "event_ids": event_ids[-12:],
        }
        if pending is None:
            self._pending[key] = {
                "first": ts,
                "updated": ts,
                "settle": self.t.settle_s if settle is None else settle,
                "magnitude": magnitude,
                "alert": alert,
            }
        else:
            pending["updated"] = ts
            if magnitude >= pending["magnitude"]:
                pending["magnitude"] = magnitude
                pending["alert"] = alert

    # --------------------------------------------------------------- trades
    def _on_trade(self, e: Event) -> None:
        acct, ts = e["account_id"], float(e["ts"])
        trades = self._trades[acct]
        trades.append((ts, e.get("symbol"), e.get("side"), float(e.get("notional", 0.0))))
        _prune(trades, ts - max(self.t.fund_window_s, self.t.spoof_window_s, self.t.wash_window_s))
        counterparty = e.get("counterparty_id")
        if counterparty and counterparty != "MKT":
            self._check_wash(e, counterparty)
        if e.get("leverage"):
            self._check_leverage(e)
        if self._spoof_cancels.get(acct):
            self._eval_spoof(acct, ts, e.get("id", ""))

    def _check_wash(self, e: Event, counterparty: str) -> None:
        acct, ts, symbol = e["account_id"], float(e["ts"]), e.get("symbol", "")
        first, second = sorted((acct, counterparty))
        key = (first, second, symbol)
        buyer = acct if e.get("side") == "buy" else counterparty
        direction = 1 if buyer == first else -1
        legs = self._pair_trades[key]
        legs.append((ts, direction, float(e.get("qty", 0.0)), float(e.get("notional", 0.0)), e.get("id", "")))
        _prune(legs, ts - self.t.wash_window_s)

        linked, link_reason = self._link(acct, counterparty)
        if acct == counterparty:
            round_trips = len(legs)
            wash_volume = sum(leg[3] for leg in legs)
        else:
            round_trips, wash_volume = self._match_round_trips(legs)
        needed = self.t.wash_min_round_trips_linked if linked else self.t.wash_min_round_trips_unlinked
        if round_trips < needed:
            return
        variant = link_reason if linked else "unlinked_pair"
        self._raise(
            key=("wash",) + key,
            alert_type=AlertType.WASH_TRADING,
            variant=variant or "unlinked_pair",
            account_id=acct,
            ts=ts,
            magnitude=wash_volume,
            exposure=wash_volume,
            evidence={
                "symbol": symbol,
                "counterparty_id": counterparty,
                "linked": linked,
                "link_reason": link_reason,
                "round_trips": round_trips,
                "wash_volume_usd": round(wash_volume, 2),
                "window_s": self.t.wash_window_s,
            },
            summary=(
                f"{round_trips} round-trip trades in {symbol} between {acct} and {counterparty} "
                f"(${wash_volume:,.0f}) with no change in net position"
            ),
            event_ids=[leg[4] for leg in legs],
        )

    def _match_round_trips(self, legs: deque) -> tuple[int, float]:
        buys = [leg for leg in legs if leg[1] == 1]
        sells = [leg for leg in legs if leg[1] == -1]
        used: set[int] = set()
        count, volume = 0, 0.0
        for buy in buys:
            for idx, sell in enumerate(sells):
                if idx in used:
                    continue
                biggest = max(buy[2], sell[2], 1e-12)
                if abs(buy[2] - sell[2]) / biggest <= self.t.wash_qty_tolerance:
                    used.add(idx)
                    count += 1
                    volume += buy[3] + sell[3]
                    break
        return count, volume

    def _check_leverage(self, e: Event) -> None:
        acct, ts = e["account_id"], float(e["ts"])
        leverage = float(e["leverage"])
        history = self._leverage[acct]
        baseline = median(history) if len(history) >= self.t.lev_min_history else None
        history.append(leverage)
        cap = self.t.tier_leverage_cap.get(self._tier(acct), 20.0)
        over_cap = leverage > cap
        ratio = leverage / baseline if baseline else None
        spike = ratio is not None and ratio >= self.t.lev_spike_ratio and leverage >= self.t.lev_spike_min
        if not (spike or over_cap):
            return
        notional = float(e.get("notional", 0.0))
        self._raise(
            key=("leverage", acct),
            alert_type=AlertType.LEVERAGE_SPIKE,
            variant="over_tier_cap" if over_cap else "spike_within_cap",
            account_id=acct,
            ts=ts,
            magnitude=notional,
            exposure=notional,
            evidence={
                "symbol": e.get("symbol"),
                "leverage": leverage,
                "baseline_leverage": round(baseline, 2) if baseline else None,
                "ratio_to_baseline": round(ratio, 2) if ratio else None,
                "tier": self._tier(acct),
                "tier_cap": cap,
                "over_cap": over_cap,
                "position_notional_usd": round(notional, 2),
                "market_stress": ts < self._stress_until,
            },
            summary=(
                f"{acct} opened a ${notional:,.0f} position at {leverage:g}x leverage"
                + (f" ({ratio:.1f}x its baseline)" if ratio else "")
                + (f", above the {cap:g}x tier cap" if over_cap else "")
            ),
            event_ids=[e.get("id", "")],
            settle=0.0,
        )

    # ------------------------------------------------------------ spoofing
    def _on_order(self, e: Event) -> None:
        acct, ts = e["account_id"], float(e["ts"])
        book = self._open_orders[acct]
        book[e.get("order_id", e.get("id", ""))] = (ts, e.get("side"), float(e.get("notional", 0.0)), e.get("symbol"))
        if len(book) > 200:
            book.pop(next(iter(book)))
        log = self._order_log[acct]
        log.append((ts, "order"))
        _prune(log, ts - self.t.spoof_window_s)

    def _on_cancel(self, e: Event) -> None:
        acct, ts = e["account_id"], float(e["ts"])
        placed = self._open_orders[acct].pop(e.get("order_id", ""), None)
        log = self._order_log[acct]
        log.append((ts, "cancel"))
        _prune(log, ts - self.t.spoof_window_s)
        if placed is not None:
            lifetime = ts - placed[0]
            floor = max(self.t.spoof_min_notional, 3.0 * float(self._profile(acct).get("typical_notional", 0.0)))
            if lifetime <= self.t.spoof_max_lifetime_s and placed[2] >= floor:
                self._spoof_cancels[acct].append(
                    (ts, placed[1], placed[2], lifetime, e.get("id", ""), placed[0], placed[3])
                )
        self._eval_spoof(acct, ts, e.get("id", ""))

    def _eval_spoof(self, acct: str, ts: float, event_id: str) -> None:
        cancels = self._spoof_cancels[acct]
        _prune(cancels, ts - self.t.spoof_window_s)
        if len(cancels) < self.t.spoof_min_orders:
            return
        log = self._order_log[acct]
        orders = sum(1 for item in log if item[1] == "order")
        cancelled = sum(1 for item in log if item[1] == "cancel")
        cancel_ratio = cancelled / max(orders, 1)
        if cancel_ratio < self.t.spoof_cancel_ratio:
            return
        buy_side = sum(1 for c in cancels if c[1] == "buy")
        dominant = "buy" if buy_side >= len(cancels) - buy_side else "sell"
        opposite = "sell" if dominant == "buy" else "buy"
        # Only fills in the same symbol, on the other side, while the large orders were resting.
        resting_from = min(c[5] for c in cancels)
        resting_to = cancels[-1][0] + 1.0
        symbols = {c[6] for c in cancels}
        fills = [
            t[3]
            for t in self._trades[acct]
            if resting_from <= t[0] <= resting_to and t[2] == opposite and t[1] in symbols
        ]
        cancelled_notional = sum(c[2] for c in cancels)
        fill_notional = sum(fills)
        self._raise(
            key=("spoof", acct),
            alert_type=AlertType.SPOOFING,
            variant="with_opposite_fills" if fills else "no_fills",
            account_id=acct,
            ts=ts,
            magnitude=cancelled_notional + fill_notional,
            exposure=fill_notional,
            evidence={
                "spoof_orders": len(cancels),
                "cancelled_notional_usd": round(cancelled_notional, 2),
                "avg_order_lifetime_ms": round(1000 * sum(c[3] for c in cancels) / len(cancels)),
                "cancel_ratio": round(min(cancel_ratio, 1.0), 2),
                "dominant_side": dominant,
                "opposite_side_fills": len(fills),
                "opposite_fill_notional_usd": round(fill_notional, 2),
                "window_s": self.t.spoof_window_s,
            },
            summary=(
                f"{acct} placed and cancelled {len(cancels)} large {dominant} orders within "
                f"{self.t.spoof_max_lifetime_s:g}s each (${cancelled_notional:,.0f})"
                + (f" while filling ${fill_notional:,.0f} on the {opposite} side" if fills else "")
            ),
            event_ids=[c[4] for c in cancels] + [event_id],
        )

    # ----------------------------------------------------------------- geo
    def _on_login(self, e: Event) -> None:
        acct, ts = e["account_id"], float(e["ts"])
        country = (e.get("country") or "").upper()
        device = e.get("device_id", "")
        known = set(self._profile(acct).get("device_ids", [])) | self._seen_devices[acct]
        new_device = bool(device) and device not in known
        logins = self._logins[acct]
        _prune(logins, ts - self.t.geo_window_s)

        if country in self.restricted:
            self._raise(
                key=("geo-restricted", acct),
                alert_type=AlertType.GEO_VELOCITY,
                variant="restricted_jurisdiction",
                account_id=acct,
                ts=ts,
                magnitude=1.0,
                exposure=0.0,
                evidence={
                    "country": country,
                    "restricted": True,
                    "new_device": new_device,
                    "device_id": device,
                    "ip": e.get("ip"),
                    "home_country": self.accounts.get(acct, {}).get("home_country"),
                },
                summary=f"{acct} logged in from restricted jurisdiction {country}",
                event_ids=[e.get("id", "")],
                settle=0.0,
            )
        else:
            previous = next((item for item in reversed(logins) if item[1] != country), None)
            if previous is not None:
                km = distance_km(previous[1], country)
                hours = max(ts - previous[0], 1.0) / 3600.0
                speed = km / hours
                if km >= self.t.geo_min_distance_km and speed >= self.t.geo_speed_kmh:
                    countries = {item[1] for item in logins} | {country}
                    same_device = bool(device) and device == previous[2]
                    self._geo_flags[acct] = {"ts": ts, "new_device": new_device, "from": previous[1], "to": country}
                    self._raise(
                        key=("geo-travel", acct),
                        alert_type=AlertType.GEO_VELOCITY,
                        variant="impossible_travel",
                        account_id=acct,
                        ts=ts,
                        magnitude=1.0,
                        exposure=0.0,
                        evidence={
                            "from_country": previous[1],
                            "to_country": country,
                            "minutes_apart": round((ts - previous[0]) / 60.0, 1),
                            "distance_km": round(km),
                            "implied_speed_kmh": round(speed),
                            "same_device": same_device,
                            "new_device": new_device,
                            "countries_in_window": len(countries),
                            "restricted": False,
                            "ip": e.get("ip"),
                        },
                        summary=(
                            f"{acct} logged in from {previous[1]} then {country} "
                            f"{(ts - previous[0]) / 60.0:.0f} min apart ({km:,.0f} km)"
                            + (" on a new device" if new_device else "")
                        ),
                        event_ids=[e.get("id", "")],
                        settle=0.0,
                    )
        logins.append((ts, country, device))
        if device:
            self._seen_devices[acct].add(device)

    # --------------------------------------------------------------- funds
    def _on_deposit(self, e: Event) -> None:
        acct, ts = e["account_id"], float(e["ts"])
        funds = self._funds[acct]
        funds.append((ts, "deposit", float(e.get("amount", 0.0)), False, e.get("id", "")))
        _prune(funds, ts - max(self.t.fund_window_s, self.t.structuring_window_s))
        band = [
            f
            for f in funds
            if f[1] == "deposit"
            and f[0] >= ts - self.t.structuring_window_s
            and self.t.structuring_low <= f[2] <= self.t.structuring_high
        ]
        if len(band) >= self.t.structuring_min_count:
            total = sum(f[2] for f in band)
            self._raise(
                key=("structuring", acct),
                alert_type=AlertType.RAPID_FUND_MOVEMENT,
                variant="structuring",
                account_id=acct,
                ts=ts,
                magnitude=total,
                exposure=total,
                evidence={
                    "deposits_in_band": len(band),
                    "band_usd": [self.t.structuring_low, self.t.structuring_high],
                    "total_usd": round(total, 2),
                    "window_min": round(self.t.structuring_window_s / 60),
                    "method": e.get("method"),
                },
                summary=(
                    f"{acct} made {len(band)} deposits just under $10,000 "
                    f"(${total:,.0f} total) inside {self.t.structuring_window_s / 60:.0f} minutes"
                ),
                event_ids=[f[4] for f in band],
            )

    def _on_withdrawal(self, e: Event) -> None:
        acct, ts = e["account_id"], float(e["ts"])
        amount = float(e.get("amount", 0.0))
        destination_new = bool(e.get("destination_new"))

        flag = self._geo_flags.get(acct)
        # Takeover signature: new device, impossible travel, then money leaving to a new destination.
        if (
            flag
            and flag["new_device"]
            and destination_new
            and ts - flag["ts"] <= self.t.geo_withdrawal_followup_s
        ):
            del self._geo_flags[acct]
            self._raise(
                key=("geo-takeover", acct),
                alert_type=AlertType.GEO_VELOCITY,
                variant="takeover_withdrawal",
                account_id=acct,
                ts=ts,
                magnitude=amount,
                exposure=amount,
                evidence={
                    "from_country": flag["from"],
                    "to_country": flag["to"],
                    "new_device": True,
                    "minutes_after_login": round((ts - flag["ts"]) / 60.0, 1),
                    "withdrawal_usd": round(amount, 2),
                    "destination_new": True,
                    "restricted": False,
                },
                summary=(
                    f"{acct} requested a ${amount:,.0f} withdrawal to a new destination "
                    f"{(ts - flag['ts']) / 60.0:.0f} min after an impossible-travel login on a new device"
                ),
                event_ids=[e.get("id", "")],
                settle=0.0,
            )

        funds = self._funds[acct]
        funds.append((ts, "withdrawal", amount, destination_new, e.get("id", "")))
        _prune(funds, ts - max(self.t.fund_window_s, self.t.structuring_window_s))
        # Pass-through: the latest deposit leaves again, (almost) untouched by trading.
        deposits = [f for f in funds if f[1] == "deposit" and f[0] >= ts - self.t.fund_window_s]
        if not deposits:
            return
        last_deposit = deposits[-1]
        deposited = last_deposit[2]
        withdrawn = sum(f[2] for f in funds if f[1] == "withdrawal" and f[0] >= last_deposit[0])
        if deposited < self.t.fund_min_amount or withdrawn < self.t.fund_passthrough_ratio * deposited:
            return
        traded = sum(t[3] for t in self._trades[acct] if t[0] >= last_deposit[0])
        traded_ratio = traded / deposited
        if traded_ratio > self.t.fund_max_traded_ratio:
            return
        moved = min(withdrawn, deposited)
        self._raise(
            key=("passthrough", acct),
            alert_type=AlertType.RAPID_FUND_MOVEMENT,
            variant="pass_through",
            account_id=acct,
            ts=ts,
            magnitude=moved,
            exposure=moved,
            evidence={
                "deposited_usd": round(deposited, 2),
                "withdrawn_usd": round(withdrawn, 2),
                "minutes_between": round((ts - last_deposit[0]) / 60.0, 1),
                "traded_ratio": round(traded_ratio, 3),
                "destination_new": destination_new,
                "method": e.get("method"),
            },
            summary=(
                f"{acct} deposited ${deposited:,.0f} and withdrew ${withdrawn:,.0f} "
                f"{(ts - last_deposit[0]) / 60.0:.0f} min later with almost no trading"
            ),
            event_ids=[last_deposit[4], e.get("id", "")],
            settle=0.0,
        )

    # ----------------------------------------------------------------- api
    def _on_api(self, e: Event) -> None:
        acct, ts = e["account_id"], float(e["ts"])
        usage = self._api[acct]
        usage.append((ts, int(e.get("requests", 0)), e.get("endpoint", "")))
        _prune(usage, ts - self.t.api_window_s)
        total = sum(item[1] for item in usage)
        limit = self.t.api_tier_limit.get(self._tier(acct), 100)
        ratio = total / limit
        if ratio < self.t.api_trigger_ratio:
            return
        by_endpoint: dict[str, int] = defaultdict(int)
        for item in usage:
            by_endpoint[item[2]] += item[1]
        top_endpoint = max(by_endpoint, key=lambda name: by_endpoint[name])
        order_share = sum(v for k, v in by_endpoint.items() if k.startswith("/orders")) / max(total, 1)
        self._raise(
            key=("api", acct),
            alert_type=AlertType.API_ABUSE,
            variant="rate_limit_breach",
            account_id=acct,
            ts=ts,
            magnitude=total,
            exposure=0.0,
            evidence={
                "requests_in_window": total,
                "window_s": self.t.api_window_s,
                "tier": self._tier(acct),
                "tier_limit": limit,
                "ratio_to_limit": round(ratio, 1),
                "top_endpoint": top_endpoint,
                "order_endpoint_share": round(order_share, 2),
            },
            summary=(
                f"{acct} sent {total:,} API requests in {self.t.api_window_s:g}s "
                f"({ratio:.1f}x its {self._tier(acct)} limit), mostly {top_endpoint}"
            ),
            event_ids=[e.get("id", "")],
        )

    # -------------------------------------------------------------- market
    def _on_market_shock(self, e: Event) -> None:
        self._stress_until = float(e.get("ts", 0.0)) + self.t.stress_window_s
