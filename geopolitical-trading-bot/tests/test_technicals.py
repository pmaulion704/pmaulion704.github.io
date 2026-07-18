import numpy as np
import pandas as pd
import pytest

from bot.technicals import TechnicalAnalyzer, rsi


def bars(closes, volumes):
    return pd.DataFrame({"close": closes, "volume": volumes})


def test_past_hour_change_and_volume():
    analyzer = TechnicalAnalyzer(bar_minutes=5)  # 12 bars per hour
    n = 12
    closes = [100.0] * 5 * n + [102.0] * n          # +2% in the final hour
    volumes = [1_000.0] * 5 * n + [3_000.0] * n     # 3x the usual volume
    snap = analyzer.analyze_ticker("SPYx", bars(closes, volumes))
    assert snap.change_1h == pytest.approx(0.02)
    assert snap.volume_1h == 36_000
    assert snap.rel_volume == pytest.approx(3.0)


def test_trend_flag():
    analyzer = TechnicalAnalyzer(bar_minutes=5)
    rising = np.linspace(100, 120, 120)
    falling = np.linspace(120, 100, 120)
    vol = np.full(120, 1000.0)
    assert analyzer.analyze_ticker("UP", bars(rising, vol)).above_sma50
    assert not analyzer.analyze_ticker("DOWN", bars(falling, vol)).above_sma50


def test_rsi_extremes():
    assert rsi(pd.Series(np.linspace(100, 150, 60))) == 100.0
    assert rsi(pd.Series(np.linspace(150, 100, 60))) == pytest.approx(0.0, abs=1e-9)
    assert 40 < rsi(pd.Series(100 + np.tile([1.0, -1.0], 30).cumsum())) < 60


def test_insufficient_bars_returns_none():
    analyzer = TechnicalAnalyzer(bar_minutes=5)
    assert analyzer.analyze_ticker("X", bars([100.0] * 10, [1.0] * 10)) is None


def test_snapshots_skips_bad_tickers():
    analyzer = TechnicalAnalyzer(bar_minutes=5)
    good = bars([100.0] * 120, [1000.0] * 120)
    bad = bars([100.0] * 3, [1.0] * 3)
    out = analyzer.snapshots({"GOOD": good, "BAD": bad})
    assert [s.ticker for s in out] == ["GOOD"]
