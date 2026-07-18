import pytest

from bot.signals import GeopoliticalAnalyzer, RawPost
from bot.strategy import StrategyEngine
from tests.conftest import NOW

ANALYZER = GeopoliticalAnalyzer()


@pytest.fixture
def engine(universe):
    return StrategyEngine(universe, max_tilt=0.08, half_life_hours=12)


def signals_for(text, source="realDonaldTrump"):
    return ANALYZER.analyze(RawPost(text=text, source=source, timestamp=NOW))


def test_no_signals_returns_baseline(engine, universe):
    assert engine.compute_targets([], NOW) == universe.baseline_weights


def test_weights_always_sum_to_one_and_long_only(engine):
    sigs = signals_for("MASSIVE tariffs and sanctions! Military mobilization! War!")
    weights = engine.compute_targets(sigs, NOW)
    assert abs(sum(weights.values()) - 1.0) < 1e-9
    assert all(w >= 0 for w in weights.values())


def test_trade_war_tilts_away_from_china_into_gold(engine, universe):
    sigs = signals_for("We are imposing a 100% tariff on China. The trade war is ON!")
    weights = engine.compute_targets(sigs, NOW)
    base = universe.baseline_weights
    assert weights["FXIx"] < base["FXIx"]
    assert weights["SPYx"] < base["SPYx"]
    assert weights["GLDx"] > base["GLDx"]


def test_military_escalation_buys_havens_and_defense(engine, universe):
    sigs = signals_for("Missile strikes launched. Military mobilization ordered. War!")
    weights = engine.compute_targets(sigs, NOW)
    base = universe.baseline_weights
    assert weights["GLDx"] > base["GLDx"]
    assert weights["ITAx"] > base["ITAx"]
    assert weights["TLTx"] > base["TLTx"]
    assert weights["EEMx"] < base["EEMx"]


def test_deescalation_is_risk_on(engine, universe):
    sigs = signals_for("Historic peace deal reached! Ceasefire signed, sanctions lifted.")
    weights = engine.compute_targets(sigs, NOW)
    base = universe.baseline_weights
    assert weights["SPYx"] > base["SPYx"]
    assert weights["GLDx"] < base["GLDx"]


def test_category_strengths_saturate(engine):
    sigs = signals_for("Tariffs!") * 50  # pile of duplicates of the same category
    strengths = engine.category_strengths(sigs, NOW)
    assert all(0 <= s <= 1 for s in strengths.values())


def test_safe_asset_absorbs_residual(engine, universe):
    sigs = signals_for("Missile strikes! Invasion! Nuclear war imminent! Attack!")
    weights = engine.compute_targets(sigs, NOW)
    risky = sum(w for t, w in weights.items() if t != universe.safe_asset)
    assert weights[universe.safe_asset] == pytest.approx(max(0.0, 1.0 - risky))
