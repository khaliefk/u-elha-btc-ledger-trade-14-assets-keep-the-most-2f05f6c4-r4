"""Local replay of the BTC Ledger practice window.

This script rebuilds the kit's practice window from its frozen USD
candles (BTC-quoted with the same integer arithmetic the harness
uses), replays the market rules exactly (next-open fills, 0.3% fee,
percent-of-holdings orders, closing sale, score as final BTC times
one minus the worst drawdown), and runs three entrants over it:

- this repository's bot, executed as `python3 -P -s main.py`;
- a hold baseline that never trades;
- the kit's momentum baseline (buy 20% on an up candle when flat,
  sell 100% on a down candle when holding).

It prints the full window first, then robustness slices: cold-start
segments of 96 and 48 steps, a mirrored window (prices inverted
around each asset's first close), a reversed window (closes in
reverse order, each open set to the previous reversed close), the
six reorderings of the three 96-step segments, and 70
block-bootstrap windows whose return blocks (lengths drawn from
12, 24, 48 and 96 steps, assets kept in sync) are resampled with a
fixed seed.

Usage: python3 backtest.py [--kit <kit directory>]
The kit directory holds dataset/manifest.json and dataset/candles/.
Without --kit the script looks for the kit next to this repository.
"""

import argparse
import gzip
import itertools
import json
import os
import random
import statistics
import subprocess
import sys

ASSETS = ("ETH", "SOL", "RAY")
STEP_MS = 900_000
SCALE = 10 ** 12
START_PBTC = SCALE
REPO_DIR = os.path.dirname(os.path.abspath(__file__))


# ------------------------------------------------------------------
# Dataset loading and BTC quoting
# ------------------------------------------------------------------

def find_kit(explicit):
    candidates = []
    if explicit:
        candidates.append(explicit)
    env = os.environ.get("BTC_LEDGER_KIT")
    if env:
        candidates.append(env)
    slug = "u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4-kit"
    parent = os.path.dirname(REPO_DIR)
    candidates.append(os.path.join(parent, slug, slug))
    candidates.append(os.path.join(parent, slug))
    for path in candidates:
        if os.path.isfile(os.path.join(path, "dataset", "manifest.json")):
            return path
    raise SystemExit("kit dataset not found; pass --kit <kit directory>")


def load_series(kit, name):
    path = os.path.join(kit, "dataset", "candles", name + ".ndjson.gz")
    by_close = {}
    with gzip.open(path, "rt") as handle:
        for line in handle:
            row = json.loads(line)
            by_close[row["t"]] = (int(row["o"]), int(row["h"]),
                                  int(row["l"]), int(row["c"]))
    return by_close


