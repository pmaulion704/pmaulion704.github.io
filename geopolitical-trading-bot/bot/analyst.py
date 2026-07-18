"""Analyst subagent: scans the hour's news and writes a buy/sell/hold report.

Runs once per cycle after the strategy computes targets. Recommendations are
derived deterministically from the gap between current holdings and the
risk-adjusted target weights, so the report always reflects what the bot is
actually about to do. When ANTHROPIC_API_KEY is set, a Claude model writes
the narrative brief on top of those facts; otherwise a rule-based narrative
is generated, so the subagent works offline too.

Each report is logged and saved as markdown under ``analyst.reports_dir``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from bot.config import AnalystConfig, UniverseConfig
from bot.notes_sync import AppleNotesSync
from bot.signals import EventCategory, RawPost, Signal
from bot.technicals import TechnicalSnapshot

log = logging.getLogger(__name__)

BUY, SELL, HOLD = "BUY", "SELL", "HOLD"
ACTION_THRESHOLD = 0.01  # weight gap that turns a HOLD into a BUY/SELL


@dataclass(frozen=True)
class Recommendation:
    ticker: str
    action: str          # BUY | SELL | HOLD
    current_weight: float
    target_weight: float
    rationale: str


@dataclass(frozen=True)
class AnalystReport:
    timestamp: datetime
    posts_scanned: int
    events: dict[EventCategory, float]      # active category -> strength
    recommendations: list[Recommendation]
    narrative: str
    technicals: list[TechnicalSnapshot] | None = None  # set when capital is allocated

    def to_markdown(self) -> str:
        lines = [
            f"# Geopolitical analyst report — {self.timestamp:%Y-%m-%d %H:%M UTC}",
            "",
            f"Scanned **{self.posts_scanned}** posts/headlines this cycle.",
            "",
            "## Active geopolitical events",
        ]
        if self.events:
            lines += [
                f"- **{cat.value}**: strength {strength:.2f}"
                for cat, strength in sorted(self.events.items(), key=lambda kv: -kv[1])
            ]
        else:
            lines.append("- none — holding the diversified baseline")
        lines += ["", "## Recommendations (ETFs only)", "",
                  "| ETF | Action | Current | Target | Rationale |",
                  "|---|---|---|---|---|"]
        lines += [
            f"| {r.ticker} | **{r.action}** | {r.current_weight:.1%} "
            f"| {r.target_weight:.1%} | {r.rationale} |"
            for r in self.recommendations
        ]
        if self.technicals:
            lines += ["", "## Technicals & volume — past hour (allocated positions)", "",
                      "| ETF | Price | 1h Δ | RSI(14) | Trend | 1h volume | Rel. volume |",
                      "|---|---|---|---|---|---|---|"]
            lines += [
                f"| {t.ticker} | {t.last_price:,.2f} | {t.change_1h:+.2%} "
                f"| {t.rsi_14:.0f} | {'above' if t.above_sma50 else 'below'} SMA50 "
                f"| {t.volume_1h:,.0f} | {t.rel_volume:.1f}x |"
                for t in self.technicals
            ]
        lines += ["", "## Analyst brief", "", self.narrative, ""]
        return "\n".join(lines)


class NewsAnalyst:
    def __init__(self, config: AnalystConfig, universe: UniverseConfig,
                 anthropic_api_key: str | None = None,
                 notes_password: str | None = None,
                 notes_sync: AppleNotesSync | None = None):
        self.config = config
        self.universe = universe
        self.anthropic_api_key = anthropic_api_key
        self.notes = notes_sync or AppleNotesSync(config.notes_sync, notes_password)

    # -- recommendations (deterministic) ------------------------------------

    def _recommend(
        self, current: dict[str, float], target: dict[str, float],
        events: dict[EventCategory, float],
    ) -> list[Recommendation]:
        recs = []
        drivers = ", ".join(c.value for c in events) or "no active events"
        for ticker in self.universe.tickers:
            if ticker == self.universe.safe_asset:
                continue
            cur, tgt = current.get(ticker, 0.0), target.get(ticker, 0.0)
            gap = tgt - cur
            if gap > ACTION_THRESHOLD:
                action, why = BUY, f"target above current ({drivers})"
            elif gap < -ACTION_THRESHOLD:
                action, why = SELL, f"target below current ({drivers})"
            else:
                action, why = HOLD, "within tolerance of target"
            recs.append(Recommendation(ticker, action, cur, tgt, why))
        order = {BUY: 0, SELL: 1, HOLD: 2}
        recs.sort(key=lambda r: (order[r.action], -abs(r.target_weight - r.current_weight)))
        return recs

    # -- narrative -----------------------------------------------------------

    def _rule_based_narrative(
        self, events: dict[EventCategory, float], recs: list[Recommendation]
    ) -> str:
        if not events:
            return ("No market-moving geopolitical events detected this cycle. "
                    "Maintaining the diversified baseline allocation.")
        top = max(events, key=events.get)
        buys = [r.ticker for r in recs if r.action == BUY]
        sells = [r.ticker for r in recs if r.action == SELL]
        parts = [f"Dominant event this cycle: {top.value} (strength {events[top]:.2f})."]
        if buys:
            parts.append(f"Accumulating {', '.join(buys)}.")
        if sells:
            parts.append(f"Reducing {', '.join(sells)}.")
        parts.append("All changes remain inside the 10% max-drawdown budget and "
                     "diversification caps.")
        return " ".join(parts)

    def _claude_narrative(
        self, posts: list[RawPost], events: dict[EventCategory, float],
        recs: list[Recommendation],
        technicals: list[TechnicalSnapshot] | None = None,
    ) -> str | None:
        if not self.anthropic_api_key:
            return None
        try:
            import anthropic
        except ImportError:
            log.info("anthropic SDK not installed — using rule-based narrative")
            return None
        headlines = "\n".join(f"- [{p.source}] {p.text[:200]}" for p in posts[:40])
        table = "\n".join(
            f"- {r.ticker}: {r.action} (current {r.current_weight:.1%} -> "
            f"target {r.target_weight:.1%})" for r in recs
        )
        event_lines = "\n".join(f"- {c.value}: {s:.2f}" for c, s in events.items()) or "- none"
        ta_lines = "\n".join(f"- {t.one_liner()}" for t in technicals or []) or "- n/a"
        try:
            client = anthropic.Anthropic(api_key=self.anthropic_api_key)
            msg = client.messages.create(
                model=self.config.model,
                max_tokens=600,
                system=(
                    "You are the analyst subagent of an autonomous ETF trading bot. "
                    "Write a concise (<200 words) market brief for the log: what "
                    "happened geopolitically this hour, why the bot is making these "
                    "ETF moves, and key risks. Factual, no hype, no advice disclaimer."
                ),
                messages=[{
                    "role": "user",
                    "content": (
                        f"Headlines scanned this hour:\n{headlines or '- none'}\n\n"
                        f"Detected event strengths:\n{event_lines}\n\n"
                        f"Past-hour technicals of held positions:\n{ta_lines}\n\n"
                        f"Planned ETF actions:\n{table}"
                    ),
                }],
            )
            return "".join(b.text for b in msg.content if b.type == "text").strip()
        except Exception as e:
            log.warning("Claude narrative failed (%s) — using rule-based narrative", e)
            return None

    # -- entry point -----------------------------------------------------------

    def report(
        self,
        now: datetime,
        posts: list[RawPost],
        events: dict[EventCategory, float],
        current_weights: dict[str, float],
        target_weights: dict[str, float],
        signals: list[Signal] | None = None,
        technicals: list[TechnicalSnapshot] | None = None,
    ) -> AnalystReport:
        recs = self._recommend(current_weights, target_weights, events)
        narrative = (
            self._claude_narrative(posts, events, recs, technicals)
            or self._rule_based_narrative(events, recs)
        )
        report = AnalystReport(
            timestamp=now,
            posts_scanned=len(posts),
            events=dict(events),
            recommendations=recs,
            narrative=narrative,
            technicals=technicals,
        )
        self._persist(report)
        try:
            self.notes.add_entry(self._log_entry(report))
        except Exception as e:
            log.warning("could not update research log: %s", e)
        for r in recs:
            if r.action != HOLD:
                log.info("analyst: %s %s (%.1f%% -> %.1f%%)", r.action, r.ticker,
                         r.current_weight * 100, r.target_weight * 100)
        return report

    @staticmethod
    def _log_entry(report: AnalystReport) -> str:
        """Condensed running-log entry for the iOS Notes research log."""
        lines = [f"## {report.timestamp:%Y-%m-%d %H:%M UTC}"]
        if report.events:
            lines.append("Events: " + ", ".join(
                f"{c.value} ({s:.2f})"
                for c, s in sorted(report.events.items(), key=lambda kv: -kv[1])
            ))
        else:
            lines.append("Events: none — quiet cycle")
        moves = [f"{r.action} {r.ticker} ({r.current_weight:.0%}->{r.target_weight:.0%})"
                 for r in report.recommendations if r.action != HOLD]
        lines.append("Actions: " + (", ".join(moves) if moves else "HOLD across the board"))
        for t in report.technicals or []:
            lines.append(f"- {t.one_liner()}")
        lines.append(f"Brief: {report.narrative}")
        return "\n".join(lines)

    def _persist(self, report: AnalystReport) -> None:
        try:
            out = Path(self.config.reports_dir)
            out.mkdir(parents=True, exist_ok=True)
            path = out / f"{report.timestamp:%Y-%m-%d_%H%M}.md"
            path.write_text(report.to_markdown())
            log.info("analyst report written to %s", path)
        except OSError as e:
            log.warning("could not persist analyst report: %s", e)
