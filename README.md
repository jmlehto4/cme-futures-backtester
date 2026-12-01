# CME Futures Backtester

A small, rules-based backtester in standard-library Python. **All output is hypothetical. It is not a record of real trades and not investment advice.**

## Run

```bash
python3 -m unittest -v                       # self-tests
pip install databento                        # only needed for fetch
export DATABENTO_API_KEY=...                 # your key; requests may be billed
python3 backtest.py fetch ES --start 2026-01-05 --end 2026-03-01 --out es.csv
python3 backtest.py test es.csv ES
```

`test` also accepts any CSV with `ts_event` (or `timestamp`), `open`, `high`, `low`, `close`, and optionally `instrument_id` or `symbol`.

## Method

- Strategy: moving-average crossover (long above, short below). It is a baseline for the testing method, not a claim of an edge.
- No lookahead: signals use completed bars and fill at the next bar's open.
- Costs: 1 tick of slippage and $2.50 commission per contract per side by default. Both are adjustable assumptions.
- Out-of-sample: up to 12 parameter pairs are compared on the first 70% of bars; only the winner is scored on the last 30%.
- Rolls: positions close before the contract changes and averages restart.
- Benchmark: buy and hold over the same out-of-sample window, with the same costs.

## Limits

- Bar data only: no order book, queue position, partial fills or market impact.
- Margin, financing and taxes are not modelled.
- One split, not rolling walk-forward. Re-tuning after seeing the out-of-sample result makes it in-sample.
- Sharpe uses UTC calendar days and is shown only for 20 or more days.
- Check contract multipliers and tick sizes against current CME specifications.

Built with Claude (Anthropic) as an AI coding assistant.
