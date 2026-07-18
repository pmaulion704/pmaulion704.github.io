#!/usr/bin/env python3
"""Backtest demo: replays a scripted geopolitical timeline over price history.

Uses real prices via yfinance when available, otherwise falls back to a
seeded synthetic random walk so the demo always runs offline.
"""

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from bot.backtest import BacktestEngine
from bot.config import load_config
from bot.signals import RawPost

logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
log = logging.getLogger("backtest")

DAYS = 180


def load_prices(config) -> pd.DataFrame:
    try:
        from bot.data import PriceFeed
        symbol_map = {t: config.universe.yf_symbol(t) for t in config.universe.tickers}
        prices = PriceFeed(symbol_map).history(DAYS)
        if len(prices) > 20:
            log.info("using real prices from yfinance (%d bars)", len(prices))
            return prices
    except Exception as e:
        log.warning("yfinance unavailable (%s); using synthetic prices", e)
    return synthetic_prices(config.universe.tickers)


def synthetic_prices(tickers, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(end=datetime.now(timezone.utc).date(), periods=DAYS)
    annual_vol = {"USDC": 0.0, "BIL": 0.003, "GLDx": 0.15, "GLD": 0.15, "TSLAx": 0.5}
    data = {}
    for t in tickers:
        vol = annual_vol.get(t, 0.22) / np.sqrt(252)
        rets = rng.normal(0.0002, vol, len(dates)) if vol else np.zeros(len(dates))
        data[t] = (1.0 if t == "USDC" else 100.0) * np.exp(np.cumsum(rets))
    return pd.DataFrame(data, index=dates)


def scripted_timeline(start: datetime) -> list[RawPost]:
    """A plausible sequence of head-of-state posts to replay."""
    day = timedelta(days=1)
    return [
        RawPost("We will be imposing a 100% Tariff on all goods from China, effective "
                "IMMEDIATELY. The era of unfair trade is OVER!", "realDonaldTrump", start + 20 * day),
        RawPost("Massive new sanctions and export controls announced on entities aiding "
                "the enemy war effort.", "POTUS", start + 45 * day),
        RawPost("Missile strikes reported near the strait of hormuz; oil supply disruption "
                "feared as tankers reroute.", "https://feeds.reuters.com/Reuters/worldNews",
                start + 80 * day),
        RawPost("Military mobilization ordered. Our response will be devastating!",
                "KremlinRussia_E", start + 81 * day),
        RawPost("Just had a GREAT meeting. A historic PEACE DEAL is close. Tariffs on our "
                "friends will be lifted as part of the negotiations!", "realDonaldTrump",
                start + 130 * day),
    ]


if __name__ == "__main__":
    config = load_config(Path(__file__).parent / "config/config.yaml")
    prices = load_prices(config)
    start = pd.Timestamp(prices.index[0]).to_pydatetime().replace(tzinfo=timezone.utc)
    result = BacktestEngine(config).run(prices, scripted_timeline(start))
    print("\n=== Backtest result ===")
    print(result.summary())
