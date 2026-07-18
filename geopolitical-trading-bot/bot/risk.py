"""Risk layer: drawdown circuit breaker, volatility targeting, diversification.

This layer runs *after* the strategy and always wins. Order of operations in
``RiskManager.apply``:

1. Diversification caps (per-asset, per-bucket, minimum holdings).
2. Volatility targeting (scale risky sleeve toward the vol target).
3. Drawdown guard (scale gross exposure as drawdown deepens; flatten and
   halt at the hard limit).

Freed-up weight always lands in the safe asset, never in leverage.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from bot.config import RiskConfig, UniverseConfig

log = logging.getLogger(__name__)

TRADING_DAYS = 252


@dataclass
class DrawdownState:
    high_water: float
    drawdown: float           # 0.0 .. 1.0 (positive = underwater)
    exposure_scale: float     # multiplier applied to the risky sleeve
    halted: bool


class DrawdownGuard:
    """Tracks the equity high-water mark and enforces the max-drawdown limit.

    Exposure scale is 1.0 until ``derisk_start``, then declines linearly to
    0.0 at ``max_drawdown``. Hitting the limit latches ``halted``: the bot
    flattens to the safe asset and stays flat until ``reset()`` is called by
    a human. The high-water mark never resets on its own — a 10% loss is a
    10% loss regardless of how long recovery takes.
    """

    def __init__(self, max_drawdown: float, derisk_start: float):
        assert 0 < derisk_start < max_drawdown < 1
        self.max_drawdown = max_drawdown
        self.derisk_start = derisk_start
        self.high_water: float | None = None
        self.halted = False

    def update(self, equity: float) -> DrawdownState:
        if self.high_water is None or equity > self.high_water:
            self.high_water = equity
        drawdown = 1.0 - equity / self.high_water

        if drawdown >= self.max_drawdown:
            if not self.halted:
                log.critical(
                    "MAX DRAWDOWN BREACHED: %.2f%% >= %.2f%% — flattening and halting",
                    drawdown * 100, self.max_drawdown * 100,
                )
            self.halted = True

        if self.halted:
            scale = 0.0
        elif drawdown <= self.derisk_start:
            scale = 1.0
        else:
            span = self.max_drawdown - self.derisk_start
            scale = max(0.0, 1.0 - (drawdown - self.derisk_start) / span)

        return DrawdownState(self.high_water, drawdown, scale, self.halted)

    def reset(self) -> None:
        """Manual re-arm after a halt (deliberately not automatic)."""
        self.halted = False
        self.high_water = None


class ProfitTaker:
    """Caps winning event-driven trades once their catalyst is realized.

    Event-driven institutional strategies (merger arb being the canonical
    case) do not "let winners run": the payoff of a catalyst is bounded, so
    once price has converged to the anticipated move they harvest the gain
    and exit rather than carry open-ended directional risk. This mirrors that
    discipline for geopolitical event tilts.

    A position is "event-driven" on any cycle its target weight sits above its
    diversified baseline (a playbook tilt opened it). The taker records an
    entry mark the first time that happens; once the position's gain from the
    mark reaches ``take_profit_pct`` the tilt is trimmed back to baseline (the
    winner is banked into the safe asset) and *latched* so the same signal
    cannot immediately re-open it. The latch clears only when the strategy
    itself stops proposing the overweight — i.e. the signal has decayed — so
    the bot never keeps re-betting one catalyst it has already harvested.
    """

    def __init__(self, take_profit_pct: float, eps: float = 1e-4):
        self.take_profit_pct = take_profit_pct
        self.eps = eps
        self.entry_mark: dict[str, float] = {}
        self.harvested: set[str] = set()

    @property
    def enabled(self) -> bool:
        return self.take_profit_pct > 0

    def apply(
        self,
        weights: dict[str, float],
        prices: dict[str, float],
        baseline: dict[str, float],
        safe_asset: str,
    ) -> tuple[dict[str, float], list[str]]:
        """Return (adjusted weights, tickers harvested this cycle)."""
        if not self.enabled:
            return weights, []
        w = dict(weights)
        harvested_now: list[str] = []
        for ticker, target in list(w.items()):
            if ticker == safe_asset:
                continue
            base = baseline.get(ticker, 0.0)
            if target <= base + self.eps:
                # Position is at/below baseline: the tilt is gone, reset state.
                self.entry_mark.pop(ticker, None)
                self.harvested.discard(ticker)
                continue
            if ticker in self.harvested:
                w[ticker] = base           # already banked: no re-entry
                continue
            price = prices.get(ticker)
            if price is None or price <= 0:
                continue
            mark = self.entry_mark.setdefault(ticker, price)
            if price / mark - 1.0 >= self.take_profit_pct:
                w[ticker] = base           # harvest the winner
                self.harvested.add(ticker)
                harvested_now.append(ticker)
                log.info(
                    "TAKE-PROFIT %s: +%.1f%% from entry — trimmed to baseline",
                    ticker, (price / mark - 1.0) * 100,
                )
        if harvested_now:
            risky = sum(x for t, x in w.items() if t != safe_asset)
            w[safe_asset] = max(0.0, 1.0 - risky)
        return w, harvested_now


def estimate_portfolio_vol(weights: dict[str, float], returns: pd.DataFrame) -> float:
    """Annualized portfolio volatility from daily returns history."""
    tickers = [t for t, w in weights.items() if w > 0 and t in returns.columns]
    if not tickers or len(returns) < 10:
        return 0.0
    w = np.array([weights[t] for t in tickers])
    cov = returns[tickers].cov().to_numpy() * TRADING_DAYS
    return float(math.sqrt(max(0.0, w @ cov @ w)))


class RiskManager:
    def __init__(self, risk: RiskConfig, universe: UniverseConfig):
        self.risk = risk
        self.universe = universe
        self.guard = DrawdownGuard(risk.max_drawdown, risk.derisk_start)
        self.profit_taker = ProfitTaker(risk.take_profit_pct)

    # -- diversification -------------------------------------------------

    def apply_diversification(self, weights: dict[str, float]) -> dict[str, float]:
        safe = self.universe.safe_asset
        w = {t: max(0.0, x) for t, x in weights.items()}

        # Ensure a minimum number of non-safe holdings by pulling in the
        # largest baseline positions that are currently empty.
        held = [t for t, x in w.items() if x > 1e-9 and t != safe]
        if len(held) < self.risk.min_holdings:
            candidates = sorted(
                (
                    (t, bw)
                    for t, bw in self.universe.baseline_weights.items()
                    if t != safe and w.get(t, 0.0) <= 1e-9
                ),
                key=lambda kv: -kv[1],
            )
            for t, bw in candidates[: self.risk.min_holdings - len(held)]:
                w[t] = min(bw, 0.5 * self.risk.max_asset_weight)

        # Per-asset cap (safe asset exempt: it's where de-risked capital lives).
        for t in list(w):
            if t != safe and w[t] > self.risk.max_asset_weight:
                w[t] = self.risk.max_asset_weight

        # Per-bucket cap: scale each over-limit bucket down proportionally.
        bucket_sums: dict[str, float] = {}
        for t, x in w.items():
            if t == safe:
                continue
            bucket_sums[self.universe.buckets[t]] = (
                bucket_sums.get(self.universe.buckets[t], 0.0) + x
            )
        for bucket, total in bucket_sums.items():
            if total > self.risk.max_bucket_weight:
                factor = self.risk.max_bucket_weight / total
                for t in w:
                    if t != safe and self.universe.buckets[t] == bucket:
                        w[t] *= factor

        # Residual goes to the safe asset.
        risky_sum = sum(x for t, x in w.items() if t != safe)
        w[safe] = max(0.0, 1.0 - risky_sum)
        return w

    # -- vol targeting ----------------------------------------------------

    def apply_vol_target(
        self, weights: dict[str, float], returns: pd.DataFrame | None
    ) -> dict[str, float]:
        if returns is None or returns.empty:
            return weights
        est = estimate_portfolio_vol(weights, returns)
        if est <= self.risk.vol_target or est == 0.0:
            return weights  # never lever up, only de-risk
        return self._scale_risky(weights, self.risk.vol_target / est)

    # -- drawdown ----------------------------------------------------------

    def _scale_risky(self, weights: dict[str, float], scale: float) -> dict[str, float]:
        safe = self.universe.safe_asset
        w = {t: (x * scale if t != safe else x) for t, x in weights.items()}
        w[safe] = max(0.0, 1.0 - sum(x for t, x in w.items() if t != safe))
        return w

    # -- full stack ---------------------------------------------------------

    def apply(
        self,
        weights: dict[str, float],
        equity: float,
        returns: pd.DataFrame | None = None,
        prices: dict[str, float] | None = None,
    ) -> tuple[dict[str, float], DrawdownState]:
        state = self.guard.update(equity)
        if state.halted:
            flat = {t: 0.0 for t in weights}
            flat[self.universe.safe_asset] = 1.0
            return flat, state

        w = weights
        if prices is not None:
            # Winner cap: harvest event tilts whose catalyst has been realized.
            w, _ = self.profit_taker.apply(
                w, prices, self.universe.baseline_weights, self.universe.safe_asset
            )
        w = self.apply_diversification(w)
        w = self.apply_vol_target(w, returns)
        if state.exposure_scale < 1.0:
            w = self._scale_risky(w, state.exposure_scale)
        return w, state
