from datetime import datetime, timedelta, timezone

from bot.broker import AccountSnapshot
from bot.execution_rules import TradeGovernor

# 2026-07-08 is a Wednesday; 14:00 UTC = 10:00 ET (EDT, market open)
OPEN = datetime(2026, 7, 8, 14, 0, tzinfo=timezone.utc)
CLOSED_NIGHT = datetime(2026, 7, 8, 2, 0, tzinfo=timezone.utc)   # 22:00 ET Tue
SATURDAY = datetime(2026, 7, 11, 15, 0, tzinfo=timezone.utc)

PRICES = {"SPYx": 100.0, "GLDx": 100.0, "TLTx": 100.0, "QQQx": 100.0, "USDC": 1.0}


def snapshot(equity=100_000.0):
    return AccountSnapshot(equity=equity, cash=equity, positions={})


def targets(**weights):
    return dict(weights)


def test_market_hours_detection():
    gov = TradeGovernor()
    assert gov.is_market_open(OPEN)
    assert not gov.is_market_open(CLOSED_NIGHT)
    assert not gov.is_market_open(SATURDAY)


def test_no_orders_outside_market_hours():
    gov = TradeGovernor()
    out = gov.select_orders(snapshot(), targets(SPYx=0.1), PRICES, CLOSED_NIGHT, "USDC")
    assert out is None


def test_emergency_flatten_ignores_all_gates():
    gov = TradeGovernor(max_trades_per_day=0 + 1)
    gov._trades_today, gov._day = 99, SATURDAY.date()  # budget gone AND weekend
    out = gov.select_orders(
        snapshot(), targets(USDC=1.0, SPYx=0.0), PRICES, SATURDAY, "USDC", emergency=True
    )
    assert out == {"USDC": 1.0, "SPYx": 0.0}


def test_max_three_trades_per_day():
    gov = TradeGovernor(max_trades_per_day=3)
    tgt = targets(SPYx=0.10, GLDx=0.09, TLTx=0.08, QQQx=0.07, USDC=0.66)
    out = gov.select_orders(snapshot(), tgt, PRICES, OPEN, "USDC")
    # Only the 3 largest gaps trade; the smallest waits.
    assert set(out) == {"SPYx", "GLDx", "TLTx"}
    # Budget is now exhausted for the day.
    assert gov.select_orders(snapshot(), tgt, PRICES, OPEN + timedelta(hours=1), "USDC") is None


def test_budget_resets_next_day():
    gov = TradeGovernor(max_trades_per_day=3)
    tgt = targets(SPYx=0.10, USDC=0.90)
    gov.select_orders(snapshot(), tgt, PRICES, OPEN, "USDC")
    next_day = OPEN + timedelta(days=1)
    assert gov.select_orders(snapshot(), tgt, PRICES, next_day, "USDC") == {"SPYx": 0.10}


def test_small_gaps_do_not_consume_budget():
    gov = TradeGovernor(max_trades_per_day=3, min_trade_notional=100.0)
    snap = snapshot(equity=100_000)
    out = gov.select_orders(snap, targets(SPYx=0.0005), PRICES, OPEN, "USDC")  # $50 gap
    assert out is None
    assert gov.trades_remaining(OPEN) == 3


def test_safe_asset_leg_is_not_a_trade():
    gov = TradeGovernor(max_trades_per_day=3)
    out = gov.select_orders(
        snapshot(), targets(SPYx=0.10, USDC=0.90), PRICES, OPEN, "USDC"
    )
    assert out == {"SPYx": 0.10}
