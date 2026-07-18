"""TradingBot: the autonomous 24/7 loop tying all components together."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from bot.analyst import NewsAnalyst
from bot.broker import AlpacaBroker, Broker, PaperBroker
from bot.config import BotConfig
from bot.data import PriceFeed, daily_returns
from bot.execution_rules import TradeGovernor
from bot.risk import RiskManager
from bot.signals import GeopoliticalAnalyzer, SignalStore
from bot.sources import gather_posts
from bot.strategy import StrategyEngine
from bot.technicals import TechnicalAnalyzer, TechnicalSnapshot

log = logging.getLogger(__name__)


def build_broker(config: BotConfig) -> Broker:
    kind = config.broker.kind
    if kind == "coinbase":
        try:
            from bot.coinbase_broker import CoinbaseAgenticBroker

            if not config.secrets.get("CDP_API_KEY_ID"):
                raise RuntimeError("CDP_API_KEY_ID/CDP_API_KEY_SECRET not set")
            return CoinbaseAgenticBroker(
                universe=config.universe,
                wallet_name=config.broker.wallet_name,
                slippage_bps=config.broker.slippage_bps,
            )
        except (ImportError, RuntimeError, ValueError) as e:
            log.warning("Coinbase agentic wallet unavailable (%s) — paper mode", e)
    elif kind == "alpaca":
        return AlpacaBroker(
            api_key=config.secrets["ALPACA_API_KEY"],
            secret_key=config.secrets["ALPACA_SECRET_KEY"],
            paper=config.broker.alpaca_paper,
        )
    return PaperBroker(cash=config.broker.starting_cash, cost_bps=config.broker.cost_bps)


class TradingBot:
    def __init__(self, config: BotConfig, broker: Broker | None = None,
                 feed: PriceFeed | None = None):
        self.config = config
        self.broker = broker or build_broker(config)
        self.feed = feed or PriceFeed(
            {t: config.universe.yf_symbol(t) for t in config.universe.tickers}
        )
        self.analyzer = GeopoliticalAnalyzer()
        self.strategy = StrategyEngine(
            config.universe, config.risk.max_tilt, config.signals.half_life_hours
        )
        self.risk = RiskManager(config.risk, config.universe)
        self.store = SignalStore(
            config.signals.half_life_hours,
            config.signals.min_strength,
            config.signals.max_age_hours,
        )
        self.analyst = NewsAnalyst(
            config.analyst, config.universe,
            anthropic_api_key=config.secrets.get("ANTHROPIC_API_KEY"),
            notes_password=config.secrets.get("NOTES_IMAP_PASSWORD"),
        )
        self.governor = TradeGovernor(
            max_trades_per_day=config.execution.max_trades_per_day,
            market_hours_only=config.execution.market_hours_only,
            tz=config.execution.timezone,
            min_trade_notional=config.execution.min_trade_notional,
        )
        self.technician = TechnicalAnalyzer()

    def _execution_prices(self, fallback: dict[str, float]) -> dict[str, float]:
        """Prefer live onchain quotes (24/7) when the broker provides them."""
        quoter = getattr(self.broker, "latest_prices", None)
        if quoter is None:
            return fallback
        try:
            quotes = quoter()
            return {**fallback, **quotes} if quotes else fallback
        except Exception as e:
            log.warning("onchain quotes failed (%s); using history prices", e)
            return fallback

    def run_once(self) -> dict[str, float]:
        """One full cycle: ingest → analyze → target → risk → rebalance."""
        now = datetime.now(timezone.utc)

        posts = gather_posts(
            self.config.secrets.get("X_BEARER_TOKEN"),
            self.config.sources.x_accounts,
            self.config.sources.rss_feeds,
            rollcall_figures=self.config.sources.rollcall_figures,
            rollcall_base_url=self.config.sources.rollcall_base_url,
        )
        new_signals = [s for p in posts for s in self.analyzer.analyze(p)]
        added = self.store.add(new_signals)
        active = self.store.active(now)
        log.info("posts=%d new_signals=%d active_signals=%d", len(posts), added, len(active))
        for s in sorted(
            active, key=lambda s: -s.strength(now, self.config.signals.half_life_hours)
        )[:5]:
            log.info(
                "  [%s] %.2f from %s: %s",
                s.category.value,
                s.strength(now, self.config.signals.half_life_hours),
                s.source, s.text[:90],
            )

        prices_hist = self.feed.history(self.config.risk.vol_lookback_days + 10)
        latest = {t: float(prices_hist[t].iloc[-1]) for t in prices_hist.columns}
        prices = self._execution_prices(latest)
        snap = self.broker.snapshot(prices)
        equity = snap.equity

        targets = self.strategy.compute_targets(active, now)
        final, state = self.risk.apply(
            targets, equity, daily_returns(prices_hist), prices=prices
        )

        log.info(
            "equity=%.0f drawdown=%.2f%% exposure_scale=%.2f halted=%s",
            equity, state.drawdown * 100, state.exposure_scale, state.halted,
        )

        current_weights = {
            t: q * prices.get(t, 0.0) / equity if equity else 0.0
            for t, q in snap.positions.items()
        }
        allocated = [
            t for t, w in current_weights.items()
            if w > 0.001 and t != self.config.universe.safe_asset
        ]

        if self.config.analyst.enabled:
            self.analyst.report(
                now=now,
                posts=posts,
                events=self.strategy.category_strengths(active, now),
                current_weights=current_weights,
                target_weights=final,
                signals=active,
                technicals=self._technicals(allocated),
            )

        if state.halted:
            # Emergency flatten bypasses market hours and the trade budget.
            self.broker.rebalance(final, prices)
            return final
        to_trade = self.governor.select_orders(
            snap, final, prices, now,
            safe_asset=self.config.universe.safe_asset,
        )
        if to_trade:
            self.broker.rebalance(to_trade, prices)
        return final

    def _technicals(self, allocated: list[str]) -> list[TechnicalSnapshot] | None:
        """Past-hour technical/volume read on held positions (when any exist)."""
        if not allocated:
            return None
        try:
            return self.technician.snapshots(self.feed.intraday(allocated))
        except Exception as e:
            log.warning("technicals unavailable (%s)", e)
            return None

    def run_forever(self) -> None:
        interval = self.config.poll_interval_minutes * 60
        log.info("starting 24/7 autonomous loop (every %d min, broker=%s)",
                 self.config.poll_interval_minutes, type(self.broker).__name__)
        while True:
            try:
                self.run_once()
            except Exception:
                log.exception("cycle failed; retrying next interval")
            if self.risk.guard.halted:
                log.critical(
                    "trading halted at max drawdown — flat in %s until manual "
                    "reset (risk.guard.reset())", self.config.universe.safe_asset,
                )
            time.sleep(interval)
