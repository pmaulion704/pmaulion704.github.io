import pytest

from bot.broker import PaperBroker

PRICES = {"SPYx": 500.0, "GLDx": 200.0, "USDC": 1.0}


def test_rebalance_hits_target_weights():
    broker = PaperBroker(cash=100_000, cost_bps=0)
    broker.rebalance({"SPYx": 0.5, "GLDx": 0.3, "USDC": 0.2}, PRICES)
    snap = broker.snapshot(PRICES)
    assert snap.positions["SPYx"] * PRICES["SPYx"] / snap.equity == pytest.approx(0.5, abs=1e-6)
    assert snap.positions["GLDx"] * PRICES["GLDx"] / snap.equity == pytest.approx(0.3, abs=1e-6)


def test_costs_reduce_equity():
    broker = PaperBroker(cash=100_000, cost_bps=10)
    broker.rebalance({"SPYx": 1.0}, PRICES)
    # ~100k traded at 10bps one-way ≈ $100 cost
    assert broker.snapshot(PRICES).equity == pytest.approx(100_000 - 100, rel=0.01)


def test_equity_conserved_without_costs():
    broker = PaperBroker(cash=50_000, cost_bps=0)
    broker.rebalance({"SPYx": 0.6, "GLDx": 0.4}, PRICES)
    assert broker.snapshot(PRICES).equity == pytest.approx(50_000)
    broker.rebalance({"SPYx": 0.0, "GLDx": 0.0, "USDC": 1.0}, PRICES)
    assert broker.snapshot(PRICES).equity == pytest.approx(50_000)


def test_missing_price_raises():
    broker = PaperBroker(cash=10_000)
    with pytest.raises(KeyError):
        broker.rebalance({"UNKNOWN": 1.0}, PRICES)
