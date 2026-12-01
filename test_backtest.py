import unittest

from backtest import metrics, run, sma_cross, walk_forward

SPEC = (50, 0.25)  # $50 per point, quarter-point tick


def bars(opens_closes, contracts=None):
    return [{"time": f"2026-01-05 {i:05d}", "open": o, "close": c,
             "contract": contracts[i] if contracts else "A"}
            for i, (o, c) in enumerate(opens_closes)]


def fixed(values):
    return lambda closes: values[:len(closes)]


class BacktestTests(unittest.TestCase):
    def test_fills_next_open_and_charges_costs(self):
        data = bars([(100, 101), (102, 103), (104, 105), (106, 106)])
        trades, equity = run(data, fixed([1, 1, 0, 0]), SPEC)
        self.assertEqual((trades[0]["entry_price"], trades[0]["exit_price"]), (102.25, 105.75))
        self.assertEqual(trades[0]["net_pnl"], 3.5 * 50 - 5)
        self.assertEqual(equity[-1][1], trades[0]["net_pnl"])

    def test_short_trade(self):
        data = bars([(100, 100), (100, 99), (98, 97)])
        trades, _ = run(data, fixed([-1, -1, -1]), SPEC, slippage_ticks=0, commission=0)
        self.assertEqual(trades[0]["net_pnl"], 3 * 50)

    def test_closes_before_roll_and_never_books_the_gap(self):
        data = bars([(100, 100), (100, 101), (101, 102), (500, 500), (500, 501)], ["A"] * 3 + ["B"] * 2)
        trades, _ = run(data, lambda c: [1] * len(c), SPEC, slippage_ticks=0, commission=0)
        self.assertEqual([t["net_pnl"] for t in trades], [2 * 50, 1 * 50])
        self.assertEqual(trades[0]["exit_reason"], "contract roll")

    def test_no_lookahead(self):
        prices = [100 + (i % 17) - (i % 5) for i in range(120)]
        data = bars([(p, p) for p in prices])
        changed = data[:80] + bars([(p, p) for p in [900] * 120])[80:]
        for cut_data in (data, changed):
            self.assertEqual(sma_cross(3, 10)([b["close"] for b in cut_data])[:80],
                             sma_cross(3, 10)(prices)[:80])
        before = lambda d: [t for t in run(d, sma_cross(3, 10), SPEC)[0] if t["exit_time"] < d[80]["time"]]
        self.assertTrue(before(data))
        self.assertEqual(before(data), before(changed))

    def test_drawdown(self):
        result = metrics([], [("2026-01-01", 100), ("2026-01-02", -50), ("2026-01-03", 20)])
        self.assertEqual(result["max_drawdown"], 150)

    def test_parameters_ignore_out_of_sample_data(self):
        prices = [100 + (i % 40) * 0.25 for i in range(400)]
        data = bars([(p, p) for p in prices])
        for i, b in enumerate(data):
            b["time"] = f"{i:05d}"
        changed = data[:280] + [dict(b, open=50, close=50) for b in data[280:]]
        self.assertEqual(walk_forward(data, SPEC)["params"], walk_forward(changed, SPEC)["params"])


if __name__ == "__main__":
    unittest.main()
