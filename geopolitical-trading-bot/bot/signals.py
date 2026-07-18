"""Geopolitical signal model and lexicon-based analyzer.

The analyzer is deliberately transparent: a keyword lexicon per event category,
an intensity heuristic (superlatives, caps, exclamation), and a per-source
credibility weight. Every scored signal can be traced back to the exact words
that triggered it, which matters when real money moves on the output.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum


class EventCategory(Enum):
    TRADE_WAR = "trade_war"
    SANCTIONS = "sanctions"
    MILITARY_ESCALATION = "military_escalation"
    ENERGY_SHOCK = "energy_shock"
    DEESCALATION = "deescalation"
    MONETARY_JAWBONING = "monetary_jawboning"
    POLITICAL_INSTABILITY = "political_instability"


# category -> [(regex, base intensity contribution)]
LEXICON: dict[EventCategory, list[tuple[str, float]]] = {
    EventCategory.TRADE_WAR: [
        (r"\btariffs?\b", 0.5),
        (r"\btrade (war|deal|barriers?|deficit)\b", 0.4),
        (r"\b(import|export) (dut(y|ies)|bans?|restrictions?)\b", 0.4),
        (r"\bdecoupl\w+\b", 0.3),
        (r"\breciprocal\b", 0.2),
        (r"\bdumping\b", 0.2),
    ],
    EventCategory.SANCTIONS: [
        (r"\bsanction\w*\b", 0.5),
        (r"\bembargo\w*\b", 0.5),
        (r"\basset freez\w+\b", 0.4),
        (r"\bexport controls?\b", 0.4),
        (r"\bblacklist\w*\b", 0.3),
        (r"\bswift\b.*\b(ban|cut|remov)\w*", 0.4),
    ],
    EventCategory.MILITARY_ESCALATION: [
        (r"\b(air|missile|drone) strikes?\b", 0.6),
        (r"\binvasion?\w*\b", 0.6),
        (r"\bmobiliz\w+\b", 0.4),
        (r"\btroops?\b", 0.3),
        (r"\b(attack|bomb|shell)\w*\b", 0.5),
        (r"\bwar\b", 0.3),
        (r"\bnuclear\b", 0.5),
        (r"\bmilitary (action|operation|response)\b", 0.5),
        (r"\bretaliat\w+\b", 0.4),
    ],
    EventCategory.ENERGY_SHOCK: [
        (r"\boil (embargo|supply|shock|price)\w*\b", 0.5),
        (r"\bopec\b", 0.4),
        (r"\bstrait of hormuz\b", 0.6),
        (r"\bpipeline\w*\b", 0.3),
        (r"\b(gas|crude|energy) (cut|halt|disruption)\w*\b", 0.5),
        (r"\bproduction cuts?\b", 0.4),
    ],
    EventCategory.DEESCALATION: [
        (r"\bceasefire\b", 0.6),
        (r"\bpeace (deal|talks?|agreement|plan)\b", 0.5),
        (r"\b(historic|great|new) (deal|agreement)\b", 0.4),
        (r"\bnegotiat\w+\b", 0.3),
        (r"\b(lift|eas|remov)\w* (sanctions?|tariffs?)\b", 0.5),
        (r"\bde-?escalat\w+\b", 0.5),
        (r"\btruce\b", 0.5),
        (r"\bdiplomatic (breakthrough|progress)\b", 0.4),
    ],
    EventCategory.MONETARY_JAWBONING: [
        (r"\b(fed|federal reserve)\b.*\b(cut|rais|lower|hik)\w*", 0.4),
        (r"\binterest rates?\b", 0.3),
        (r"\b(weak|strong|devalu)\w* (dollar|currency|yuan|euro)\b", 0.4),
        (r"\bcurrency manipulat\w+\b", 0.4),
        (r"\bquantitative easing\b", 0.3),
    ],
    EventCategory.POLITICAL_INSTABILITY: [
        (r"\bcoup\b", 0.6),
        (r"\bmartial law\b", 0.6),
        (r"\bimpeach\w+\b", 0.4),
        (r"\b(rigged|stolen) election\w*\b", 0.4),
        (r"\bresign\w+\b", 0.3),
        (r"\bgovernment shutdown\b", 0.4),
        (r"\bconstitutional crisis\b", 0.5),
    ],
}

# Heads of state and senior officials carry more market-moving weight.
SOURCE_CREDIBILITY: dict[str, float] = {
    "rollcall:donald-trump": 1.0,   # Roll Call Factbase archive of Trump posts
    "realdonaldtrump": 1.0,
    "potus": 1.0,
    "whitehouse": 0.9,
    "secrubio": 0.8,
    "kremlinrussia_e": 0.9,
    "zelenskyyua": 0.85,
    "emmanuelmacron": 0.8,
    "bundeskanzler": 0.8,
    "narendramodi": 0.8,
    "mfa_china": 0.85,
}
DEFAULT_CREDIBILITY = 0.4  # news feeds, unknown accounts

_INTENSIFIERS = re.compile(
    r"\b(immediately|massive|total|100%|unprecedented|catastrophic|"
    r"devastating|imminent|emergency|never before|biggest ever)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class RawPost:
    text: str
    source: str                 # account handle or feed name
    timestamp: datetime
    url: str = ""


@dataclass(frozen=True)
class Signal:
    category: EventCategory
    intensity: float            # 0..1, from lexicon hits + intensifiers
    credibility: float          # 0..1, from source
    timestamp: datetime
    source: str
    text: str
    matched: tuple[str, ...] = field(default=())

    def strength(self, now: datetime, half_life_hours: float) -> float:
        """Decayed, credibility-weighted strength in [0, 1]."""
        age_h = max(0.0, (now - self.timestamp).total_seconds() / 3600.0)
        decay = math.exp(-math.log(2) * age_h / half_life_hours)
        return self.intensity * self.credibility * decay


class GeopoliticalAnalyzer:
    """Turns raw posts into scored geopolitical signals."""

    def __init__(self, min_intensity: float = 0.2):
        self.min_intensity = min_intensity
        self._compiled = {
            cat: [(re.compile(pat, re.IGNORECASE), w) for pat, w in pats]
            for cat, pats in LEXICON.items()
        }

    def credibility(self, source: str) -> float:
        return SOURCE_CREDIBILITY.get(source.lstrip("@").lower(), DEFAULT_CREDIBILITY)

    def _intensity_boost(self, text: str) -> float:
        boost = 0.15 * len(_INTENSIFIERS.findall(text))
        letters = [c for c in text if c.isalpha()]
        if letters and sum(c.isupper() for c in letters) / len(letters) > 0.5:
            boost += 0.15  # shouting
        boost += 0.05 * min(text.count("!"), 3)
        return boost

    def analyze(self, post: RawPost) -> list[Signal]:
        signals = []
        boost = self._intensity_boost(post.text)
        for cat, patterns in self._compiled.items():
            hits = [(rx.pattern, w) for rx, w in patterns if rx.search(post.text)]
            if not hits:
                continue
            intensity = min(1.0, sum(w for _, w in hits) + boost)
            if intensity < self.min_intensity:
                continue
            signals.append(
                Signal(
                    category=cat,
                    intensity=intensity,
                    credibility=self.credibility(post.source),
                    timestamp=post.timestamp,
                    source=post.source,
                    text=post.text,
                    matched=tuple(p for p, _ in hits),
                )
            )
        return signals


class SignalStore:
    """Keeps active signals, pruning stale and negligible ones."""

    def __init__(self, half_life_hours: float, min_strength: float, max_age_hours: float):
        self.half_life_hours = half_life_hours
        self.min_strength = min_strength
        self.max_age_hours = max_age_hours
        self._signals: list[Signal] = []
        self._seen: set[tuple[str, str]] = set()

    def add(self, signals: list[Signal]) -> int:
        added = 0
        for s in signals:
            key = (s.source, s.text[:140])
            if key in self._seen:
                continue
            self._seen.add(key)
            self._signals.append(s)
            added += 1
        return added

    def active(self, now: datetime | None = None) -> list[Signal]:
        now = now or datetime.now(timezone.utc)
        self._signals = [
            s
            for s in self._signals
            if (now - s.timestamp).total_seconds() / 3600.0 <= self.max_age_hours
            and s.strength(now, self.half_life_hours) >= self.min_strength
        ]
        return list(self._signals)
