from pathlib import Path

import pytest
import yaml

from bot.config import load_config

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "config.yaml"


def test_default_config_loads_and_validates():
    cfg = load_config(CONFIG_PATH)
    assert cfg.risk.max_drawdown == 0.10
    assert cfg.poll_interval_minutes == 60
    assert cfg.universe.safe_asset == "USDC"
    assert cfg.analyst.enabled
    # ETFs only: every non-cash asset tracks an ETF underlying, no single names
    assert sum(cfg.universe.baseline_weights.values()) == pytest.approx(1.0)


def test_signal_key_and_yf_fallbacks(universe):
    assert universe.signal_key("SPYx") == "SPY"
    assert universe.yf_symbol("USDC") == "BIL"


def test_bad_weights_rejected(tmp_path):
    raw = yaml.safe_load(CONFIG_PATH.read_text())
    raw["universe"]["baseline_weights"]["SPYx"] = 0.99  # breaks the sum
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.dump(raw))
    with pytest.raises(ValueError, match="must sum to 1"):
        load_config(bad)


def test_derisk_must_precede_max_drawdown(tmp_path):
    raw = yaml.safe_load(CONFIG_PATH.read_text())
    raw["risk"]["derisk_start"] = 0.5
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.dump(raw))
    with pytest.raises(ValueError, match="derisk_start"):
        load_config(bad)
