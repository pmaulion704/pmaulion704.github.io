"""Strategy engine: blend active signals into target portfolio weights.

Starts from the diversified baseline, applies playbook tilts scaled by
aggregate signal strength per category, clips to long-only, and parks any
freed-up weight in the safe asset. Diversification caps and drawdown
scaling are applied afterwards by the risk layer — this module only decides
*direction*, risk decides *size*.
"""

from __future__ import annotations

from datetime import datetime

from bot.config import UniverseConfig
from bot.playbooks import PLAYBOOKS
from bot.signals import EventCategory, Signal


class StrategyEngine:
    def __init__(self, universe: UniverseConfig, max_tilt: float, half_life_hours: float):
        self.universe = universe
        self.max_tilt = max_tilt
        self.half_life_hours = half_life_hours

    def category_strengths(
        self, signals: list[Signal], now: datetime
    ) -> dict[EventCategory, float]:
        """Aggregate signal strength per category, saturating at 1.

        Uses 1 - prod(1 - s_i): several weak corroborating signals add up,
        but a pile of duplicates can't exceed full strength.
        """
        strengths: dict[EventCategory, float] = {}
        for sig in signals:
            s = sig.strength(now, self.half_life_hours)
            prev = strengths.get(sig.category, 0.0)
            strengths[sig.category] = 1.0 - (1.0 - prev) * (1.0 - s)
        return strengths

    def compute_targets(self, signals: list[Signal], now: datetime) -> dict[str, float]:
        weights = dict(self.universe.baseline_weights)
        for ticker in self.universe.tickers:
            weights.setdefault(ticker, 0.0)

        for category, strength in self.category_strengths(signals, now).items():
            playbook = PLAYBOOKS.get(category, {})
            for ticker in weights:
                if ticker == self.universe.safe_asset:
                    continue
                unit_tilt = playbook.get(self.universe.signal_key(ticker))
                if unit_tilt:
                    weights[ticker] += unit_tilt * strength * self.max_tilt

        # Long-only: clip underweights at zero.
        weights = {t: max(0.0, w) for t, w in weights.items()}

        # Re-normalize by adjusting the safe asset so weights sum to 1.
        safe = self.universe.safe_asset
        risky_sum = sum(w for t, w in weights.items() if t != safe)
        if risky_sum > 1.0:
            weights = {
                t: (w / risky_sum if t != safe else 0.0) for t, w in weights.items()
            }
        else:
            weights[safe] = 1.0 - risky_sum
        return weights
