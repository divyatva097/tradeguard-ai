"""Ingestion service: market feed + mock trader activity + detectors.

It produces a continuous stream of ordinary account activity, injects anomaly
patterns at a controlled cadence (roughly 80% routine, 20% high-risk), runs the
detectors over everything, and puts alerts on the agent's work queue.

Free-tier friendliness:
  * Idle mode. With no dashboard open the stream slows down, the market socket
    disconnects and only routine anomalies are injected, so nothing floods Slack
    overnight. Opening the dashboard (or pressing a chaos button) wakes it up.
  * Reviewer back-pressure. High-risk patterns pause while the human review
    queue is full.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Any, Callable

from app.detection.engine import DetectionEngine
from app.domain import ALERT_QUEUE, CONTROL_CHANNEL, EVENTS_CHANNEL
from app.geo import COUNTRY_CENTROIDS, distance_km
from app.sim import patterns as P
from app.sim.accounts import generate_accounts, linked_groups, make_account
from app.sim.market import MarketFeed, PriceBook

log = logging.getLogger("tradeguard.sim")

AUTO, ESCALATE = "auto", "escalate"
CHAOS_SCENARIOS = {
    "market_manipulation": "Market manipulation: wash-trading ring, spoofing and an API flood",
    "flash_crash": "Flash crash: 8% price shock, leverage blow-ups and a panic withdrawal",
}
_API_ENDPOINTS = ["/orders", "/orders", "/orders", "/positions", "/market/depth", "/account/balance"]


class Ingestor:
    def __init__(self, settings: Any, store: Any, bus: Any, rng: random.Random | None = None) -> None:
        self.settings = settings
        self.store = store
        self.bus = bus
        self.rng = rng or random.Random()
        self.accounts = generate_accounts(settings.sim_accounts)
        self.active_ids: list[str] = list(self.accounts)
        self.engine = DetectionEngine(self.accounts, restricted_countries=settings.restricted_countries)
        self.book = PriceBook(settings.symbols)
        self.feed = MarketFeed(settings, self.book, self._on_tick, self.is_active)
        self._activity: list[dict] = []
        self._ticks: list[dict] = []
        self._seq = 0
        self._viewers = 0
        self._last_viewer_at = time.time()  # treat boot as "someone is watching"
        self._pending_reviews = 0
        self._next_index = len(self.accounts)
        self._tasks: set[asyncio.Task] = set()
        self.injected: dict[str, int] = {}

    # ----------------------------------------------------------------- state
    def is_active(self) -> bool:
        if not self.settings.idle_mode or self._viewers > 0:
            return True
        return time.time() - self._last_viewer_at < self.settings.idle_after_s

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _on_tick(self, tick: dict) -> None:
        self._ticks.append(tick)
        if len(self._ticks) > 60:
            del self._ticks[:-60]

    # ------------------------------------------------------------------- run
    async def run(self) -> None:
        await self._seed_accounts()
        async with asyncio.TaskGroup() as group:
            group.create_task(self.feed.run())
            group.create_task(self._background_loop())
            group.create_task(self._anomaly_loop())
            group.create_task(self._publish_loop())
            group.create_task(self._control_loop())
            group.create_task(self._pending_loop())

    async def _seed_accounts(self) -> None:
        await self.store.upsert_accounts(list(self.accounts.values()))
        for row in await self.store.list_accounts():
            if row.get("status") in ("frozen", "restricted") and row["id"] in self.active_ids:
                self.active_ids.remove(row["id"])
        await self._replenish()

    async def _replenish(self) -> None:
        """Keep the population constant: retired accounts are replaced by new sign-ups."""
        while len(self.active_ids) < self.settings.sim_accounts:
            groups = [g for g in linked_groups(self.accounts) if sum(1 for a in g if a in self.active_ids) >= 2]
            first = make_account(self._next_index, "retail", self.rng)
            self._next_index += 1
            first["kyc_level"] = 2
            created = [first]
            if len(groups) < 2:  # keep at least two linked groups alive for wash-trading patterns
                second = make_account(self._next_index, "retail", self.rng)
                self._next_index += 1
                second["kyc_level"] = 2
                second["owner_id"] = first["owner_id"]
                second["profile"]["device_ids"].append(first["profile"]["device_ids"][0])
                created.append(second)
            for account in created:
                self.accounts[account["id"]] = account
                self.active_ids.append(account["id"])
            await self.store.upsert_accounts(created)

    async def _emit(self, event: dict) -> None:
        self._seq += 1
        event["id"] = f"evt-{int(time.time() * 1000):x}-{self._seq:x}"
        event["ts"] = time.time()
        alerts = self.engine.process(event)
        if event["kind"] != "market_shock":
            self._activity.append(event)
            if len(self._activity) > 80:
                del self._activity[:-80]
        await self._dispatch(alerts)

    async def _dispatch(self, alerts: list[dict]) -> None:
        for alert in alerts:
            alert["enqueued_at"] = time.time()
            await self.bus.enqueue(ALERT_QUEUE, alert)

    # ----------------------------------------------------------------- loops
    async def _background_loop(self) -> None:
        base = self.settings.sim_event_interval_ms / 1000.0
        while True:
            slow = 1.0 if self.is_active() else 8.0
            await asyncio.sleep(base * slow * self.rng.uniform(0.6, 1.4))
            if not self.settings.sim_enabled or not self.active_ids:
                continue
            try:
                await self._emit(self._benign_event())
                await self._dispatch(self.engine.flush(time.time()))
            except Exception:
                log.exception("background event failed")

    async def _anomaly_loop(self) -> None:
        next_at = time.time() + self.rng.uniform(4, 8)
        was_active = True
        while True:
            await asyncio.sleep(1.0)
            active = self.is_active()
            if active and not was_active:
                next_at = min(next_at, time.time() + self.rng.uniform(2, 5))
            was_active = active
            if time.time() < next_at or not self.settings.sim_enabled:
                continue
            if active:
                low, high = self.settings.sim_anomaly_min_s, self.settings.sim_anomaly_max_s
            else:
                low, high = self.settings.idle_anomaly_min_s, self.settings.idle_anomaly_max_s
            next_at = time.time() + self.rng.uniform(low, high)
            allow_escalations = (
                (active or self.settings.idle_escalations)
                and self._pending_reviews < self.settings.max_pending_reviews
            )
            try:
                self.inject_random(allow_escalations)
            except Exception:
                log.exception("anomaly injection failed")

    async def _publish_loop(self) -> None:
        while True:
            await asyncio.sleep(0.4)
            activity, ticks = self._activity, self._ticks
            self._activity, self._ticks = [], []
            if self._viewers <= 0:
                continue  # nobody is watching: skip the fan-out entirely
            try:
                await self.bus.publish(EVENTS_CHANNEL, {
                    "type": "batch",
                    "ts": time.time(),
                    "activity": activity[-40:],
                    "market": ticks[-12:],
                    "prices": self.book.snapshot(),
                    "feed": self.feed.status,
                    "mode": "live" if self.is_active() else "idle",
                    "shock": self.book.shocked(),
                })
            except Exception:
                log.exception("publish failed")

    async def _control_loop(self) -> None:
        async for message in self.bus.subscribe(CONTROL_CHANNEL):
            try:
                kind = message.get("type")
                if kind == "presence":
                    self._viewers = int(message.get("viewers", 0))
                    if self._viewers > 0:
                        self._last_viewer_at = time.time()
                elif kind == "chaos":
                    self._last_viewer_at = time.time()
                    await self.trigger_chaos(str(message.get("scenario")))
                elif kind == "account_status" and message.get("status") in ("frozen", "restricted"):
                    account_id = message.get("account_id")
                    if account_id in self.active_ids:
                        self.active_ids.remove(account_id)
                        await self._replenish()
            except Exception:
                log.exception("control message failed: %s", message)

    async def _pending_loop(self) -> None:
        while True:
            try:
                self._pending_reviews = await self.store.count_pending()
            except Exception:
                log.exception("could not read the pending review count")
            await asyncio.sleep(15.0)

    # ------------------------------------------------------- benign activity
    def _benign_event(self) -> dict:
        rng = self.rng
        account = self.accounts[rng.choice(self.active_ids)]
        profile = account["profile"]
        symbol = rng.choice(self.settings.symbols)
        price = self.book.price(symbol)
        roll = rng.random()
        if roll < 0.66:
            notional = profile["typical_notional"] * rng.lognormvariate(0, 0.35)
            leverage = max(1, round(profile["typical_leverage"] * rng.choice([0.8, 1.0, 1.0, 1.2])))
            counterparty = "MKT"
            if rng.random() < 0.12:
                other = self.accounts[rng.choice(self.active_ids)]
                if other["id"] != account["id"] and other["owner_id"] != account["owner_id"]:
                    counterparty = other["id"]
            return P.trade(account["id"], symbol, rng.choice(["buy", "sell"]), notional, price,
                           leverage=leverage, counterparty_id=counterparty)
        if roll < 0.78:
            limit = self.engine.t.api_tier_limit.get(account["tier"], 100)
            return P.api_usage(account["id"], max(1, int(limit * rng.uniform(0.02, 0.12))), rng.choice(_API_ENDPOINTS))
        if roll < 0.87:
            return P.login(account["id"], account["home_country"], profile["device_ids"][0])
        if roll < 0.95:
            amount = profile["typical_notional"] * rng.uniform(1.0, 3.0)
            if 8_000 <= amount < 10_000:
                amount = 10_500.0
            return P.deposit(account["id"], amount)
        return P.withdrawal(account["id"], profile["typical_notional"] * rng.uniform(0.05, 0.3))

    # ------------------------------------------------------ account pickers
    def _pick(self, predicate: Callable[[dict], bool]) -> dict | None:
        pool = [self.accounts[i] for i in self.active_ids if predicate(self.accounts[i])]
        return self.rng.choice(pool) if pool else None

    def _linked_ids(self) -> set[str]:
        return {account_id for group in linked_groups(self.accounts) for account_id in group}

    def _clean(self, tier: str | None = None) -> dict | None:
        """An unremarkable account: verified, not new, not part of a linked group."""
        linked = self._linked_ids()
        return self._pick(
            lambda a: a["kyc_level"] >= 2
            and a["profile"]["age_days"] >= 7
            and a["id"] not in linked
            and (tier is None or a["tier"] == tier)
        )

    def _linked_pair(self) -> tuple[str, str] | None:
        groups = [[a for a in g if a in self.active_ids] for g in linked_groups(self.accounts)]
        groups = [g for g in groups if len(g) >= 2]
        if not groups:
            return None
        first, second = self.rng.sample(self.rng.choice(groups), 2)
        return first, second

    def _suspects(self, tier: str) -> list[dict]:
        """A small fixed pool, so the same accounts repeat and learned precedents become visible."""
        linked = self._linked_ids()
        pool = [self.accounts[i] for i in sorted(self.active_ids)
                if self.accounts[i]["tier"] == tier and i not in linked]
        return pool[:4]

    def _far_country(self, home: str) -> str:
        options = [
            c for c in COUNTRY_CENTROIDS
            if c not in self.engine.restricted and distance_km(home, c) >= 1500
        ]
        return self.rng.choice(options)

    def _new_device(self) -> str:
        return "dev-" + "".join(self.rng.choice("0123456789abcdef") for _ in range(8))

    def _symbol_price(self) -> tuple[str, float]:
        symbol = self.rng.choice(self.settings.symbols)
        return symbol, self.book.price(symbol)

    # ------------------------------------------------------ routine patterns
    def _p_api_burst(self) -> P.Timeline | None:
        account = self._clean()
        if not account:
            return None
        limit = self.engine.t.api_tier_limit.get(account["tier"], 100)
        total = int(limit * self.rng.uniform(2.0, 8.0))
        return P.api_burst(account["id"], total_requests=total, endpoint=self.rng.choice(_API_ENDPOINTS))

    def _p_leverage_spike(self) -> P.Timeline | None:
        account = self._pick(
            lambda a: a["tier"] == "retail" and a["kyc_level"] >= 2 and a["profile"]["age_days"] >= 7
            and a["profile"]["typical_leverage"] <= 5
        )
        if not account:
            return None
        baseline = account["profile"]["typical_leverage"]
        leverage = min(18, max(10, round(baseline * 3.5)))
        symbol, price = self._symbol_price()
        return P.leverage_jump(account["id"], symbol, price, baseline=baseline, leverage=leverage,
                               notional=self.rng.uniform(3_000, 30_000),
                               baseline_notional=account["profile"]["typical_notional"])

    def _p_vpn_flip(self) -> P.Timeline | None:
        account = self._clean()
        if not account:
            return None
        device = account["profile"]["device_ids"][0]
        home = account["home_country"]
        return P.logins(account["id"], [(0.0, home, device), (120.0, self._far_country(home), device)])

    def _p_new_device_travel(self) -> P.Timeline | None:
        account = self._clean()
        if not account:
            return None
        home = account["home_country"]
        return P.logins(account["id"], [
            (0.0, home, account["profile"]["device_ids"][0]),
            (180.0, self._far_country(home), self._new_device()),
        ])

    def _p_wash_small(self) -> P.Timeline | None:
        pair = self._linked_pair()
        if not pair:
            return None
        symbol, price = self._symbol_price()
        return P.wash_trades(pair[0], pair[1], symbol, price, round_trips=self.rng.choice([2, 3]),
                             notional_per_leg=self.rng.uniform(600, 1_500))

    def _p_mm_self_match(self) -> P.Timeline | None:
        account = self._pick(lambda a: a["profile"].get("market_maker") and a["profile"].get("stp_enabled"))
        if not account:
            return None
        symbol, price = self._symbol_price()
        return P.wash_trades(account["id"], account["id"], symbol, price, round_trips=2,
                             notional_per_leg=self.rng.uniform(150, 400))

    def _p_passthrough_small(self) -> P.Timeline | None:
        account = self._clean("retail")
        if not account:
            return None
        return P.pass_through(account["id"], amount=self.rng.uniform(1_200, 4_500), minutes=5)

    def _p_over_cap_small(self) -> P.Timeline | None:
        account = self._pick(
            lambda a: a["tier"] == "retail" and a["kyc_level"] >= 2 and a["profile"]["age_days"] >= 7
            and a["profile"]["typical_leverage"] >= 8
        )
        if not account:
            return None
        symbol, price = self._symbol_price()
        return P.leverage_jump(account["id"], symbol, price, baseline=account["profile"]["typical_leverage"],
                               leverage=self.rng.randint(22, 26), notional=self.rng.uniform(2_000, 9_000),
                               baseline_notional=account["profile"]["typical_notional"])

    # ---------------------------------------------------- high-risk patterns
    def _p_wash_ring(self) -> P.Timeline | None:
        pair = self._linked_pair()
        if not pair:
            return None
        symbol, price = self._symbol_price()
        return P.wash_trades(pair[0], pair[1], symbol, price, round_trips=self.rng.randint(6, 9),
                             notional_per_leg=self.rng.uniform(15_000, 35_000), gap=1.0)

    def _p_over_cap_large(self) -> P.Timeline | None:
        account = self._clean("retail")
        if not account:
            return None
        symbol, price = self._symbol_price()
        return P.leverage_jump(account["id"], symbol, price, baseline=account["profile"]["typical_leverage"],
                               leverage=self.rng.randint(35, 45), notional=self.rng.uniform(80_000, 200_000),
                               baseline_notional=account["profile"]["typical_notional"])

    def _p_takeover(self) -> P.Timeline | None:
        account = self._clean()
        if not account:
            return None
        home = account["home_country"]
        return P.account_takeover(
            account["id"], home=home, foreign=self._far_country(home),
            known_device=account["profile"]["device_ids"][0], new_device=self._new_device(),
            amount=self.rng.uniform(8_000, 90_000),
        )

    def _p_restricted_login(self) -> P.Timeline | None:
        account = self._clean()
        if not account or not self.engine.restricted:
            return None
        device = self._new_device() if self.rng.random() < 0.5 else account["profile"]["device_ids"][0]
        return P.logins(account["id"], [(0.0, self.rng.choice(sorted(self.engine.restricted)), device)])

    def _p_spoof_fills(self, side: str = "buy") -> P.Timeline | None:
        account = self._clean("pro")
        if not account:
            return None
        symbol, price = self._symbol_price()
        return P.spoof_orders(
            account["id"], symbol, price, count=self.rng.randint(5, 8), side=side,
            notional_each=max(60_000.0, 4 * account["profile"]["typical_notional"]),
            opposite_fills=self.rng.randint(2, 3), fill_notional=self.rng.uniform(15_000, 30_000),
            tag=f"s{self._seq}",
        )

    def _p_spoof_ambiguous(self) -> P.Timeline | None:
        suspects = self._suspects("pro")
        if not suspects:
            return None
        account = self.rng.choice(suspects[:2])
        symbol, price = self._symbol_price()
        return P.spoof_orders(
            account["id"], symbol, price, count=self.rng.randint(4, 5),
            notional_each=max(40_000.0, 4 * account["profile"]["typical_notional"]), tag=f"a{self._seq}",
        )

    def _p_structuring(self) -> P.Timeline | None:
        account = self._clean("retail")
        if not account:
            return None
        return P.structuring(account["id"], count=self.rng.randint(3, 4), rng=self.rng)

    def _p_collusive_pair(self) -> P.Timeline | None:
        suspects = self._suspects("institutional")
        if len(suspects) < 2:
            return None
        pair = suspects[:2] if len(suspects) < 4 or self.rng.random() < 0.5 else suspects[2:4]
        symbol, price = self._symbol_price()
        return P.wash_trades(pair[0]["id"], pair[1]["id"], symbol, price, round_trips=self.rng.randint(6, 7),
                             notional_per_leg=self.rng.uniform(4_000, 6_500), gap=1.5)

    def _p_api_flood(self) -> P.Timeline | None:
        account = self._clean("retail")
        if not account:
            return None
        limit = self.engine.t.api_tier_limit.get(account["tier"], 100)
        return P.api_burst(account["id"], total_requests=int(limit * self.rng.uniform(22, 40)))

    def catalog(self) -> list[tuple[str, str, int, Callable[[], P.Timeline | None]]]:
        """(name, class, weight, builder). Weights give roughly an 80/20 routine/high-risk mix."""
        return [
            ("api_burst", AUTO, 16, self._p_api_burst),
            ("leverage_spike", AUTO, 14, self._p_leverage_spike),
            ("vpn_country_flip", AUTO, 13, self._p_vpn_flip),
            ("wash_small_linked", AUTO, 10, self._p_wash_small),
            ("new_device_travel", AUTO, 9, self._p_new_device_travel),
            ("mm_self_match", AUTO, 7, self._p_mm_self_match),
            ("passthrough_small", AUTO, 7, self._p_passthrough_small),
            ("leverage_over_cap_small", AUTO, 5, self._p_over_cap_small),
            ("wash_ring_large", ESCALATE, 4, self._p_wash_ring),
            ("leverage_over_cap_large", ESCALATE, 3, self._p_over_cap_large),
            ("account_takeover", ESCALATE, 3, self._p_takeover),
            ("spoofing_with_fills", ESCALATE, 3, self._p_spoof_fills),
            ("restricted_login", ESCALATE, 2, self._p_restricted_login),
            ("spoofing_ambiguous", ESCALATE, 2, self._p_spoof_ambiguous),
            ("structuring", ESCALATE, 2, self._p_structuring),
            ("collusive_pair", ESCALATE, 2, self._p_collusive_pair),
            ("api_flood", ESCALATE, 1, self._p_api_flood),
        ]

    # -------------------------------------------------------------- inject
    def inject_random(self, allow_escalations: bool) -> str | None:
        options = [item for item in self.catalog() if allow_escalations or item[1] == AUTO]
        for _ in range(6):
            name, _klass, _weight, builder = self.rng.choices(options, weights=[o[2] for o in options])[0]
            timeline = builder()
            if timeline:
                self.injected[name] = self.injected.get(name, 0) + 1
                self._spawn(self._play(timeline))
                return name
        return None

    async def _play(self, timeline: P.Timeline, delay: float = 0.0) -> None:
        """Replay a pattern in compressed time (long gaps shrink to a quarter second)."""
        if delay:
            await asyncio.sleep(delay)
        previous = 0.0
        for offset, event in sorted(timeline, key=lambda item: item[0]):
            gap = min(max(offset - previous, 0.0), 0.25)
            previous = offset
            if gap:
                await asyncio.sleep(gap * self.rng.uniform(0.6, 1.0))
            try:
                await self._emit(dict(event))
            except Exception:
                log.exception("pattern event failed")

    async def trigger_chaos(self, scenario: str) -> None:
        if scenario not in CHAOS_SCENARIOS:
            return
        if scenario == "flash_crash":
            symbol = self.settings.symbols[0]
            self.book.shock(symbol, 0.08)
            await self._emit(P.market_shock(symbol, -8.0))
            builders = (
                [lambda: self._p_spoof_fills(side="sell")]
                + [self._p_leverage_spike] * 6
                + [self._p_over_cap_large, self._p_over_cap_large, self._p_takeover]
                + [self._p_api_burst, self._p_api_burst]
            )
        else:
            builders = [
                self._p_wash_ring, self._p_spoof_fills, self._p_api_flood, self._p_api_burst,
                self._p_api_burst, self._p_wash_small, self._p_leverage_spike, self._p_vpn_flip,
            ]
        started = 0
        for builder in builders:
            timeline = builder()
            if timeline:
                self._spawn(self._play(timeline, delay=0.35 * started))
                started += 1
        log.info("chaos scenario %s: %d patterns injected", scenario, started)
