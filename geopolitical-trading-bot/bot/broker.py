"""Broker abstraction: paper simulator (default) and Alpaca adapter."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

log = logging.getLogger(__name__)


@dataclass
class AccountSnapshot:
    equity: float
    cash: float
    positions: dict[str, float]  # ticker -> quantity


class Broker(ABC):
    @abstractmethod
    def snapshot(self, prices: dict[str, float]) -> AccountSnapshot: ...

    @abstractmethod
    def rebalance(
        self, target_weights: dict[str, float], prices: dict[str, float]
    ) -> None:
        """Move the account to the target weights at the given prices."""


@dataclass
class PaperBroker(Broker):
    """In-memory fill simulator with a flat one-way cost in basis points."""

    cash: float = 100_000.0
    cost_bps: float = 5.0
    positions: dict[str, float] = field(default_factory=dict)

    def snapshot(self, prices: dict[str, float]) -> AccountSnapshot:
        value = sum(q * prices[t] for t, q in self.positions.items() if q)
        return AccountSnapshot(self.cash + value, self.cash, dict(self.positions))

    def rebalance(
        self, target_weights: dict[str, float], prices: dict[str, float]
    ) -> None:
        snap = self.snapshot(prices)
        for ticker, weight in sorted(target_weights.items()):
            if ticker not in prices:
                raise KeyError(f"no price for {ticker}")
            target_qty = (snap.equity * weight) / prices[ticker]
            delta = target_qty - self.positions.get(ticker, 0.0)
            if abs(delta * prices[ticker]) < 1.0:  # skip dust trades
                continue
            notional = delta * prices[ticker]
            cost = abs(notional) * self.cost_bps / 10_000.0
            self.cash -= notional + cost
            self.positions[ticker] = target_qty
        # Drop empty lines.
        self.positions = {t: q for t, q in self.positions.items() if abs(q) > 1e-12}


class AlpacaBroker(Broker):
    """Alpaca adapter using notional market orders. Paper endpoint by default.

    Requires ``pip install alpaca-py`` and ALPACA_API_KEY / ALPACA_SECRET_KEY.
    """

    def __init__(self, api_key: str, secret_key: str, paper: bool = True):
        try:
            from alpaca.trading.client import TradingClient
            from alpaca.trading.enums import OrderSide, TimeInForce
            from alpaca.trading.requests import MarketOrderRequest
        except ImportError as e:  # pragma: no cover
            raise ImportError("AlpacaBroker requires alpaca-py: pip install alpaca-py") from e
        self._client = TradingClient(api_key, secret_key, paper=paper)
        self._OrderSide, self._TimeInForce = OrderSide, TimeInForce
        self._MarketOrderRequest = MarketOrderRequest

    def snapshot(self, prices: dict[str, float]) -> AccountSnapshot:
        account = self._client.get_account()
        positions = {p.symbol: float(p.qty) for p in self._client.get_all_positions()}
        return AccountSnapshot(float(account.equity), float(account.cash), positions)

    def rebalance(
        self, target_weights: dict[str, float], prices: dict[str, float]
    ) -> None:
        snap = self.snapshot(prices)
        orders = []
        for ticker, weight in target_weights.items():
            current = snap.positions.get(ticker, 0.0) * prices.get(ticker, 0.0)
            delta = snap.equity * weight - current
            if abs(delta) < 5.0:  # ignore sub-$5 adjustments
                continue
            orders.append((ticker, delta))
        # Sells first so buys are funded.
        for ticker, delta in sorted(orders, key=lambda o: o[1]):
            side = self._OrderSide.SELL if delta < 0 else self._OrderSide.BUY
            req = self._MarketOrderRequest(
                symbol=ticker,
                notional=round(abs(delta), 2),
                side=side,
                time_in_force=self._TimeInForce.DAY,
            )
            log.info("Alpaca order: %s $%.2f %s", side.name, abs(delta), ticker)
            self._client.submit_order(req)
