#!/usr/bin/env python3
"""Rules-based CME futures backtester. Results are HYPOTHETICAL, never real trades.

Rules that keep the test honest:
  * a signal uses bars up to and including the current close; it fills at the NEXT bar's open
  * every fill pays slippage (in ticks) and commission
  * parameters are chosen on the first part of the data and scored once on the rest
  * positions are closed before a contract roll, and indicators restart on the new contract
"""
import argparse
import csv
import math
import os
import statistics
import sys
from pathlib import Path

# root: (dollars per 1.0 price move, tick size). Verify against current CME contract specs.
SPECS = {
    "ES": (50, 0.25), "NQ": (20, 0.25), "RTY": (50, 0.10), "M2K": (5, 0.10),
    "CL": (1000, 0.01), "GC": (100, 0.10), "ZN": (1000, 0.015625), "ZC": (50, 0.25),
    "6E": (125000, 0.00005), "6B": (62500, 0.0001), "6J": (12500000, 0.0000005), "BTC": (5, 5.0),
}
GRID = [(fast, slow) for fast in (5, 10, 20, 30) for slow in (50, 100, 200)]


def load_bars(path):
    """Read an OHLCV CSV (Databento export works). Times are treated as UTC ISO-8601 text."""
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError("no bars in file")
    time_col = "ts_event" if "ts_event" in rows[0] else "timestamp"
    missing = {time_col, "open", "high", "low", "close"} - set(rows[0])
    if missing:
        raise ValueError("missing columns: " + ", ".join(sorted(missing)))
    bars = []
    for n, r in enumerate(rows, start=2):
        o, h, l, c = (float(r[k]) for k in ("open", "high", "low", "close"))
        if not all(map(math.isfinite, (o, h, l, c))) or not l <= min(o, c) <= max(o, c) <= h:
            raise ValueError(f"bad prices on line {n}")
        if abs(c) > 1e8:
            raise ValueError("prices look like raw fixed-point integers; export them as decimals")
        contract = r.get("instrument_id") or r.get("symbol") or ""
        bars.append({"time": r[time_col], "open": o, "close": c, "contract": contract})
    bars.sort(key=lambda b: b["time"])
    if any(a["time"] == b["time"] for a, b in zip(bars, bars[1:])):
        raise ValueError("duplicate timestamps: use one symbol per file")
    return bars


def segments(bars):
    """Index ranges [start, end) that stay on one contract."""
    start = 0
    for i in range(1, len(bars) + 1):
        if i == len(bars) or bars[i]["contract"] != bars[start]["contract"]:
            yield start, i
            start = i


def sma_cross(fast, slow):
    """Long when the fast average is above the slow one, short when below, flat during warm-up."""
    def signal(closes):
        out, f_sum, s_sum = [], 0.0, 0.0
        for i, price in enumerate(closes):
            f_sum += price - (closes[i - fast] if i >= fast else 0)
            s_sum += price - (closes[i - slow] if i >= slow else 0)
            if i < slow - 1:
                out.append(0)
                continue
            gap = f_sum / fast - s_sum / slow
            out.append(0 if abs(gap) < 1e-12 else (1 if gap > 0 else -1))
        return out
    return signal


def run(bars, signal, spec, start=0, end=None, qty=1, slippage_ticks=1.0, commission=2.50):
    """Trade bars[start:end]. Earlier bars on the same contract only warm up the signal."""
    end = len(bars) if end is None else end
    multiplier, tick = spec
    slip = slippage_ticks * tick
    trades, equity, realized = [], [], 0.0

    for seg_start, seg_end in segments(bars):
        first, last = max(seg_start, start), min(seg_end, end)
        if first >= last:
            continue
        targets = signal([b["close"] for b in bars[seg_start:seg_end]])
        pos, entry_price, entry_time = 0, 0.0, ""

        def close_out(price, time, reason):
            nonlocal pos, realized
            fill = price - pos * slip
            costs = 2 * commission * qty
            pnl = pos * (fill - entry_price) * multiplier * qty - costs
            realized += pnl
            trades.append({"result_type": "HYPOTHETICAL_BACKTEST", "side": "LONG" if pos > 0 else "SHORT",
                           "qty": qty, "entry_time": entry_time, "entry_price": entry_price,
                           "exit_time": time, "exit_price": fill, "commission": costs,
                           "net_pnl": round(pnl, 2), "exit_reason": reason})
            pos = 0

        for i in range(first, last):
            bar = bars[i]
            want = targets[i - 1 - seg_start] if i > seg_start else 0
            if want != pos:
                if pos:
                    close_out(bar["open"], bar["time"], "signal")
                if want:
                    pos, entry_price, entry_time = want, bar["open"] + want * slip, bar["time"]
            if pos and i == last - 1:
                close_out(bar["close"], bar["time"], "contract roll" if i == seg_end - 1 and seg_end < end else "end of test")
            open_pnl = pos * (bar["close"] - entry_price) * multiplier * qty - 2 * commission * qty if pos else 0.0
            equity.append((bar["time"], realized + open_pnl))
    return trades, equity


