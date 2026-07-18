from bot.analyst import BUY, HOLD, SELL, NewsAnalyst
from bot.config import AnalystConfig, NotesSyncConfig
from bot.signals import EventCategory
from tests.conftest import NOW


def make_analyst(universe, tmp_path):
    return NewsAnalyst(
        AnalystConfig(
            reports_dir=str(tmp_path / "reports"),
            notes_sync=NotesSyncConfig(log_path=str(tmp_path / "reports/research_log.md")),
        ),
        universe,
        anthropic_api_key=None,  # force the offline rule-based narrative
    )


def test_buy_sell_hold_derived_from_weight_gaps(universe, tmp_path):
    analyst = make_analyst(universe, tmp_path)
    current = {"SPYx": 0.20, "GLDx": 0.10, "FXIx": 0.05}
    target = {"SPYx": 0.20, "GLDx": 0.15, "FXIx": 0.01, "USDC": 0.64}
    report = analyst.report(
        NOW, posts=[], events={EventCategory.TRADE_WAR: 0.8},
        current_weights=current, target_weights=target,
    )
    by_ticker = {r.ticker: r.action for r in report.recommendations}
    assert by_ticker["GLDx"] == BUY
    assert by_ticker["FXIx"] == SELL
    assert by_ticker["SPYx"] == HOLD
    assert "USDC" not in by_ticker  # cash is not a recommendation


def test_recommendations_cover_every_etf(universe, tmp_path):
    analyst = make_analyst(universe, tmp_path)
    report = analyst.report(NOW, [], {}, {}, universe.baseline_weights)
    tickers = {r.ticker for r in report.recommendations}
    assert tickers == set(universe.tickers) - {universe.safe_asset}


def test_report_persisted_as_markdown(universe, tmp_path):
    analyst = make_analyst(universe, tmp_path)
    analyst.report(NOW, [], {EventCategory.MILITARY_ESCALATION: 0.5},
                   {}, universe.baseline_weights)
    files = [f for f in (tmp_path / "reports").glob("*.md") if f.name != "research_log.md"]
    assert len(files) == 1
    text = files[0].read_text()
    assert "military_escalation" in text
    assert "| ETF | Action |" in text


def test_quiet_cycle_narrative(universe, tmp_path):
    analyst = make_analyst(universe, tmp_path)
    report = analyst.report(NOW, [], {}, universe.baseline_weights,
                            universe.baseline_weights)
    assert "No market-moving geopolitical events" in report.narrative
    assert all(r.action == HOLD for r in report.recommendations)
