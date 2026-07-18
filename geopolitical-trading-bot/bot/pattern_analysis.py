"""Signal pattern analysis: Trump posts (Roll Call) vs the S&P 500 baseline.

An event study over analyzer-scored posts. For every geopolitical event
category it measures what the S&P 500 did in the days after Trump posts of
that category fired, and aligns it against the index's unconditional
baseline drift over the same period:

    abnormal return(h) = mean S&P return over h days following events
                         − mean S&P return over ALL h-day windows (baseline)

Also reported per category: event count, average signal intensity, hit rate
(share of events where the S&P moved in the direction the playbook expects),
and a t-statistic on the abnormal mean. This is the evidence layer for the
playbook tilts — categories with no measurable S&P footprint deserve smaller
tilts, and vice versa.

Multiple posts of one category on the same day collapse into a single event
(intensity = max) so clustered posting doesn't inflate the sample.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd

from bot.signals import EventCategory, GeopoliticalAnalyzer, RawPost

log = logging.getLogger(__name__)

HORIZONS = (1, 3, 5, 10)  # trading days after the event

# Direction the playbooks implicitly bet the S&P moves after each category.
EXPECTED_SPX_DIRECTION: dict[EventCategory, int] = {
    EventCategory.TRADE_WAR: -1,
    EventCategory.SANCTIONS: -1,
    EventCategory.MILITARY_ESCALATION: -1,
    EventCategory.ENERGY_SHOCK: -1,
    EventCategory.POLITICAL_INSTABILITY: -1,
    EventCategory.DEESCALATION: +1,
    EventCategory.MONETARY_JAWBONING: +1,
}


@dataclass(frozen=True)
class HorizonStat:
    mean_fwd: float        # mean S&P return over the horizon after events
    mean_abnormal: float   # minus the unconditional baseline drift
    hit_rate: float        # share of events moving in the expected direction
    t_stat: float          # significance of the abnormal mean


@dataclass(frozen=True)
class CategoryPattern:
    category: EventCategory
    n_events: int
    avg_intensity: float
    horizons: dict[int, HorizonStat]


@dataclass
class PatternReport:
    generated: datetime
    n_posts: int
    n_signal_days: int
    period: tuple[datetime, datetime]
    baseline_drift: dict[int, float]   # unconditional mean h-day S&P return
    patterns: list[CategoryPattern] = field(default_factory=list)

    def to_markdown(self) -> str:
        lines = [
            "# Signal pattern analysis — Trump posts (Roll Call) vs S&P 500",
            "",
            f"Generated {self.generated:%Y-%m-%d %H:%M UTC} · {self.n_posts} posts "
            f"scanned · {self.n_signal_days} event-days · sample "
            f"{self.period[0]:%Y-%m-%d} → {self.period[1]:%Y-%m-%d}",
            "",
            "S&P 500 baseline drift (unconditional mean over all windows): "
            + ", ".join(f"{h}d {self.baseline_drift[h]:+.2%}" for h in HORIZONS),
            "",
            "| Category | Events | Avg intensity | "
            + " | ".join(f"{h}d abn. (hit / t)" for h in HORIZONS) + " |",
            "|---|---|---|" + "---|" * len(HORIZONS),
        ]
        for p in self.patterns:
            cells = " | ".join(
                f"{s.mean_abnormal:+.2%} ({s.hit_rate:.0%} / {s.t_stat:+.1f})"
                for s in (p.horizons[h] for h in HORIZONS)
            )
            lines.append(
                f"| {p.category.value} | {p.n_events} | {p.avg_intensity:.2f} | {cells} |"
            )
        lines += [
            "",
            "Reading: *abn.* is the mean S&P move after events minus baseline drift; "
            "*hit* is how often the move matched the playbook's expected direction "
            "(risk-off categories expect down, de-escalation expects up); *t* is the "
            "t-statistic of the abnormal mean. Small event counts make individual "
            "rows unreliable — treat |t| < 2 as noise.",
            "",
        ]
        return "\n".join(lines)

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_markdown())
        return path


class PatternAnalyzer:
    def __init__(self, analyzer: GeopoliticalAnalyzer | None = None):
        self.analyzer = analyzer or GeopoliticalAnalyzer()

    def extract_events(self, posts: list[RawPost]) -> pd.DataFrame:
        """One row per (date, category): the day's strongest signal of that kind."""
        rows = [
            {"date": s.timestamp.date(), "category": s.category, "intensity": s.intensity}
            for post in posts
            for s in self.analyzer.analyze(post)
        ]
        if not rows:
            return pd.DataFrame(columns=["date", "category", "intensity"])
        return (
            pd.DataFrame(rows)
            .groupby(["date", "category"], as_index=False, sort=False)["intensity"].max()
        )

    def run(self, posts: list[RawPost], spx: pd.Series) -> PatternReport:
        """``spx``: daily S&P 500 closes indexed by date, oldest first."""
        spx = spx.dropna().sort_index()
        spx.index = pd.to_datetime(spx.index).date
        events = self.extract_events(posts)

        baseline = {
            h: float((spx.shift(-h) / spx - 1.0).dropna().mean()) for h in HORIZONS
        }

        patterns = []
        positions = {d: i for i, d in enumerate(spx.index)}
        dates = list(spx.index)
        for category in EventCategory:
            cat_events = events[events["category"] == category]
            if cat_events.empty:
                continue
            fwd: dict[int, list[float]] = {h: [] for h in HORIZONS}
            for _, ev in cat_events.iterrows():
                pos = positions.get(ev["date"])
                if pos is None:  # weekend/holiday: next trading day
                    later = [i for i, d in enumerate(dates) if d >= ev["date"]]
                    pos = later[0] if later else None
                if pos is None:
                    continue
                for h in HORIZONS:
                    if pos + h < len(spx):
                        fwd[h].append(float(spx.iloc[pos + h] / spx.iloc[pos] - 1.0))
            if not fwd[HORIZONS[0]]:
                continue
            expected = EXPECTED_SPX_DIRECTION.get(category, -1)
            horizons = {}
            for h in HORIZONS:
                rets = pd.Series(fwd[h])
                if rets.empty:
                    horizons[h] = HorizonStat(0.0, 0.0, 0.0, 0.0)
                    continue
                abnormal = rets - baseline[h]
                std = float(abnormal.std(ddof=1)) if len(abnormal) > 1 else 0.0
                horizons[h] = HorizonStat(
                    mean_fwd=float(rets.mean()),
                    mean_abnormal=float(abnormal.mean()),
                    hit_rate=float((abnormal * expected > 0).mean()),
                    t_stat=(
                        float(abnormal.mean() / (std / math.sqrt(len(abnormal))))
                        if std > 0 else 0.0
                    ),
                )
            patterns.append(
                CategoryPattern(
                    category=category,
                    n_events=len(fwd[HORIZONS[0]]),
                    avg_intensity=float(cat_events["intensity"].mean()),
                    horizons=horizons,
                )
            )
        patterns.sort(key=lambda p: -p.n_events)

        timestamps = [p.timestamp for p in posts] or [datetime.utcnow()]
        return PatternReport(
            generated=datetime.utcnow(),
            n_posts=len(posts),
            n_signal_days=int(events["date"].nunique()) if not events.empty else 0,
            period=(min(timestamps), max(timestamps)),
            baseline_drift=baseline,
            patterns=patterns,
        )
