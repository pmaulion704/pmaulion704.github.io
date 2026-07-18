import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bot.config import AssetSpec, RiskConfig, UniverseConfig  # noqa: E402

NOW = datetime(2026, 7, 9, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def universe() -> UniverseConfig:
    return UniverseConfig(
        safe_asset="USDC",
        assets={
            "SPYx": AssetSpec(bucket="us_equity", signal_key="SPY", yf="SPY"),
            "QQQx": AssetSpec(bucket="us_equity", signal_key="QQQ", yf="QQQ"),
            "ITAx": AssetSpec(bucket="us_equity", signal_key="ITA", yf="ITA"),
            "XLEx": AssetSpec(bucket="energy", signal_key="XLE", yf="XLE"),
            "FXIx": AssetSpec(bucket="intl_equity", signal_key="FXI", yf="FXI"),
            "EEMx": AssetSpec(bucket="intl_equity", signal_key="EEM", yf="EEM"),
            "TLTx": AssetSpec(bucket="bonds", signal_key="TLT", yf="TLT"),
            "GLDx": AssetSpec(bucket="commodities", signal_key="GLD", yf="GLD"),
            "USOx": AssetSpec(bucket="commodities", signal_key="USO", yf="USO"),
            "USDC": AssetSpec(bucket="cash", yf="BIL", decimals=6),
        },
        baseline_weights={
            "SPYx": 0.20, "QQQx": 0.08, "ITAx": 0.04, "XLEx": 0.05,
            "FXIx": 0.04, "EEMx": 0.06, "TLTx": 0.12, "GLDx": 0.12,
            "USOx": 0.04, "USDC": 0.25,
        },
    )


@pytest.fixture
def risk_config() -> RiskConfig:
    return RiskConfig()
