"""Technical & volume snapshots for allocated positions.

Computed on intraday bars (default 5-minute): past-hour price change and
volume versus the average hour, plus RSI(14) and a simple trend read against
the 50-bar moving average. Pure functions over DataFrames so tests run
offline with synthetic bars.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class TechnicalSnapshot:
    ticker: str
    last_price: float
    change_1h: float        # fractional price change over the past hour
    rsi_14: float           # RSI over the bar series (0-100)
    above_sma50: bool       # last price above 50-bar simple moving average
    volume_1h: float        # shares/units traded in the past hour
    rel_volume: float       # past-hour volume / average hourly volume

    def one_liner(self) -> str:
        trend = "above" if self.above_sma50 else "below"
        return (
            f"{self.ticker}: {self.change_1h:+.2%} past hour, RSI {self.rsi_14:.0f}, "
            f"{trend} SMA50, volume {self.rel_volume:.1f}x average"
        )


def rsi(closes: pd.Series, period: int = 14) -> float:
    delta = closes.diff().dropna()
    if len(delta) < period:
        return 50.0
    gains = delta.clip(lower=0).rolling(period).mean().iloc[-1]
    losses = (-delta.clip(upper=0)).rolling(period).mean().iloc[-1]
    if losses == 0:
        return 100.0 if gains > 0 else 50.0
    return float(100.0 - 100.0 / (1.0 + gains / losses))


class TechnicalAnalyzer:
    def __init__(self, bar_minutes: int = 5):
        self.bars_per_hour = max(1, 60 // bar_minutes)

    def analyze_ticker(self, ticker: str, bars: pd.DataFrame) -> TechnicalSnapshot | None:
        """``bars``: DataFrame with ``close`` and ``volume`` columns, oldest first."""
        bars = bars.dropna()
        n = self.bars_per_hour
        if len(bars) < 2 * n:
            return None
        closes, volumes = bars["close"], bars["volume"]

        last_hour_vol = float(volumes.iloc[-n:].sum())
        hourly = volumes.iloc[:-n].rolling(n).sum().dropna()
        avg_hour_vol = float(hourly.mean()) if len(hourly) else 0.0

        sma50 = float(closes.rolling(min(50, len(closes))).mean().iloc[-1])
        return TechnicalSnapshot(
            ticker=ticker,
            last_price=float(closes.iloc[-1]),
            change_1h=float(closes.iloc[-1] / closes.iloc[-n - 1] - 1.0),
            rsi_14=rsi(closes),
            above_sma50=bool(closes.iloc[-1] >= sma50),
            volume_1h=last_hour_vol,
            rel_volume=last_hour_vol / avg_hour_vol if avg_hour_vol > 0 else np.nan,
        )

    def snapshots(self, bars_by_ticker: dict[str, pd.DataFrame]) -> list[TechnicalSnapshot]:
        out = []
        for ticker, bars in bars_by_ticker.items():
            snap = self.analyze_ticker(ticker, bars)
            if snap is not None:
                out.append(snap)
        return out
