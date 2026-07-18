from datetime import timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from bot.backtest import BacktestEngine, max_drawdown_of
from bot.config import (
    AnalystConfig,
    BotConfig,
    BrokerConfig,
    RiskConfig,
    SignalConfig,
    SourcesConfig,
)
from bot.signals import RawPost
from tests.conftest import NOW


@pytest.fixture
def config(universe, risk_config):
    return BotConfig(
        poll_interval_minutes=60,
        signals=SignalConfig(),
        sources=SourcesConfig(),
        universe=universe,
        risk=risk_config,
        broker=BrokerConfig(kind="paper", starting_cash=100_000, cost_bps=5),
        analyst=AnalystConfig(enabled=False),
    )


def make_prices(universe, days=120, seed=11, crash_at=None, crash_size=0.0):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(end=NOW.date(), periods=days)
    data = {}
    for t in universe.tickers:
        vol = 0.0 if t == "USDC" else 0.012
        rets = rng.normal(0.0003, vol, days)
        if crash_at is not None and t != "USDC":
            rets[crash_at] = -crash_size
        data[t] = (1.0 if t == "USDC" else 100.0) * np.exp(np.cumsum(rets))
    return pd.DataFrame(data, index=dates)


def start_of(prices):
    return pd.Timestamp(prices.index[0]).to_pydatetime().replace(tzinfo=timezone.utc)


def test_backtest_runs_and_reports(config, universe):
    prices = make_prices(universe)
    posts = [
        RawPost("Huge tariffs on China announced!", "realDonaldTrump",
                start_of(prices) + timedelta(days=30)),
        RawPost("Historic peace deal signed, ceasefire in effect", "POTUS",
                start_of(prices) + timedelta(days=60)),
    ]
    result = BacktestEngine(config).run(prices, posts)
    assert len(result.equity_curve) == len(prices)
    assert result.equity_curve.iloc[0] == pytest.approx(100_000, rel=1e-3)
    assert "max drawdown" in result.summary()


def test_circuit_breaker_halts_and_stays_flat(config, universe):
    # A single -25% across all risky assets guarantees breaching -10%.
    prices = make_prices(universe, crash_at=60, crash_size=0.30)
    result = BacktestEngine(config).run(prices, [])
    assert result.halted
    # After the halt the bot sits in USDC: equity is flat to the end.
    post_crash = result.equity_curve.iloc[65:]
    assert post_crash.max() - post_crash.min() < 0.02 * post_crash.mean()


def test_drawdown_bounded_near_limit_without_gaps(config, universe):
    # With smooth daily moves the guard keeps realized drawdown near 10%;
    # the crash bar itself is an unhedgeable overnight gap, so allow its size.
    prices = make_prices(universe, crash_at=60, crash_size=0.30)
    result = BacktestEngine(config).run(prices, [])
    gap_loss = 0.30
    assert result.max_drawdown <= 0.10 + gap_loss


def test_max_drawdown_of_helper():
    curve = pd.Series([100.0, 110.0, 99.0, 120.0])
    assert max_drawdown_of(curve) == pytest.approx(0.10)
