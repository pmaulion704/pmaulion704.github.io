"""Event playbooks: how each geopolitical event category tilts the portfolio.

Values are unit tilts (direction and relative size), later scaled by
signal strength and the configured ``risk.max_tilt``. Positive = overweight
vs baseline, negative = underweight. The bot is long-only: underweights can
only reduce a position to zero, never short it.

Playbooks are keyed by canonical symbols. Universe assets subscribe to a
playbook symbol via their ``signal_key`` (e.g. the tokenized NVDAx sets
``signal_key: QQQ`` to follow tech risk-on/off tilts, GLDx follows GLD).
Playbook symbols with no subscribing asset in the universe are simply
ignored, so one playbook set serves both the ETF and tokenized universes.
"""

from __future__ import annotations

from bot.signals import EventCategory

PLAYBOOKS: dict[EventCategory, dict[str, float]] = {
    # Tariff threats: risk-off, China/EM hit hardest, safe havens + dollar bid.
    EventCategory.TRADE_WAR: {
        "FXI": -1.5, "EEM": -1.0, "EFA": -0.5, "SPY": -0.75, "QQQ": -0.75,
        "GLD": +1.0, "TLT": +0.5, "IEF": +0.5, "UUP": +0.5, "FXY": +0.25,
    },
    # Sanctions: supply-side energy risk, EM stress, mild safe-haven bid.
    EventCategory.SANCTIONS: {
        "USO": +1.0, "XLE": +0.75, "EEM": -0.75, "FXI": -0.5, "EFA": -0.25,
        "GLD": +0.5, "UUP": +0.25,
    },
    # Military escalation: classic flight to quality plus defense and oil.
    EventCategory.MILITARY_ESCALATION: {
        "GLD": +1.5, "ITA": +1.0, "TLT": +1.0, "USO": +0.75, "FXY": +0.5,
        "SPY": -1.0, "QQQ": -0.75, "EEM": -1.0, "EFA": -0.75,
    },
    # Energy supply shock: oil complex up, duration hurt by inflation fear.
    EventCategory.ENERGY_SHOCK: {
        "USO": +1.5, "XLE": +1.0, "GLD": +0.5,
        "TLT": -0.5, "SPY": -0.5, "QQQ": -0.5, "EFA": -0.25,
    },
    # Peace deals / tariff relief: risk-on, unwind the havens.
    EventCategory.DEESCALATION: {
        "SPY": +1.0, "QQQ": +0.75, "EEM": +1.0, "EFA": +0.75, "FXI": +0.75,
        "GLD": -1.0, "TLT": -0.5, "USO": -0.5, "ITA": -0.5, "UUP": -0.25,
    },
    # Presidents leaning on the central bank / talking the currency down.
    EventCategory.MONETARY_JAWBONING: {
        "GLD": +0.75, "UUP": -1.0, "IEF": +0.5, "FXY": +0.25, "SPY": +0.25,
    },
    # Coups, shutdowns, constitutional crises: modest broad risk-off.
    EventCategory.POLITICAL_INSTABILITY: {
        "GLD": +0.75, "TLT": +0.5, "FXY": +0.5, "SPY": -0.5, "EEM": -0.75,
    },
}
