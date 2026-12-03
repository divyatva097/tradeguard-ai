"""Live market data over WebSocket, with automatic fallbacks.

Source order when MARKET_FEED=auto:
  1. Binance public stream           wss://stream.binance.com:9443   (no API key)
  2. Binance market-data-only host   wss://data-stream.binance.vision
  3. Coinbase Exchange public feed   wss://ws-feed.exchange.coinbase.com
  4. Synthetic random walk           (always works; clearly labelled in the UI)

Some cloud regions are geo-blocked by Binance, so the fallbacks matter. When no
dashboard is open the feed disconnects (idle mode) and prices drift synthetically,
which keeps a free-tier deployment inside its traffic allowance.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from typing import Any, Callable

log = logging.getLogger("tradeguard.market")

SEED_PRICES = {"BTCUSDT": 95_000.0, "ETHUSDT": 3_400.0, "SOLUSDT": 190.0}
BINANCE_HOSTS = {
    "binance": "wss://stream.binance.com:9443",
    "binance-vision": "wss://data-stream.binance.vision",
}
COINBASE_URL = "wss://ws-feed.exchange.coinbase.com"


class PriceBook:
    """Last price per symbol plus an optional simulated shock overlay (chaos button)."""

    def __init__(self, symbols: list[str]) -> None:
        self.symbols = symbols
        self.raw: dict[str, float] = {s: SEED_PRICES.get(s, 100.0) for s in symbols}
        self._shocks: dict[str, tuple[float, float]] = {}  # symbol -> (started_at, depth)

    def update(self, symbol: str, price: float) -> None:
        if price > 0:
            self.raw[symbol] = price

    def shock(self, symbol: str, depth: float) -> None:
        self._shocks[symbol] = (time.time(), depth)

    def overlay(self, symbol: str) -> float:
        """Multiplier: falls to (1 - depth) in 6s, holds 10s, recovers over 40s."""
        shock = self._shocks.get(symbol)
        if not shock:
            return 1.0
        elapsed = time.time() - shock[0]
        depth = shock[1]
        if elapsed < 6:
            return 1.0 - depth * (elapsed / 6)
        if elapsed < 16:
            return 1.0 - depth
        if elapsed < 56:
            return 1.0 - depth * (1 - (elapsed - 16) / 40)
        del self._shocks[symbol]
        return 1.0

    def price(self, symbol: str) -> float:
        return self.raw.get(symbol, 100.0) * self.overlay(symbol)

    def snapshot(self) -> dict[str, float]:
        return {s: round(self.price(s), 2) for s in self.symbols}

    def shocked(self) -> list[str]:
        return [s for s in self.symbols if self.overlay(s) < 0.9995]


class MarketFeed:
    def __init__(
        self,
        settings: Any,
        book: PriceBook,
        on_tick: Callable[[dict], None],
        is_active: Callable[[], bool],
    ) -> None:
        self.settings = settings
        self.book = book
        self.on_tick = on_tick
        self.is_active = is_active
        self.status: dict[str, Any] = {"source": "starting", "connected": False, "live": False}
        self._last_emit: dict[str, float] = {}
        self._rng = random.Random()

    # ------------------------------------------------------------------ run
    async def run(self) -> None:
        choice = self.settings.market_feed
        if choice == "synthetic":
            sources: list[str] = []
        elif choice == "binance":
            sources = ["binance", "binance-vision"]
        elif choice == "coinbase":
            sources = ["coinbase"]
        else:
            sources = ["binance", "binance-vision", "coinbase"]

        while True:
            if not self.is_active():
                self.status = {"source": "paused (no viewers)", "connected": False, "live": False}
                await self._synthetic(seconds=5.0, emit=False)
                continue
            connected = False
            for source in sources:
                try:
                    await self._stream(source)
                    connected = True
                    break  # returned cleanly: we went idle
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.warning("market source %s unavailable: %s: %s", source, type(exc).__name__, exc)
            if not connected:
                self.status = {"source": "synthetic", "connected": True, "live": False}
                await self._synthetic(seconds=60.0 if sources else 3600.0, emit=True)

    def _emit(self, symbol: str, price: float, qty: float, side: str, source: str) -> None:
        self.book.update(symbol, price)
        now = time.time()
        if now - self._last_emit.get(symbol, 0.0) < 0.2:  # throttle what reaches the dashboard
            return
        self._last_emit[symbol] = now
        self.on_tick({
            "symbol": symbol,
            "price": round(price * self.book.overlay(symbol), 2),
            "qty": round(qty, 6),
            "side": side,
            "ts": now,
            "source": source,
        })

    async def _stream(self, source: str) -> None:
        import websockets  # lazy: optional dependency for the core

        symbols = self.settings.symbols
        if source == "coinbase":
            url = COINBASE_URL
            products = {s[:-4] + "-USD": s for s in symbols if s.endswith("USDT")}
        else:
            streams = "/".join(f"{s.lower()}@aggTrade" for s in symbols)
            url = f"{BINANCE_HOSTS[source]}/stream?streams={streams}"
            products = {}

        async with websockets.connect(url, open_timeout=10, ping_interval=20, ping_timeout=20) as ws:
            if source == "coinbase":
                await ws.send(json.dumps({"type": "subscribe", "product_ids": list(products), "channels": ["matches"]}))
            self.status = {"source": source, "connected": True, "live": True}
            log.info("market feed connected: %s", source)
            received = 0
            while self.is_active():
                raw = await asyncio.wait_for(ws.recv(), timeout=25)
                message = json.loads(raw)
                if source == "coinbase":
                    if message.get("type") not in ("match", "last_match"):
                        continue
                    symbol = products.get(message.get("product_id", ""))
                    if not symbol:
                        continue
                    # Coinbase reports the maker side; the taker did the opposite.
                    side = "buy" if message.get("side") == "sell" else "sell"
                    self._emit(symbol, float(message["price"]), float(message["size"]), side, source)
                else:
                    data = message.get("data") or {}
                    if data.get("e") != "aggTrade":
                        continue
                    # m == True means the buyer was the maker, so the taker sold.
                    side = "sell" if data.get("m") else "buy"
                    self._emit(str(data.get("s")), float(data["p"]), float(data["q"]), side, source)
                received += 1
        log.info("market feed paused after %d messages (no viewers)", received)

    async def _synthetic(self, seconds: float, emit: bool) -> None:
        """Random-walk prices. Used as the last fallback and for idle drift."""
        deadline = time.time() + seconds
        while time.time() < deadline:
            if emit and not self.is_active():
                return
            symbol = self._rng.choice(self.book.symbols)
            price = self.book.raw[symbol] * (1 + self._rng.gauss(0, 0.0004))
            if emit:
                qty = abs(self._rng.gauss(0, 1)) * 2_000 / price + 0.0001
                self._emit(symbol, price, qty, self._rng.choice(["buy", "sell"]), "synthetic")
            else:
                self.book.update(symbol, price)
            await asyncio.sleep(0.3 if emit else 1.0)
