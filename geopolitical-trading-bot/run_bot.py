#!/usr/bin/env python3
"""Run the autonomous trading loop (paper mode unless configured otherwise)."""

import logging
import sys
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from bot.bot import TradingBot
from bot.config import load_config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
)

if __name__ == "__main__":
    config_path = sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "config/config.yaml"
    config = load_config(config_path)
    TradingBot(config).run_forever()
