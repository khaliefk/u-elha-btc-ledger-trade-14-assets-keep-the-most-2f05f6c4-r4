# BTC Ledger trend bot, fourth version

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/khaliefk/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4-r4/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/khaliefk/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4-r4/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A long-only trend bot for the make.fun
[BTC Ledger bounty](https://make.fun/c/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4).
It starts with 1 BTC of paper money, trades ETH, SOL and RAY against
BTC on 15-minute candles, pays 0.3% per fill, and is scored on final
BTC times one minus its worst drawdown. Nothing trades for real.

This is the fourth version of the bot. The third version bought the
practice window's third-day rally on its ignition candle and held
all three positions to the closing sale. It finished at 1.0688 BTC,
but a single late candle knocked its equity curve 1.90% below its
peak, and because the score multiplies the final BTC by one minus
the worst drawdown, that one candle cost about twice what it took
from the balance. This version keeps the third version's entries
and adds gain banking:

- A position up 7.5% from its fill sells 25% of holdings, and at
  9% it sells another 20%. The rest keeps riding. Banked BTC
  cannot be knocked down by a later reversal, so the equity peak
  stops depending on the last candles behaving.
- The room a trim frees can fund a scale-in tranche in an asset
  still making new highs. On the practice window the bot banks
  most of RAY near its high at steps 249 to 250, rotates 20% into
  ETH at step 251, then banks part of SOL and ETH at steps 268
  and 274.
- Exposure runs to 100% of holdings instead of 97%. The exit rules
  cap what a wrong entry can lose, and BTC left idle during a
  winning trade earns nothing.
- The eligibility fallback (buy 20% of the strongest asset if no
  trade has filled) moves from step 236 to step 250, retries up to
  step 286 if a missing candle lapses the order, and tops the
  position up if a real entry signal fires while it is open, so
  the guard cannot cap the rally it was waiting for.

Entries are unchanged from the third version: a breakout path buys
a close that breaks the 32-candle high with a strong 4-candle
return and broad confirmation, and a trend path buys a 7-candle
average sitting 0.85% above a 28-candle one with momentum,
efficiency, breadth and relative-strength confirmations. The
weakest asset of the three is never bought. A position closes in
full when the spread turns negative, when the close falls a
volatility-scaled trailing distance under its peak, when it drops
3% under the fill price, or when 56 candles pass without progress.
After an exit, the asset's spread must reset under 0.1% before it
can be bought again. The full reasoning and test results are in
[STRATEGY.md](STRATEGY.md).

The bot mirrors the harness ledger in exact integer arithmetic
(fills at the next candle's open, 30 bps fee, percent of total
holdings, the same refusal cases), so its balance view matches the
replay. Buy sizes respect a conservative bound for fills at opens
it has not seen yet, which keeps the replay from refusing a buy the
bot has booked.

## Run it

Python 3.13, standard library only, no network:

```sh
python3 -P -s main.py
```

It reads one JSON candle per line on stdin and writes one JSON
decision per line on stdout, flushed, until stdin closes. A line it
cannot read gets `{"action":"hold"}`.

Backtest on the kit's practice window (288 steps, 2026-12-01 to
2026-12-04):

```sh
python3 backtest.py
```

`backtest.py` replays the harness engine and prints this bot next
to the kit's hold and momentum baselines, for the full window, for
cold-start segments, and for mirrored, reversed, reordered and
block-bootstrap windows. Its full-window numbers match
`grade-local` to the pBTC.

## Practice window results

| entry | score (BTC) | final BTC | worst drawdown | trades | fees (BTC) |
|---|---|---|---|---|---|
| this bot | 1.062963 | 1.076546 | 1.26% | 8 | 0.007500 |
| third version | 1.048468 | 1.068790 | 1.90% | 3 | 0.006036 |
| second version | 1.031257 | 1.047546 | 1.55% | 5 | 0.006985 |
| first version | 1.023354 | 1.038055 | 1.42% | 5 | 0.006395 |
| hold baseline | 1.000000 | 1.000000 | 0.00% | 0 | 0 |
| momentum baseline | 0.620892 | 0.787967 | 21.20% | 440 | 0.232408 |

Score is final BTC times one minus the worst drawdown. The hold
baseline scores 1.0 but ranks below every entry that traded. The
momentum baseline buys every up candle and sells every down candle;
440 trades cost it 0.23 BTC in fees. This bot traded eight times:
it bought all three assets on the rally's ignition candle (fills
at step 231: ETH 39%, SOL 31%, RAY 30% of holdings), banked most
of RAY at steps 249 to 250, added 20% to ETH at step 251, and
banked part of SOL and ETH at steps 268 and 274. Its equity peaked
at 1.0808 at step 274 and finished at 1.0765; the worst drawdown,
1.26% at step 254, came from a mid-rally dip before any trim had
fired.

Cold-start segment scores (96 steps each): 1.000000, 1.000000,
1.062963. The gates keep the bot out of the first two segments
entirely. The mirrored window scores 0.998986 and the reversed
window 0.996202; block-bootstrap windows have a median of 1.0065.
Windows that replay the three segments in a different order put
the rally first and a reversal after it: the third version scores
0.88 to 0.90 there, this one 1.00, because most of the gain is
already in BTC when the reversal arrives. The final window is
recorded after entries close, so these numbers only show the bot
behaves as designed; they are not a promise about the final score.

## Files

- `main.py`: the bot. The grader runs `python3 -P -s /bot/main.py`.
- `backtest.py`: local replica of the harness engine and scorer.
- `STRATEGY.md`: how the bot decides, and how the parameters were picked.
- `LICENSE`: MIT.
