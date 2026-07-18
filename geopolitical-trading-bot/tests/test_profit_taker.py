import pytest

from bot.risk import ProfitTaker, RiskManager

SAFE = "USDC"


def baseline():
    return {"SPYx": 0.20, "GLDx": 0.10, "USDC": 0.70}


def test_disabled_when_pct_zero():
    pt = ProfitTaker(take_profit_pct=0.0)
    assert not pt.enabled
    w, harvested = pt.apply({"GLDx": 0.18, "USDC": 0.82}, {"GLDx": 100}, baseline(), SAFE)
    assert harvested == [] and w == {"GLDx": 0.18, "USDC": 0.82}


def test_records_entry_mark_on_first_overweight():
    pt = ProfitTaker(take_profit_pct=0.15)
    pt.apply({"GLDx": 0.18, "USDC": 0.82}, {"GLDx": 100.0}, baseline(), SAFE)
    assert pt.entry_mark["GLDx"] == 100.0
    assert "GLDx" not in pt.harvested


def test_no_harvest_below_threshold():
    pt = ProfitTaker(take_profit_pct=0.15)
    pt.apply({"GLDx": 0.18, "USDC": 0.82}, {"GLDx": 100.0}, baseline(), SAFE)
    w, harvested = pt.apply({"GLDx": 0.18, "USDC": 0.82}, {"GLDx": 110.0}, baseline(), SAFE)
    assert harvested == []            # +10% < 15%
    assert w["GLDx"] == 0.18


def test_harvest_at_threshold_trims_to_baseline():
    pt = ProfitTaker(take_profit_pct=0.15)
    pt.apply({"GLDx": 0.18, "USDC": 0.82}, {"GLDx": 100.0}, baseline(), SAFE)
    w, harvested = pt.apply({"GLDx": 0.18, "USDC": 0.82}, {"GLDx": 116.0}, baseline(), SAFE)
    assert harvested == ["GLDx"]      # +16% >= 15%
    assert w["GLDx"] == pytest.approx(0.10)   # back to baseline
    assert w["USDC"] == pytest.approx(0.90)   # gain banked in safe asset


def test_latched_no_reentry_while_signal_active():
    pt = ProfitTaker(take_profit_pct=0.15)
    pt.apply({"GLDx": 0.18, "USDC": 0.82}, {"GLDx": 100.0}, baseline(), SAFE)
    pt.apply({"GLDx": 0.18, "USDC": 0.82}, {"GLDx": 120.0}, baseline(), SAFE)  # harvest
    # Signal still proposes the overweight, price still elevated:
    w, harvested = pt.apply({"GLDx": 0.18, "USDC": 0.82}, {"GLDx": 125.0}, baseline(), SAFE)
    assert harvested == []            # already banked, not re-harvested
    assert w["GLDx"] == pytest.approx(0.10)   # stays capped at baseline


def test_latch_clears_when_signal_decays():
    pt = ProfitTaker(take_profit_pct=0.15)
    pt.apply({"GLDx": 0.18, "USDC": 0.82}, {"GLDx": 100.0}, baseline(), SAFE)
    pt.apply({"GLDx": 0.18, "USDC": 0.82}, {"GLDx": 120.0}, baseline(), SAFE)  # harvest
    # Signal decays: strategy proposes baseline again -> state resets.
    pt.apply({"GLDx": 0.10, "USDC": 0.90}, {"GLDx": 120.0}, baseline(), SAFE)
    assert "GLDx" not in pt.harvested and "GLDx" not in pt.entry_mark
    # A fresh catalyst can now re-open and re-mark from the new price.
    pt.apply({"GLDx": 0.18, "USDC": 0.82}, {"GLDx": 120.0}, baseline(), SAFE)
    assert pt.entry_mark["GLDx"] == 120.0


def test_only_tilted_positions_tracked():
    pt = ProfitTaker(take_profit_pct=0.15)
    # SPYx at baseline (not an event tilt) is never marked or harvested.
    pt.apply({"SPYx": 0.20, "USDC": 0.80}, {"SPYx": 100.0}, baseline(), SAFE)
    assert "SPYx" not in pt.entry_mark


def test_integrated_in_risk_manager(universe, risk_config):
    from dataclasses import replace

    rc = replace(risk_config, take_profit_pct=0.15)
    mgr = RiskManager(rc, universe)
    base = universe.baseline_weights
    tilted = dict(base)
    tilted["GLDx"] = base["GLDx"] + 0.06   # event overweight
    prices = {t: 100.0 for t in universe.tickers}
    mgr.guard.update(100_000)

    mgr.apply(tilted, 100_000, prices=prices)                 # marks entry at 100
    prices["GLDx"] = 130.0                                    # +30%
    final, _ = mgr.apply(tilted, 100_000, prices=prices)      # should harvest
    assert "GLDx" in mgr.profit_taker.harvested
    assert final["GLDx"] <= base["GLDx"] + 1e-9               # trimmed to baseline
