import numpy as np
import pandas as pd
import pytest

from bot.risk import DrawdownGuard, RiskManager, estimate_portfolio_vol


@pytest.fixture
def manager(risk_config, universe):
    return RiskManager(risk_config, universe)


class TestDrawdownGuard:
    def test_full_exposure_above_derisk_start(self):
        guard = DrawdownGuard(max_drawdown=0.10, derisk_start=0.05)
        guard.update(100_000)
        state = guard.update(96_000)  # -4%
        assert state.exposure_scale == 1.0
        assert not state.halted

    def test_exposure_scales_down_between_thresholds(self):
        guard = DrawdownGuard(max_drawdown=0.10, derisk_start=0.05)
        guard.update(100_000)
        state = guard.update(92_500)  # -7.5%: midway 5%..10%
        assert state.exposure_scale == pytest.approx(0.5)

    def test_halts_and_latches_at_max_drawdown(self):
        guard = DrawdownGuard(max_drawdown=0.10, derisk_start=0.05)
        guard.update(100_000)
        state = guard.update(89_999)  # breach
        assert state.halted and state.exposure_scale == 0.0
        # Recovery does NOT un-halt: needs manual reset.
        state = guard.update(120_000)
        assert state.halted
        guard.reset()
        assert guard.update(120_000).exposure_scale == 1.0

    def test_high_water_mark_ratchets(self):
        guard = DrawdownGuard(max_drawdown=0.10, derisk_start=0.05)
        guard.update(100_000)
        guard.update(110_000)
        state = guard.update(102_000)
        assert state.drawdown == pytest.approx(8_000 / 110_000)


class TestDiversification:
    def test_asset_cap(self, manager, risk_config):
        w = manager.apply_diversification({"SPYx": 0.60, "USDC": 0.40})
        assert w["SPYx"] <= risk_config.max_asset_weight + 1e-9

    def test_bucket_cap(self, manager, risk_config, universe):
        w = manager.apply_diversification(
            {"SPYx": 0.15, "QQQx": 0.15, "ITAx": 0.15, "USDC": 0.55}
        )
        us_equity = sum(
            x for t, x in w.items()
            if t != "USDC" and universe.buckets[t] == "us_equity"
        )
        assert us_equity <= risk_config.max_bucket_weight + 1e-9

    def test_min_holdings_topped_up_from_baseline(self, manager, risk_config):
        w = manager.apply_diversification({"SPYx": 0.10, "USDC": 0.90})
        held = [t for t, x in w.items() if x > 1e-9 and t != "USDC"]
        assert len(held) >= risk_config.min_holdings

    def test_weights_sum_to_one(self, manager):
        w = manager.apply_diversification({"SPYx": 0.50, "GLDx": 0.50, "USDC": 0.0})
        assert sum(w.values()) == pytest.approx(1.0)


class TestVolTargeting:
    def _returns(self, universe, daily_vol):
        rng = np.random.default_rng(3)
        return pd.DataFrame(
            {
                t: rng.normal(0, 0.0 if t == universe.safe_asset else daily_vol, 200)
                for t in universe.tickers
            }
        )

    def test_high_vol_scales_down(self, manager, universe, risk_config):
        returns = self._returns(universe, daily_vol=0.03)  # ~48% annualized
        weights = {t: 1 / len(universe.tickers) for t in universe.tickers}
        scaled = manager.apply_vol_target(weights, returns)
        est = estimate_portfolio_vol(scaled, returns)
        assert est <= risk_config.vol_target * 1.05
        assert scaled["USDC"] > weights["USDC"]  # freed weight went to safety

    def test_low_vol_never_levers_up(self, manager, universe):
        returns = self._returns(universe, daily_vol=0.001)
        weights = {t: 1 / len(universe.tickers) for t in universe.tickers}
        assert manager.apply_vol_target(weights, returns) == weights


class TestFullStack:
    def test_halted_means_all_safe_asset(self, manager, universe):
        manager.guard.update(100_000)
        weights, state = manager.apply(universe.baseline_weights, equity=85_000)
        assert state.halted
        assert weights[universe.safe_asset] == pytest.approx(1.0)
        assert sum(v for t, v in weights.items() if t != universe.safe_asset) == 0.0

    def test_derisking_shrinks_risky_sleeve(self, manager, universe):
        manager.guard.update(100_000)
        full, _ = manager.apply(universe.baseline_weights, equity=100_000)
        derisked, state = manager.apply(universe.baseline_weights, equity=93_000)
        risky_full = sum(v for t, v in full.items() if t != universe.safe_asset)
        risky_der = sum(v for t, v in derisked.items() if t != universe.safe_asset)
        assert 0 < state.exposure_scale < 1
        assert risky_der < risky_full
