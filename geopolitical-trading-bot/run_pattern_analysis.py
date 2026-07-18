#!/usr/bin/env python3
"""Signal pattern analysis: Trump posts from Roll Call vs the S&P 500.

Fetches Trump's post archive from Roll Call Factbase (falls back to the
bundled synthetic sample when offline), scores every post with the
geopolitical analyzer, and runs an event study of S&P 500 forward returns
after each event category against the index's unconditional baseline drift.

Output: printed summary + reports/pattern_analysis.md
"""

import argparse
import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from bot.config import load_config
from bot.pattern_analysis import EXPECTED_SPX_DIRECTION, PatternAnalyzer
from bot.signals import GeopoliticalAnalyzer, RawPost
from bot.sources import RollCallSource

logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
log = logging.getLogger("patterns")

HERE = Path(__file__).parent

# Trump's second term: won the 2024 election on Nov 5, 2024 (markets began
# repricing the next day); inaugurated Jan 20, 2025. Default the study window
# to the election result, when second-term-driven positioning started.
SECOND_TERM_START = date(2024, 11, 6)


def load_posts(config) -> list[RawPost]:
    posts = RollCallSource(
        config.sources.rollcall_figures, config.sources.rollcall_base_url
    ).fetch(limit_per_figure=200)
    if posts:
        log.info("using %d live posts from Roll Call Factbase", len(posts))
        return posts
    log.warning("Roll Call unreachable — using bundled SYNTHETIC sample posts")
    sample = json.loads((HERE / "data/sample_trump_posts.json").read_text())
    return [
        RawPost(
            text=p["text"],
            source=sample["source"],
            timestamp=datetime.fromisoformat(p["date"]).replace(
                hour=14, tzinfo=timezone.utc
            ),
        )
        for p in sample["posts"]
    ]


def load_spx(start, end) -> pd.Series:
    try:
        import yfinance as yf

        data = yf.download("^GSPC", start=start, end=end + timedelta(days=20),
                           interval="1d", auto_adjust=True, progress=False)["Close"]
        series = data.iloc[:, 0] if isinstance(data, pd.DataFrame) else data
        if len(series) > 30:
            log.info("using real S&P 500 data (%d bars)", len(series))
            return series
    except Exception as e:
        log.warning("yfinance unavailable (%s)", e)
    log.warning("using SYNTHETIC S&P 500 series — treat results as a demo only")
    return synthetic_spx(start, end)


def synthetic_spx(start, end, seed: int = 42) -> pd.Series:
    """Seeded random walk, used only when market data is unreachable."""
    dates = pd.bdate_range(start=start, end=end + timedelta(days=20))
    rng = np.random.default_rng(seed)
    rets = rng.normal(0.0003, 0.008, len(dates))
    return pd.Series(5000 * np.exp(np.cumsum(rets)), index=dates)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--since", default=SECOND_TERM_START.isoformat(),
        help="analyze posts on/after this date (YYYY-MM-DD); "
             f"default {SECOND_TERM_START} = start of Trump's second term",
    )
    args = parser.parse_args()
    since = date.fromisoformat(args.since)

    config = load_config(HERE / "config/config.yaml")
    posts = [p for p in load_posts(config) if p.timestamp.date() >= since]
    if not posts:
        log.error("no posts on/after %s — nothing to analyze", since)
        raise SystemExit(1)
    log.info("analyzing %d posts since %s (Trump's second term)", len(posts), since)

    stamps = [p.timestamp for p in posts]
    spx = load_spx(min(stamps).date(), max(stamps).date())

    report = PatternAnalyzer(GeopoliticalAnalyzer()).run(posts, spx)
    path = report.save(HERE / "reports/pattern_analysis.md")

    print("\n" + report.to_markdown())
    print(f"saved to {path}")
    print("\nPlaybook direction assumptions under test:")
    for cat, direction in EXPECTED_SPX_DIRECTION.items():
        print(f"  {cat.value:24s} S&P expected {'DOWN' if direction < 0 else 'UP'}")
