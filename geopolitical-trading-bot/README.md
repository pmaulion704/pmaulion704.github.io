# Geopolitical Event-Driven Trading Bot — Coinbase Agentic Wallet Edition

An autonomous trading bot that trades a **diversified, ETFs-only portfolio** through a
[Coinbase agentic wallet](https://www.coinbase.com/developer-platform/products/agentic-wallets),
driven by geopolitical signals extracted from posts by heads of state (e.g., the U.S.
President) and major news feeds. It **scans and trades around the clock** (tokenized ETFs
on Base have no market hours; an optional config confines orders to 9:30–16:00 ET),
**executes at most 3 trades per day**, risks **no more than 10% per position**,
uses **no leverage**, and is governed by a hard **10% maximum drawdown circuit breaker**
plus explicit **diversification constraints**. An hourly **analyst subagent** publishes a
buy/sell/hold report for every ETF — including past-hour technicals and volume whenever
capital is allocated.

> **Disclaimer**: This software is for research and educational purposes. It defaults to
> paper trading. Trading involves substantial risk of loss. Nothing here is investment
> advice. Fund a live wallet at your own risk and only after thorough testing.

## How it works

```
 X / Twitter accounts ─┐                        ┌─► Analyst subagent ─► hourly report
                       ├─► Signal Analyzer ─────┤        (buy / sell / hold per ETF)
 News RSS feeds ───────┘   (classify + score)   └─► Strategy Engine ─► Risk Manager ─► Broker
                                                     (event playbooks   (10% drawdown    (Coinbase
                                                      → target weights)  guard, vol      agentic
                                                                         target, caps)   wallet)
```

Every hour, 24/7 (tokenized ETFs on Base trade around the clock — no market hours):

1. **Signal ingestion** (`bot/sources.py`) — polls **Roll Call Factbase**
   (rollcall.com/factbase), the archive of Donald Trump's tweets and Truth Social posts
   (no API key needed), plus public news RSS feeds. Watching X accounts directly remains
   available as a legacy option (`sources.x_accounts` + `X_BEARER_TOKEN`). Every source
   is best-effort; the bot runs on whichever are reachable.
2. **Signal analysis** (`bot/signals.py`) — a transparent lexicon-based classifier tags each
   post/headline with a geopolitical event category (trade war, sanctions, military
   escalation, energy shock, de-escalation, …), an intensity score, and a source-credibility
   weight (heads of state count for more). Signals decay exponentially, so stale tweets stop
   driving positions.
3. **Analyst subagent** (`bot/analyst.py`, `bot/technicals.py`) — each cycle it reviews the
   scanned headlines, detected events, and the gap between current holdings and targets,
   then writes a markdown report to `reports/` with a **BUY / SELL / HOLD call per ETF**
   and a narrative brief. Whenever the bot has capital allocated, the report also includes
   **past-hour technicals and volume** for every held position: 1-hour price change,
   RSI(14), trend vs the 50-bar moving average, and past-hour volume relative to the
   average hour. With `ANTHROPIC_API_KEY` set the brief is written by a Claude model;
   otherwise a deterministic rule-based brief is produced, so the subagent works offline.
   The subagent also maintains a **running research log** (`bot/notes_sync.py`): every
   cycle appends a condensed entry (events, actions, technicals, brief) to
   `reports/research_log.md` and mirrors it to the **iOS Notes app** — see below.
4. **Strategy engine** (`bot/strategy.py`, `bot/playbooks.py`) — each event category has a
   playbook of ETF tilts (e.g., military escalation → long gold/defense/treasury ETFs, trim
   risk assets). Active signals blend these tilts on top of a diversified baseline. No
   signals → hold the baseline. **ETFs only** by policy: the universe holds broad-market,
   sector, regional, bond, and commodity ETFs — never single-company stocks.
5. **Risk management** (`bot/risk.py`) — applied last and always wins:
   - **Max drawdown guard**: tracks the equity high-water mark; gross exposure scales down
     from −5%, and at **−10% the bot flattens to USDC and halts** until manually reset.
   - **Volatility targeting**: sizes scale down whenever estimated portfolio vol exceeds
     the annual target. It never levers up.
   - **Winner cap (take-profit)**: like an event-driven fund harvesting a played-out
     catalyst, once an event tilt has gained **+15% from entry** the position is trimmed
     back to baseline (gain banked in USDC) and not re-opened on the same signal.
   - **Diversification**: hard caps per position (10%) and per bucket (35%), and a
     minimum of 5 holdings.
   - **No leverage**: long-only, weights always sum to 1, and sizing only ever scales
     *down* — freed capital parks in USDC, never borrowed.
6. **Trade governor** (`bot/execution_rules.py`) — orders are capped at **3 trades per
   day** (per ET calendar day); the largest position gaps trade first and the rest queue
   for the next cycle. Trading runs **around the clock** by default; setting
   `execution.market_hours_only: true` confines orders to 9:30–16:00 ET, Mon–Fri. The
   only exemption is the max-drawdown emergency flatten, which always executes.
7. **Execution** (`bot/coinbase_broker.py`, `bot/broker.py`) — a CDP agentic wallet swaps
   tokenized ETFs against USDC on Base (gasless, aggregator-routed; keys stay in Coinbase's
   secure enclave, never in this process). Without CDP credentials the bot automatically
   falls back to the built-in `PaperBroker` simulator. An Alpaca adapter is included for
   market-hours trading of the plain ETFs instead.

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

pytest                          # offline test suite
python run_backtest.py          # backtest on replayed geopolitical timeline
python run_pattern_analysis.py  # event study: Trump posts vs S&P 500 baseline
cp .env.example .env            # add keys (all optional — see below)
python run_bot.py               # start the autonomous hourly loop
```

## Signal pattern analysis (Trump posts vs the S&P 500)

`run_pattern_analysis.py` is the evidence layer for the playbooks: it pulls Trump's post
archive from Roll Call Factbase, scores every post with the same analyzer the live bot
uses, and runs an **event study against the S&P 500** — for each event category it
measures forward index returns at 1/3/5/10-day horizons after events and subtracts the
index's unconditional baseline drift over the same period (the "alignment to baseline").
Per category it reports event count, average intensity, abnormal return, hit rate versus
the playbook's expected direction, and a t-statistic. Categories with no measurable S&P
footprint deserve smaller `max_tilt`s; strong ones justify their playbooks. Offline it
falls back to bundled synthetic sample posts and a synthetic index (clearly labeled) so
the pipeline is always demonstrable. Output: `reports/pattern_analysis.md`.

With no keys at all the bot still runs: RSS-driven signals, paper execution, rule-based
analyst reports.

## Going live on a Coinbase agentic wallet

1. Create API keys at the [CDP portal](https://portal.cdp.coinbase.com) and set
   `CDP_API_KEY_ID`, `CDP_API_KEY_SECRET`, `CDP_WALLET_SECRET` in `.env`
   (`pip install cdp-sdk`).
2. Fill in the tokenized-ETF contract addresses (`universe.assets.<ticker>.token` in
   `config/config.yaml`). **Verify every address against the issuer's official docs** —
   a wrong address means buying a worthless or malicious token.
3. Set platform-level guardrails on the wallet itself (spend permissions / session caps)
   as a second line of defense under the bot's risk layer.
4. Fund the wallet with USDC on Base and start `run_bot.py`.

## iOS Notes research log

Apple Notes has no public API, but the iOS Notes app natively displays the `Notes` IMAP
folder of any mail account with the Notes toggle enabled. The analyst subagent uses that:
each cycle it rewrites one note — *"Geopolitical Trading Bot — Research Log"* — in your
mail account's Notes folder with the latest entries (newest first, oldest roll off after
`max_entries`).

Setup:

1. In `.env`, set `NOTES_IMAP_PASSWORD`. For Gmail create an
   [app password](https://myaccount.google.com/apppasswords) (requires 2FA) — never use
   the real account password. Host/user live under `analyst.notes_sync` in
   `config/config.yaml`.
2. On the iPhone, enable Notes for that account: **Settings → Notes → Accounts →
   Gmail → toggle Notes on** (or Settings → Mail → Accounts → Gmail).
3. The log appears in the Notes app under the account's own section (e.g. "Gmail") and
   refreshes every cycle.

Without credentials the running log is still maintained locally at
`reports/research_log.md`; sync failures never interrupt trading.

## Configuration

Everything lives in [`config/config.yaml`](config/config.yaml): watched accounts, RSS feeds,
the ETF universe with per-asset buckets/playbook keys/token addresses, baseline weights,
risk limits, analyst settings, cadence, and broker selection. Secrets come only from the
environment / `.env` — see `.env.example`.

## Risk controls at a glance

| Control | Default | Where |
|---|---|---|
| Max drawdown (hard halt + flatten to USDC) | 10% | `risk.max_drawdown` |
| De-risking starts at | 5% drawdown | `risk.derisk_start` |
| Max risk per position | 10% | `risk.max_asset_weight` |
| Winner cap (take-profit on event tilts) | +15% from entry → harvest to baseline | `risk.take_profit_pct` |
| Leverage | none (long-only, weights ≤ 100%) | structural |
| Max trades per day | 3 | `execution.max_trades_per_day` |
| Trading window | 24/7 (optional 9:30–16:00 ET gate) | `execution.market_hours_only` |
| Annualized portfolio vol target | 10% | `risk.vol_target` |
| Max weight per bucket | 35% | `risk.max_bucket_weight` |
| Minimum holdings | 5 ETFs | `risk.min_holdings` |
| Safe asset | USDC | `universe.safe_asset` |
| Onchain slippage tolerance | 1% | `broker.slippage_bps` |

## Project layout

```
bot/
  config.py           # typed config loading & validation
  signals.py          # Signal model + geopolitical lexicon analyzer
  sources.py          # Roll Call Factbase (Trump archive) + RSS + X pollers
  pattern_analysis.py # event study: signal categories vs S&P 500 baseline
  analyst.py          # hourly analyst subagent: findings + buy/sell/hold report
  notes_sync.py       # running research log mirrored to the iOS Notes app
  technicals.py       # past-hour technicals & volume for held positions
  playbooks.py        # event category → ETF tilt playbooks
  strategy.py         # blend signals into target portfolio weights
  risk.py             # drawdown circuit breaker, vol targeting, diversification
  execution_rules.py  # trade governor: market hours + 3-trades/day budget
  data.py             # price history via underlying symbols (yfinance)
  broker.py           # Broker ABC, PaperBroker, AlpacaBroker
  coinbase_broker.py  # CDP agentic wallet: tokenized-ETF swaps on Base
  backtest.py         # event-replay backtester with the full risk stack
  bot.py              # TradingBot orchestrator (the autonomous hourly loop)
tests/                # pytest suite (offline, deterministic)
run_bot.py            # entry point: the 24/7 loop
run_backtest.py       # entry point: backtest demo
run_pattern_analysis.py # entry point: Trump-post event study vs S&P 500
```
