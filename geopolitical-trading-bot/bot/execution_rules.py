"""Trade governor: market-hours window and daily trade budget.

Rules enforced here:
- Orders go out only during regular US market hours (9:30-16:00 ET, Mon-Fri).
- At most ``max_trades_per_day`` orders per (ET) day; the largest-gap
  positions trade first, the rest wait for the next cycle or day.
- The max-drawdown emergency flatten bypasses both rules — safety always
  executes (pass ``emergency=True``).

Signal scanning and analyst reports are NOT gated: the bot keeps watching
geopolitics 24/7 and simply queues its intentions until it may trade.
"""

from __future__ import annotations

import logging
from datetime import datetime, time
from zoneinfo import ZoneInfo

from bot.broker import AccountSnapshot

log = logging.getLogger(__name__)

MARKET_OPEN = time(9, 30)
MARKET_CLOSE = time(16, 0)


class TradeGovernor:
    def __init__(
        self,
        max_trades_per_day: int = 3,
        market_hours_only: bool = True,
        tz: str = "America/New_York",
        min_trade_notional: float = 100.0,
    ):
        self.max_trades_per_day = max_trades_per_day
        self.market_hours_only = market_hours_only
        self.tz = ZoneInfo(tz)
        self.min_trade_notional = min_trade_notional
        self._day = None
        self._trades_today = 0

    def is_market_open(self, now: datetime) -> bool:
        local = now.astimezone(self.tz)
        if local.weekday() >= 5:  # Sat/Sun
            return False
        return MARKET_OPEN <= local.time() < MARKET_CLOSE

    def trades_remaining(self, now: datetime) -> int:
        local_day = now.astimezone(self.tz).date()
        if local_day != self._day:
            self._day = local_day
            self._trades_today = 0
        return max(0, self.max_trades_per_day - self._trades_today)

    def select_orders(
        self,
        snapshot: AccountSnapshot,
        target_weights: dict[str, float],
        prices: dict[str, float],
        now: datetime,
        safe_asset: str,
        emergency: bool = False,
    ) -> dict[str, float] | None:
        """Trim the target to at most the remaining trade budget.

        Returns a partial target-weight dict covering only the tickers to
        trade now (the settlement leg in the safe asset is not a trade), or
        None when no trading is allowed or nothing material needs doing.
        """
        if emergency:
            return dict(target_weights)
        if self.market_hours_only and not self.is_market_open(now):
            log.info("outside market hours (%s) — holding", now.astimezone(self.tz))
            return None
        budget = self.trades_remaining(now)
        if budget <= 0:
            log.info("daily trade budget (%d) exhausted — holding", self.max_trades_per_day)
            return None

        gaps: list[tuple[str, float]] = []
        for ticker, weight in target_weights.items():
            if ticker == safe_asset or ticker not in prices:
                continue
            current = snapshot.positions.get(ticker, 0.0) * prices[ticker]
            gap = abs(snapshot.equity * weight - current)
            if gap >= self.min_trade_notional:
                gaps.append((ticker, gap))
        if not gaps:
            return None

        gaps.sort(key=lambda g: -g[1])
        picked = [t for t, _ in gaps[:budget]]
        self._trades_today += len(picked)
        log.info(
            "trading %d/%d position(s) today so far %d/%d: %s",
            len(picked), len(gaps), self._trades_today, self.max_trades_per_day, picked,
        )
        return {t: target_weights[t] for t in picked}
