"""Typed configuration loading and validation."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass(frozen=True)
class SignalConfig:
    half_life_hours: float = 12.0
    min_strength: float = 0.05
    max_age_hours: float = 72.0


@dataclass(frozen=True)
class NotesSyncConfig:
    enabled: bool = False
    imap_host: str = "imap.gmail.com"
    imap_port: int = 993
    imap_user: str = ""              # mail account whose Notes folder iOS shows
    folder: str = "Notes"
    note_title: str = "Geopolitical Trading Bot — Research Log"
    max_entries: int = 50            # oldest entries roll off the note
    log_path: str = "reports/research_log.md"


@dataclass(frozen=True)
class AnalystConfig:
    enabled: bool = True
    model: str = "claude-sonnet-5"
    reports_dir: str = "reports"
    notes_sync: NotesSyncConfig = NotesSyncConfig()


@dataclass(frozen=True)
class SourcesConfig:
    rollcall_figures: tuple[str, ...] = ("donald-trump",)
    rollcall_base_url: str = "https://rollcall.com/factbase"
    x_accounts: tuple[str, ...] = ()   # legacy/optional; needs X_BEARER_TOKEN
    rss_feeds: tuple[str, ...] = ()


@dataclass(frozen=True)
class AssetSpec:
    bucket: str
    name: str = ""
    signal_key: str = ""   # playbook key this asset responds to ("" = no event tilts)
    yf: str = ""           # symbol for price history (defaults to the ticker)
    token: str = ""        # onchain contract address on Base (Coinbase broker)
    decimals: int = 18     # token decimals (Coinbase broker)


@dataclass(frozen=True)
class UniverseConfig:
    safe_asset: str
    assets: dict[str, AssetSpec]
    baseline_weights: dict[str, float]  # ticker -> weight (sums to 1)

    @property
    def tickers(self) -> tuple[str, ...]:
        return tuple(self.assets)

    @property
    def buckets(self) -> dict[str, str]:
        return {t: spec.bucket for t, spec in self.assets.items()}

    def yf_symbol(self, ticker: str) -> str:
        return self.assets[ticker].yf or ticker

    def signal_key(self, ticker: str) -> str:
        return self.assets[ticker].signal_key or ticker


@dataclass(frozen=True)
class RiskConfig:
    max_drawdown: float = 0.10
    derisk_start: float = 0.05
    vol_target: float = 0.10
    vol_lookback_days: int = 63
    max_asset_weight: float = 0.10   # max 10% of capital at risk per position
    max_bucket_weight: float = 0.35
    min_holdings: int = 5
    max_tilt: float = 0.08
    # Winner cap (event-driven profit-taking): once an event-driven overweight
    # has gained this much from its entry mark, the catalyst is treated as
    # realized — the tilt is harvested back to baseline (gain banked in the
    # safe asset) and not re-entered on the same signal. 0 disables.
    take_profit_pct: float = 0.15


@dataclass(frozen=True)
class ExecutionConfig:
    max_trades_per_day: int = 3
    market_hours_only: bool = True      # orders only 9:30-16:00 ET, Mon-Fri
    timezone: str = "America/New_York"
    min_trade_notional: float = 100.0   # ignore gaps smaller than this ($)


@dataclass(frozen=True)
class BrokerConfig:
    kind: str = "paper"           # paper | coinbase | alpaca
    starting_cash: float = 100_000.0
    cost_bps: float = 5.0
    slippage_bps: int = 100       # max slippage for onchain swaps
    wallet_name: str = "geo-trading-bot"
    alpaca_paper: bool = True


@dataclass(frozen=True)
class BotConfig:
    poll_interval_minutes: int
    signals: SignalConfig
    sources: SourcesConfig
    universe: UniverseConfig
    risk: RiskConfig
    broker: BrokerConfig
    analyst: AnalystConfig = AnalystConfig()
    execution: ExecutionConfig = ExecutionConfig()
    secrets: dict[str, str] = field(default_factory=dict)


def _validate(cfg: BotConfig) -> None:
    u, r = cfg.universe, cfg.risk
    if u.safe_asset not in u.assets:
        raise ValueError(f"safe_asset {u.safe_asset!r} must be in the universe")
    unknown = set(u.baseline_weights) - set(u.assets)
    if unknown:
        raise ValueError(f"baseline_weights has tickers outside the universe: {unknown}")
    total = sum(u.baseline_weights.values())
    if abs(total - 1.0) > 1e-6:
        raise ValueError(f"baseline_weights must sum to 1, got {total:.6f}")
    if any(w < 0 for w in u.baseline_weights.values()):
        raise ValueError("baseline_weights must be non-negative (long-only bot)")
    if not 0 < r.max_drawdown < 1:
        raise ValueError("risk.max_drawdown must be in (0, 1)")
    if not 0 < r.derisk_start < r.max_drawdown:
        raise ValueError("risk.derisk_start must be in (0, max_drawdown)")
    if cfg.broker.kind not in ("paper", "coinbase", "alpaca"):
        raise ValueError(f"unknown broker.kind {cfg.broker.kind!r}")
    if cfg.execution.max_trades_per_day < 1:
        raise ValueError("execution.max_trades_per_day must be >= 1")


def load_config(path: str | Path) -> BotConfig:
    raw = yaml.safe_load(Path(path).read_text())

    uni = raw["universe"]
    cfg = BotConfig(
        poll_interval_minutes=int(raw.get("poll_interval_minutes", 15)),
        signals=SignalConfig(**raw.get("signals", {})),
        sources=SourcesConfig(
            rollcall_figures=tuple(
                raw.get("sources", {}).get("rollcall", {}).get("figures", ["donald-trump"])
            ),
            rollcall_base_url=raw.get("sources", {}).get("rollcall", {}).get(
                "base_url", "https://rollcall.com/factbase"
            ),
            x_accounts=tuple(raw.get("sources", {}).get("x_accounts", [])),
            rss_feeds=tuple(raw.get("sources", {}).get("rss_feeds", [])),
        ),
        universe=UniverseConfig(
            safe_asset=uni["safe_asset"],
            assets={t: AssetSpec(**spec) for t, spec in uni["assets"].items()},
            baseline_weights={t: float(w) for t, w in uni["baseline_weights"].items()},
        ),
        risk=RiskConfig(**raw.get("risk", {})),
        broker=BrokerConfig(**raw.get("broker", {})),
        analyst=AnalystConfig(
            notes_sync=NotesSyncConfig(**(raw.get("analyst", {}).pop("notes_sync", {}) or {})),
            **raw.get("analyst", {}),
        ),
        execution=ExecutionConfig(**raw.get("execution", {})),
        secrets={
            k: v
            for k in (
                "X_BEARER_TOKEN",
                "ANTHROPIC_API_KEY",
                "NOTES_IMAP_PASSWORD",
                "ALPACA_API_KEY",
                "ALPACA_SECRET_KEY",
                "CDP_API_KEY_ID",
                "CDP_API_KEY_SECRET",
                "CDP_WALLET_SECRET",
            )
            if (v := os.environ.get(k))
        },
    )
    _validate(cfg)
    return cfg