def metrics(trades, equity):
    pnls = [t["net_pnl"] for t in trades]
    gains, losses = sum(p for p in pnls if p > 0), -sum(p for p in pnls if p < 0)
    peak = drawdown = 0.0
    for _, value in equity:
        peak = max(peak, value)
        drawdown = max(drawdown, peak - value)
    day_end = {time[:10]: value for time, value in equity}
    values = [0.0] + [day_end[d] for d in sorted(day_end)]
    daily = [b - a for a, b in zip(values, values[1:])]
    spread = statistics.stdev(daily) if len(daily) > 1 else 0
    return {
        "trades": len(pnls),
        "net_pnl": round(sum(pnls), 2),
        "win_rate": round(sum(p > 0 for p in pnls) / len(pnls), 3) if pnls else None,
        "profit_factor": round(gains / losses, 2) if losses else None,
        "avg_trade": round(sum(pnls) / len(pnls), 2) if pnls else None,
        "max_drawdown": round(drawdown, 2),
        # UTC calendar days, annualised with sqrt(252); hidden under 20 days because it is mostly noise
        "daily_sharpe": round(statistics.mean(daily) / spread * math.sqrt(252), 2) if spread and len(daily) >= 20 else None,
        "days": len(daily),
    }


def walk_forward(bars, spec, split=0.7, **costs):
    """Pick parameters on the first `split` of the data, then score them on the untouched remainder."""
    cut = int(len(bars) * split)
    usable = [p for p in GRID if p[1] < cut]
    if not usable or cut >= len(bars):
        raise ValueError(f"not enough bars: need more than {int(GRID[0][1] / split) + 1}")
    scored = [(metrics(*run(bars, sma_cross(*p), spec, 0, cut, **costs)), p) for p in usable]
    train, params = max(scored, key=lambda s: s[0]["net_pnl"])
    trades, equity = run(bars, sma_cross(*params), spec, cut, **costs)
    hold = metrics(*run(bars, lambda closes: [1] * len(closes), spec, cut, **costs))
    return {"params": params, "tried": len(usable), "split_time": bars[cut]["time"], "train": train,
            "test": metrics(trades, equity), "buy_and_hold": hold, "trades": trades}


def fetch(args):
    """Download 1-minute bars from Databento. Needs `pip install databento`; requests may be billed."""
    import databento as db
    key = os.environ.get("DATABENTO_API_KEY", "").strip()
    if not key:
        sys.exit("Set DATABENTO_API_KEY in your shell first.")
    data = db.Historical(key).timeseries.get_range(
        dataset="GLBX.MDP3", schema="ohlcv-1m", symbols=[f"{args.root}.v.0"],
        stype_in="continuous", start=args.start, end=args.end)
    data.to_csv(args.out)
    print("saved", args.out)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Hypothetical CME futures backtester")
    sub = parser.add_subparsers(dest="command", required=True)
    get = sub.add_parser("fetch", help="download bars from Databento")
    get.add_argument("root", choices=SPECS)
    get.add_argument("--start", required=True)
    get.add_argument("--end", required=True)
    get.add_argument("--out", required=True)
    test = sub.add_parser("test", help="backtest a CSV of bars")
    test.add_argument("csv")
    test.add_argument("root", choices=SPECS)
    test.add_argument("--qty", type=int, default=1)
    test.add_argument("--slippage-ticks", type=float, default=1.0)
    test.add_argument("--commission", type=float, default=2.50, help="dollars per contract per side")
    test.add_argument("--split", type=float, default=0.7)
    test.add_argument("--out", default="outputs/hypothetical_trades.csv")
    args = parser.parse_args(argv)
    if args.command == "fetch":
        return fetch(args)
    if args.qty < 1 or args.slippage_ticks < 0 or args.commission < 0 or not 0 < args.split < 1:
        parser.error("qty must be >= 1, costs >= 0, split between 0 and 1")

    result = walk_forward(load_bars(args.csv), SPECS[args.root], args.split, qty=args.qty,
                          slippage_ticks=args.slippage_ticks, commission=args.commission)
    fast, slow = result["params"]
    print("HYPOTHETICAL BACKTEST. Not real trades. Past results do not predict future results.")
    print(f"SMA crossover {fast}/{slow}, best of {result['tried']} on training data; "
          f"out-of-sample from {result['split_time']}\n")
    print(f"{'metric':<15}{'train':>14}{'out-of-sample':>16}{'buy & hold':>14}")
    for name in result["test"]:
        print(f"{name:<15}" + "".join(f"{'n/a' if result[k][name] is None else result[k][name]:>{w}}"
              for k, w in (("train", 14), ("test", 16), ("buy_and_hold", 14))))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        if result["trades"]:
            writer = csv.DictWriter(f, fieldnames=list(result["trades"][0]))
            writer.writeheader()
            writer.writerows(result["trades"])
    print(f"\n{len(result['trades'])} out-of-sample trades written to {out}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        sys.exit(f"error: {error}")
