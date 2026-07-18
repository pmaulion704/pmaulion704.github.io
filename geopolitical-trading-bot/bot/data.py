"""Price data access via yfinance (optional import so tests stay offline).

For tokenized equities the price *history* comes from the underlying symbol
(``AssetSpec.yf``), which is what volatility estimation needs; live execution
prices for onchain assets come from the broker's swap quotes instead.
"""

from __future__ import annotations

import logging

import pandas as pd

log = logging.getLogger(__name__)


class PriceFeed:
    def __init__(self, symbol_map: dict[str, str]):
        """``symbol_map``: universe ticker -> price-history symbol."""
        self.symbol_map = dict(symbol_map)

    def history(self, lookback_days: int = 90) -> pd.DataFrame:
        """Daily close prices, one column per universe ticker."""
        try:
            import yfinance as yf
        except ImportError as e:
            raise ImportError("price history requires yfinance: pip install yfinance") from e
        symbols = sorted(set(self.symbol_map.values()))
        data = yf.download(
            symbols,
            period=f"{lookback_days}d",
            interval="1d",
            auto_adjust=True,
            progress=False,
        )["Close"]
        if isinstance(data, pd.Series):
            data = data.to_frame(symbols[0])
        data = data.dropna(how="all").ffill()
        return pd.DataFrame(
            {t: data[sym] for t, sym in self.symbol_map.items() if sym in data.columns}
        )

    def latest_prices(self) -> dict[str, float]:
        hist = self.history(lookback_days=7)
        return {t: float(hist[t].iloc[-1]) for t in hist.columns if pd.notna(hist[t].iloc[-1])}

    def intraday(
        self, tickers: list[str], period: str = "2d", interval: str = "5m"
    ) -> dict[str, pd.DataFrame]:
        """Intraday bars per universe ticker: DataFrame(close, volume), oldest first."""
        try:
            import yfinance as yf
        except ImportError as e:
            raise ImportError("intraday data requires yfinance: pip install yfinance") from e
        symbols = sorted({self.symbol_map[t] for t in tickers})
        raw = yf.download(symbols, period=period, interval=interval,
                          auto_adjust=True, progress=False, group_by="ticker")
        out: dict[str, pd.DataFrame] = {}
        for t in tickers:
            sym = self.symbol_map[t]
            try:
                df = raw[sym] if len(symbols) > 1 else raw
                out[t] = (
                    df[["Close", "Volume"]]
                    .rename(columns={"Close": "close", "Volume": "volume"})
                    .dropna()
                )
            except (KeyError, TypeError):
                log.warning("no intraday data for %s (%s)", t, sym)
        return out


def daily_returns(prices: pd.DataFrame) -> pd.DataFrame:
    return prices.pct_change().dropna(how="all")
