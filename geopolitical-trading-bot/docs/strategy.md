# Trading strategy — schematic view

The bot runs one cycle per hour, around the clock. Six stages; risk always wins.

```mermaid
flowchart TD
    subgraph SOURCES["1 · SIGNAL SOURCES — polled hourly, 24/7"]
        X["Roll Call Factbase<br/>Trump post archive<br/>(tweets + Truth Social, no key)"]
        RSS["News RSS<br/>Reuters · BBC · Al Jazeera<br/>(+ optional X API accounts)"]
    end

    subgraph ANALYSIS["2 · SIGNAL ANALYSIS"]
        LEX["Lexicon classifier — 7 event categories:<br/>trade war · sanctions · military escalation ·<br/>energy shock · de-escalation ·<br/>monetary jawboning · political instability"]
        SCORE["Signal score =<br/>intensity × source credibility × time decay<br/>(half-life 12h, heads of state weighted highest)"]
        STORE["Signal store<br/>dedupe · drop &gt;72h old"]
    end

    subgraph STRATEGY["3 · STRATEGY ENGINE — ETFs only, long-only"]
        BASE["Diversified baseline<br/>11 tokenized ETFs + USDC<br/>(US/intl equity · bonds · gold · oil · defense)"]
        PLAY["Event playbooks (tilts vs baseline)<br/>trade war → −China/EM +gold +bonds<br/>escalation → +gold +defense +bonds −equities<br/>energy shock → +oil +energy −duration<br/>de-escalation → risk-on, unwind havens"]
        TGT["Target weights<br/>(clipped ≥ 0, residual → USDC)"]
    end

    subgraph RISK["4 · RISK MANAGER — applied last, always wins"]
        DIV["Diversification caps<br/>≤10% per position · ≤35% per bucket<br/>≥5 holdings"]
        VOL["Volatility targeting ≤10% ann.<br/>only ever de-risks — no leverage"]
        TP["Winner cap / take-profit<br/>event tilt +15% from entry →<br/>harvest to baseline, bank in USDC"]
        DD["Drawdown guard vs high-water mark<br/>−5%: scale exposure down linearly<br/>−10%: FLATTEN TO USDC + HALT<br/>(manual reset required)"]
    end

    subgraph EXEC["5 · EXECUTION — 24/7"]
        GOV["Trade governor<br/>max 3 trades/day (ET)<br/>largest gaps first, rest queue<br/>skip gaps &lt; $100"]
        BROKER["Coinbase agentic wallet (CDP)<br/>tokenized-ETF ⇄ USDC swaps on Base<br/>keys in Coinbase enclave · 1% max slippage<br/>fallbacks: paper simulator · Alpaca"]
    end

    subgraph REPORT["6 · ANALYST SUBAGENT — every cycle"]
        REC["BUY / SELL / HOLD call per ETF<br/>(from current-vs-target weight gap)"]
        TA["Past-hour technicals of held positions:<br/>1h Δ · RSI(14) · SMA50 trend · relative volume"]
        NOTES["reports/*.md +<br/>running research log → iOS Notes app"]
    end

    X --> LEX
    RSS --> LEX
    LEX --> SCORE --> STORE
    STORE -->|active signals| PLAY
    BASE --> TGT
    PLAY -->|strength × max_tilt| TGT
    TGT --> TP --> DIV --> VOL --> DD
    DD -->|risk-adjusted targets| GOV
    GOV -->|≤3 orders/day| BROKER
    DD -.->|"−10% breach: emergency flatten<br/>(bypasses governor)"| BROKER
    BROKER -->|equity · positions| DD
    STORE -->|events| REC
    TGT -->|targets| REC
    BROKER -->|holdings| TA
    REC --> NOTES
    TA --> NOTES
```

## Reading the flow

- **Quiet news cycle** → no active signals → targets = diversified baseline → governor
  finds no material gaps → bot holds. The analyst still writes its hourly report.
- **Event fires** (e.g., a tariff tweet) → classified & scored → playbook tilts the
  baseline (bounded by `max_tilt` per category) → risk stack caps, de-risks, and checks
  drawdown → governor releases up to 3 orders → wallet swaps tokens against USDC.
- **Signals decay** with a 12-hour half-life, so positions drift back toward the
  baseline automatically unless the story is refreshed by new posts.
- **Losses deepen** → exposure shrinks linearly from −5% drawdown; at −10% the guard
  flattens everything into USDC and halts trading until a human resets it. This path
  ignores the trade governor entirely — safety orders always execute.

## Invariants (hold at every step)

| # | Invariant |
|---|---|
| 1 | Long-only, no leverage: weights ≥ 0 and sum to exactly 1 |
| 2 | No position ever exceeds 10% of capital |
| 3 | No bucket (equity/bonds/commodities/…) exceeds 35% |
| 4 | At least 5 holdings whenever capital is deployed |
| 5 | At most 3 orders per ET day (except emergency flatten) |
| 6 | Realized drawdown from high-water mark capped at 10% by hard halt |
| 7 | De-risked capital always parks in USDC, never margin |
