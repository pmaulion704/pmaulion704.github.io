from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from bot.pattern_analysis import HORIZONS, PatternAnalyzer
from bot.signals import EventCategory, RawPost

SOURCE = "rollcall:donald-trump"


def post(text, date_str):
    return RawPost(text=text, source=SOURCE,
                   timestamp=datetime.fromisoformat(date_str).replace(tzinfo=timezone.utc))


def make_spx(event_dates, crash_next_day=-0.02, drift=0.0005, days=120,
             start="2026-01-02"):
    """Flat-drift S&P that drops the day after each event date."""
    dates = pd.bdate_range(start=start, periods=days)
    rets = np.full(len(dates), drift)
    date_pos = {d.date(): i for i, d in enumerate(dates)}
    for ev in event_dates:
        pos = date_pos.get(pd.Timestamp(ev).date())
        if pos is not None and pos + 1 < len(dates):
            rets[pos + 1] = crash_next_day
    return pd.Series(5000 * np.exp(np.cumsum(rets)), index=dates)


TRADE_WAR_DATES = ["2026-01-06", "2026-02-03", "2026-03-03", "2026-04-07"]


@pytest.fixture
def trade_war_posts():
    return [post(f"Massive tariffs on China announced, trade war is ON! ({d})", d)
            for d in TRADE_WAR_DATES]


def test_events_collapse_per_day():
    analyzer = PatternAnalyzer()
    posts = [post("Tariffs now!", "2026-01-06"), post("More tariffs today!", "2026-01-06")]
    events = analyzer.extract_events(posts)
    assert len(events[events["category"] == EventCategory.TRADE_WAR]) == 1


def test_event_study_detects_negative_pattern(trade_war_posts):
    spx = make_spx(TRADE_WAR_DATES)
    report = PatternAnalyzer().run(trade_war_posts, spx)
    tw = next(p for p in report.patterns if p.category == EventCategory.TRADE_WAR)
    assert tw.n_events == len(TRADE_WAR_DATES)
    stat = tw.horizons[1]
    # Crash engineered the day after each event: strongly negative & abnormal.
    assert stat.mean_fwd < -0.015
    assert stat.mean_abnormal < -0.015
    assert stat.hit_rate == 1.0  # risk-off category expects DOWN — always hit
    assert stat.t_stat < -2


def test_baseline_drift_aligned(trade_war_posts):
    spx = make_spx(TRADE_WAR_DATES)
    report = PatternAnalyzer().run(trade_war_posts, spx)
    # Baseline 1d drift ~ +0.05% with a few engineered crash days mixed in.
    assert -0.002 < report.baseline_drift[1] < 0.002
    assert set(report.baseline_drift) == set(HORIZONS)


def test_deescalation_expects_up():
    dates = ["2026-01-06", "2026-02-03", "2026-03-03"]
    posts = [post("Historic peace deal signed! Ceasefire in effect.", d) for d in dates]
    spx = make_spx(dates, crash_next_day=+0.02)  # rallies after good news
    report = PatternAnalyzer().run(posts, spx)
    de = next(p for p in report.patterns if p.category == EventCategory.DEESCALATION)
    assert de.horizons[1].mean_abnormal > 0.015
    assert de.horizons[1].hit_rate == 1.0


def test_no_signals_yields_empty_report():
    posts = [post("Congratulations to the championship team on a great win!", "2026-01-06")]
    report = PatternAnalyzer().run(posts, make_spx([]))
    assert report.patterns == []
    assert report.n_signal_days == 0


def test_markdown_report(trade_war_posts, tmp_path):
    report = PatternAnalyzer().run(trade_war_posts, make_spx(TRADE_WAR_DATES))
    path = report.save(tmp_path / "pattern_analysis.md")
    text = path.read_text()
    assert "trade_war" in text
    assert "S&P 500 baseline drift" in text
    assert "| Category | Events |" in text
