"""Coinbase agentic wallet broker: 24/7 tokenized-equity trading on Base.

Uses the Coinbase Developer Platform (CDP) SDK — the wallet infrastructure
behind Agentic Wallets. Private keys live in Coinbase's secure enclave, never
in this process; the bot only signs swap intents through the SDK. Swaps are
aggregator-routed token<->USDC trades on Base.

Requirements:
  pip install cdp-sdk
  env: CDP_API_KEY_ID, CDP_API_KEY_SECRET, CDP_WALLET_SECRET

Every asset traded here must have a ``token`` contract address configured in
config.yaml. VERIFY each address against the issuer's official documentation
before funding the wallet — a wrong address means buying a worthless or
malicious token. Consider also setting spend permissions / session caps on
the agentic wallet itself as a second, platform-level guardrail under the
bot's own risk layer.
"""

from __future__ import annotations

import asyncio
import logging
from decimal import Decimal

from bot.broker import AccountSnapshot, Broker
from bot.config import UniverseConfig

log = logging.getLogger(__name__)

BASE_NETWORK = "base"


class CoinbaseAgenticBroker(Broker):
    def __init__(
        self,
        universe: UniverseConfig,
        wallet_name: str = "geo-trading-bot",
        slippage_bps: int = 100,
    ):
        try:
            import cdp  # noqa: F401
        except ImportError as e:
            raise ImportError(
                "CoinbaseAgenticBroker requires the CDP SDK: pip install cdp-sdk"
            ) from e
        missing = [t for t in universe.tickers if not universe.assets[t].token]
        if missing:
            raise ValueError(
                f"universe assets missing onchain token addresses: {missing} — "
                "fill universe.assets.<ticker>.token in config.yaml"
            )
        self.universe = universe
        self.wallet_name = wallet_name
        self.slippage_bps = slippage_bps
        self._usdc = universe.assets[universe.safe_asset]

    # -- CDP plumbing ------------------------------------------------------

    def _run(self, coro):
        return asyncio.run(coro)

    async def _with_account(self, fn):
        from cdp import CdpClient

        async with CdpClient() as client:  # reads CDP_* env vars
            account = await client.evm.get_or_create_account(name=self.wallet_name)
            return await fn(client, account)

    @property
    def _token_by_address(self) -> dict[str, str]:
        return {
            spec.token.lower(): ticker
            for ticker, spec in self.universe.assets.items()
        }

    # -- Broker interface ----------------------------------------------------

    def snapshot(self, prices: dict[str, float]) -> AccountSnapshot:
        async def go(client, account):
            balances = await account.list_token_balances(network=BASE_NETWORK)
            return list(balances.balances)

        positions: dict[str, float] = {}
        cash = 0.0
        by_address = self._token_by_address
        for bal in self._run(self._with_account(go)):
            ticker = by_address.get(bal.token.contract_address.lower())
            if ticker is None:
                continue
            qty = float(Decimal(bal.amount.amount) / (10 ** bal.amount.decimals))
            if ticker == self.universe.safe_asset:
                cash = qty  # USDC ≈ $1
            else:
                positions[ticker] = qty
        value = sum(q * prices[t] for t, q in positions.items() if t in prices)
        return AccountSnapshot(equity=cash + value, cash=cash, positions=positions)

    def latest_prices(self) -> dict[str, float]:
        """USDC-quoted price per token, from CDP swap quotes for one unit."""

        async def go(client, account):
            out: dict[str, float] = {self.universe.safe_asset: 1.0}
            for ticker, spec in self.universe.assets.items():
                if ticker == self.universe.safe_asset:
                    continue
                try:
                    price = await client.evm.get_swap_price(
                        network=BASE_NETWORK,
                        from_token=spec.token,
                        to_token=self._usdc.token,
                        from_amount=str(10 ** spec.decimals),  # 1 whole token
                        taker=account.address,
                    )
                    out[ticker] = float(Decimal(price.to_amount) / (10 ** self._usdc.decimals))
                except Exception as e:
                    log.warning("no onchain quote for %s: %s", ticker, e)
            return out

        return self._run(self._with_account(go))

    def rebalance(self, target_weights: dict[str, float], prices: dict[str, float]) -> None:
        snap = self.snapshot(prices)
        safe = self.universe.safe_asset
        deltas: list[tuple[str, float]] = []  # ticker, USDC notional (+buy/-sell)
        for ticker, weight in target_weights.items():
            if ticker == safe or ticker not in prices:
                continue
            current = snap.positions.get(ticker, 0.0) * prices[ticker]
            delta = snap.equity * weight - current
            if abs(delta) >= 5.0:  # ignore sub-$5 adjustments
                deltas.append((ticker, delta))

        async def go(client, account):
            # Sells first so USDC is available to fund the buys.
            for ticker, delta in sorted(deltas, key=lambda d: d[1]):
                spec = self.universe.assets[ticker]
                if delta < 0:
                    qty_units = int(abs(delta) / prices[ticker] * 10 ** spec.decimals)
                    from_token, to_token, amount = spec.token, self._usdc.token, qty_units
                else:
                    usdc_units = int(delta * 10 ** self._usdc.decimals)
                    from_token, to_token, amount = self._usdc.token, spec.token, usdc_units
                if amount <= 0:
                    continue
                log.info(
                    "swap %s: %s $%.2f of %s",
                    self.wallet_name, "SELL" if delta < 0 else "BUY", abs(delta), ticker,
                )
                result = await account.swap(
                    network=BASE_NETWORK,
                    from_token=from_token,
                    to_token=to_token,
                    from_amount=str(amount),
                    slippage_bps=self.slippage_bps,
                )
                log.info("  tx: %s", getattr(result, "transaction_hash", result))

        if deltas:
            self._run(self._with_account(go))