def build_steps(kit):
    with open(os.path.join(kit, "dataset", "manifest.json")) as handle:
        manifest = json.load(handle)
    start_ms = manifest["window"]["start_ms"]
    step_count = manifest["window"]["steps"]
    btc = load_series(kit, "BTC")
    series = {asset: load_series(kit, asset) for asset in ASSETS}
    steps = []
    for k in range(step_count):
        t = start_ms + (k + 1) * STEP_MS
        step = []
        btc_candle = btc.get(t)
        if btc_candle is not None:
            b_open, b_high, b_low, b_close = btc_candle
            for asset in ASSETS:
                quote = series[asset].get(t)
                if quote is None:
                    continue
                a_open, a_high, a_low, a_close = quote
                o = a_open * SCALE // b_open
                c = a_close * SCALE // b_close
                h = max(o, c, a_high * SCALE // b_low)
                l = min(o, c, a_low * SCALE // b_high)
                step.append({"asset": asset, "t": t, "o": o, "h": h, "l": l, "c": c})
        steps.append(step)
    return steps


# ------------------------------------------------------------------
# Market replay (integer ledger, next-open fills)
# ------------------------------------------------------------------

def _value(qty, price):
    return qty * price // SCALE


def _after_fee(amount):
    return amount * 9970 // 10_000


class Replay:
    def __init__(self, steps):
        self.steps = steps
        self.btc = START_PBTC
        self.qty = {asset: 0 for asset in ASSETS}
        self.latest_close = {}
        self.curve = [START_PBTC]
        self.trades = 0
        self.rejected = 0
        self.fees = 0
        self.pending = []

    def holdings(self):
        total = self.btc
        for asset, qty in self.qty.items():
            if qty > 0:
                total += _value(qty, self.latest_close[asset])
        return total

    def _fill_pending(self, step):
        opens = {candle["asset"]: candle["o"] for candle in step}
        for asset, side, amount in self.pending:
            if asset not in opens:
                self.rejected += 1
                continue
            open_px = opens[asset]
            if side == "buy":
                bought = _after_fee(amount) * SCALE // open_px
                if bought == 0:
                    self.rejected += 1
                    continue
                self.btc -= amount
                self.qty[asset] += bought
                self.fees += amount - _after_fee(amount)
            else:
                gross = _value(amount, open_px)
                self.btc += _after_fee(gross)
                self.qty[asset] -= amount
                self.fees += gross - _after_fee(gross)
            self.trades += 1
        self.pending = []

    def _apply(self, candle, decision, is_last):
        if decision is None:
            self.rejected += 1
            return
        action, pct = decision
        if action == "hold":
            return
        if is_last:
            self.rejected += 1
            return
        wanted = self.holdings() * pct // 100
        if action == "buy":
            waiting = sum(amount for _, side, amount in self.pending if side == "buy")
            if wanted > self.btc - waiting:
                self.rejected += 1
                return
            self.pending.append((candle["asset"], "buy", wanted))
            return
        selling = sum(amount for asset, side, amount in self.pending
                      if side == "sell" and asset == candle["asset"])
        left = self.qty[candle["asset"]] - selling
        if left <= 0:
            self.rejected += 1
            return
        qty = wanted * SCALE // candle["c"]
        if qty == 0:
            self.rejected += 1
            return
        self.pending.append((candle["asset"], "sell", left if qty >= left else qty))

    def run(self, decide):
        last = len(self.steps) - 1
        for k, step in enumerate(self.steps):
            self._fill_pending(step)
            for candle in step:
                self.latest_close[candle["asset"]] = candle["c"]
                self._apply(candle, decide(k, candle), k == last)
            self.curve.append(self.holdings())
        self.rejected += len(self.pending)
        self.pending = []
        for asset in ASSETS:
            qty = self.qty[asset]
            if qty == 0:
                continue
            gross = _value(qty, self.latest_close[asset])
            self.btc += _after_fee(gross)
            self.fees += gross - _after_fee(gross)
            self.qty[asset] = 0
        self.curve.append(self.btc)
        return self

    def score(self):
        peak = self.curve[0]
        keep_num, keep_den = 1, 1
        for equity in self.curve:
            if equity > peak:
                peak = equity
            if equity * keep_den < keep_num * peak:
                keep_num, keep_den = equity, peak
        final = self.curve[-1]
        return {
            "score_pbtc": final * keep_num // keep_den,
            "final_pbtc": final,
            "drawdown_ppm": (keep_den - keep_num) * 10 ** 6 // keep_den,
            "trades": self.trades,
            "rejected": self.rejected,
            "fees_pbtc": self.fees,
        }


# ------------------------------------------------------------------
# Entrants
# ------------------------------------------------------------------

def _read_decision(text):
    try:
        obj = json.loads(text)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    if obj.get("action") == "hold" and set(obj) == {"action"}:
        return ("hold", 0)
    if obj.get("action") in ("buy", "sell") and set(obj) == {"action", "pct"}:
        pct = obj["pct"]
        if isinstance(pct, bool) or not isinstance(pct, (int, float)):
            return None
        if int(pct) != pct or pct < 20 or pct > 100:
            return None
        return (obj["action"], int(pct))
    return None


class SubprocessBot:
    """Runs main.py the way the grader does and answers in lockstep."""

    def __init__(self):
        self.proc = subprocess.Popen(
            [sys.executable, "-P", "-s", os.path.join(REPO_DIR, "main.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def decide(self, _step, candle):
        line = json.dumps(
            {"asset": candle["asset"], "t": candle["t"],
             "open": str(candle["o"]), "high": str(candle["h"]),
             "low": str(candle["l"]), "close": str(candle["c"]),
             "volume": "0"}, separators=(",", ":"))
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()
        answer = self.proc.stdout.readline()
        if not answer:
            raise RuntimeError("bot stopped answering")
        return _read_decision(answer)

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=15)


def hold_decide(_step, _candle):
    return ("hold", 0)


class MomentumBaseline:
    def __init__(self):
        self.held = {asset: False for asset in ASSETS}
        self.pending = {asset: None for asset in ASSETS}

    def decide(self, _step, candle):
        asset = candle["asset"]
        pending = self.pending[asset]
        if pending is not None and candle["t"] == pending[1] + STEP_MS:
            self.held[asset] = pending[0] == "buy"
        self.pending[asset] = None
        if candle["c"] > candle["o"] and not self.held[asset]:
            self.pending[asset] = ("buy", candle["t"])
            return ("buy", 20)
        if candle["c"] < candle["o"] and self.held[asset]:
            self.pending[asset] = ("sell", candle["t"])
            return ("sell", 100)
        return ("hold", 0)


def run_bot(steps):
    bot = SubprocessBot()
    try:
        replay = Replay(steps).run(bot.decide)
    finally:
        bot.close()
    return replay.score()


def run_baseline(steps, decide):
    return Replay(steps).run(decide).score()


# ------------------------------------------------------------------
# Robustness slices
# ------------------------------------------------------------------

def retimed(steps):
    t0 = steps[0][0]["t"] if steps and steps[0] else 0
    return [[{**candle, "t": t0 + k * STEP_MS} for candle in step]
            for k, step in enumerate(steps)]


def mirrored(steps):
    first_close = {}
    for step in steps:
        for candle in step:
            first_close.setdefault(candle["asset"], candle["c"])
    out = []
    for step in steps:
        mirrored_step = []
        for candle in step:
            base = first_close[candle["asset"]] ** 2
            o = base // candle["o"]
            c = base // candle["c"]
            h = max(base // candle["l"], o, c)
            l = min(base // candle["h"], o, c)
            mirrored_step.append({**candle, "o": o, "h": h, "l": l, "c": c})
        out.append(mirrored_step)
    return out


def reversed_window(steps):
    closes = {asset: [] for asset in ASSETS}
    opens = {asset: [] for asset in ASSETS}
    for step in steps:
        for candle in step:
            closes[candle["asset"]].append(candle["c"])
            opens[candle["asset"]].append(candle["o"])
    n = len(steps)
    t0 = steps[0][0]["t"]
    out = []
    for k in range(n):
        step = []
        for asset in ASSETS:
            c = closes[asset][n - 1 - k]
            o = opens[asset][n - 1] if k == 0 else closes[asset][n - k]
            step.append({"asset": asset, "t": t0 + k * STEP_MS,
                         "o": o, "h": max(o, c), "l": min(o, c), "c": c})
        out.append(step)
    return out


def bootstrap_windows(steps, count=70):
    closes = {asset: [] for asset in ASSETS}
    opens = {asset: [] for asset in ASSETS}
    for step in steps:
        for candle in step:
            closes[candle["asset"]].append(candle["c"])
            opens[candle["asset"]].append(candle["o"])
    n = len(steps)
    t0 = steps[0][0]["t"]
    windows = []
    for w in range(count):
        rng = random.Random(1000 + w)
        index = [0]
        while len(index) < n:
            block = rng.choice([12, 24, 48, 96])
            start = rng.randint(1, n - 1 - block)
            index.extend(range(start, start + block))
        index = index[:n]
        prev_close = {asset: closes[asset][0] for asset in ASSETS}
        window = []
        for k, s in enumerate(index):
            step = []
            for asset in ASSETS:
                if k == 0:
                    c = closes[asset][0]
                    o = opens[asset][0]
                else:
                    c = prev_close[asset] * closes[asset][s] // closes[asset][s - 1]
                    o = prev_close[asset] * opens[asset][s] // closes[asset][s - 1]
                step.append({"asset": asset, "t": t0 + k * STEP_MS,
                             "o": o, "h": max(o, c), "l": min(o, c), "c": c})
                prev_close[asset] = c
            window.append(step)
        windows.append(window)
    return windows


# ------------------------------------------------------------------
# Reporting
# ------------------------------------------------------------------

def fmt_row(name, result):
    return (f"{name:<22} score {result['score_pbtc'] / SCALE:.6f}  "
            f"final {result['final_pbtc'] / SCALE:.6f}  "
            f"dd {result['drawdown_ppm'] / 10_000:.2f}%  "
            f"trades {result['trades']:<4} rejected {result['rejected']:<3} "
            f"fees {result['fees_pbtc'] / SCALE:.6f}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", default=None, help="kit directory")
    args = parser.parse_args()
    kit = find_kit(args.kit)
    steps = build_steps(kit)
    print(f"practice window: {len(steps)} steps, "
          f"{sum(len(s) for s in steps)} candle lines")

    print("\nfull window")
    print(fmt_row("this bot", run_bot(steps)))
    print(fmt_row("hold baseline", run_baseline(steps, hold_decide)))
    momentum = MomentumBaseline()
    print(fmt_row("momentum baseline", run_baseline(steps, momentum.decide)))

    for label, count in (("cold-start segments of 96", 3),
                         ("cold-start segments of 48", 6)):
        size = len(steps) // count
        scores = []
        for i in range(count):
            result = run_bot(retimed(steps[i * size:(i + 1) * size]))
            scores.append(result["score_pbtc"] / SCALE)
        print(f"\n{label}: " + ", ".join(f"{s:.6f}" for s in scores))

    print("\n" + fmt_row("mirrored window", run_bot(mirrored(steps))))
    print(fmt_row("reversed window", run_bot(reversed_window(steps))))

    thirds = [steps[0:96], steps[96:192], steps[192:288]]
    perm_scores = []
    for perm in itertools.permutations(range(3)):
        joined = retimed(thirds[perm[0]] + thirds[perm[1]] + thirds[perm[2]])
        perm_scores.append(run_bot(joined)["score_pbtc"] / SCALE)
    print(f"\nsegment reorderings: min {min(perm_scores):.6f}  "
          f"max {max(perm_scores):.6f}  "
          f"all " + ", ".join(f"{s:.6f}" for s in perm_scores))

    boot_scores = sorted(
        run_bot(window)["score_pbtc"] / SCALE
        for window in bootstrap_windows(steps))
    above = sum(1 for s in boot_scores if s > 1.0)
    print(f"\nblock bootstrap (70 windows): median "
          f"{statistics.median(boot_scores):.6f}  "
          f"p10 {boot_scores[7]:.6f}  min {boot_scores[0]:.6f}  "
          f"max {boot_scores[-1]:.6f}  above 1.0: {above}/70")


if __name__ == "__main__":
    main()
