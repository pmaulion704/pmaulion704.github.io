"""Event-replay backtester with the full risk stack applied.

Feeds timestamped posts through the same analyzer → strategy → risk → broker
pipeline the live bot uses, rebalancing once per bar of the supplied price
history.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timezone

import pandas as pd

from bot.broker import PaperBroker
from bot.config import BotConfig
from bot.risk import RiskManager
from bot.signals import GeopoliticalAnalyzer, RawPost, SignalStore
from bot.strategy import StrategyEngine


@dataclass
class BacktestResult:
    equity_curve: pd.Series
    max_drawdown: float
    total_return: float
    halted: bool

    def summary(self) -> str:
        return (
            f"final equity : {self.equity_curve.iloc[-1]:,.0f}\n"
            f"total return : {self.total_return:+.2%}\n"
            f"max drawdown : {self.max_drawdown:.2%}\n"
            f"halted       : {self.halted}"
        )


def max_drawdown_of(curve: pd.Series) -> float:
    return float((1.0 - curve / curve.cummax()).max())


class BacktestEngine:
    def __init__(self, config: BotConfig):
        self.config = config
        self.analyzer = GeopoliticalAnalyzer()
        self.strategy = StrategyEngine(
            config.universe, config.risk.max_tilt, config.signals.half_life_hours
        )

    def run(self, prices: pd.DataFrame, posts: list[RawPost]) -> BacktestResult:
        risk = RiskManager(self.config.risk, self.config.universe)
        broker = PaperBroker(
            cash=self.config.broker.starting_cash, cost_bps=self.config.broker.cost_bps
        )
        store = SignalStore(
            self.config.signals.half_life_hours,
            self.config.signals.min_strength,
            self.config.signals.max_age_hours,
        )
        pending = sorted(posts, key=lambda p: p.timestamp)
        equity_points: dict[datetime, float] = {}
        returns = prices.pct_change()

        for i, bar_date in enumerate(prices.index):
            now = _as_utc_eod(bar_date)
            while pending and pending[0].timestamp <= now:
                store.add(self.analyzer.analyze(pending.pop(0)))

            bar_prices = {
                t: float(prices[t].iloc[i]) for t in prices.columns
                if pd.notna(prices[t].iloc[i])
            }
            equity = broker.snapshot(bar_prices).equity
            equity_points[now] = equity

            targets = self.strategy.compute_targets(store.active(now), now)
            history = returns.iloc[max(0, i - self.config.risk.vol_lookback_days): i]
            final, state = risk.apply(
                targets, equity, history if len(history) > 10 else None, prices=bar_prices
            )
            broker.rebalance(final, bar_prices)

        curve = pd.Series(equity_points)
        return BacktestResult(
            equity_curve=curve,
            max_drawdown=max_drawdown_of(curve),
            total_return=float(curve.iloc[-1] / curve.iloc[0] - 1.0),
            halted=risk.guard.halted,
        )


def _as_utc_eod(bar_date) -> datetime:
    ts = pd.Timestamp(bar_date)
    if ts.tzinfo is None:
        ts = ts.tz_localize(timezone.utc)
    return datetime.combine(ts.date(), time(21, 0), tzinfo=timezone.utc)
