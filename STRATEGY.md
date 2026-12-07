# Strategy

## The problem in one line

The score is the final BTC multiplied by one minus the worst drawdown
of the equity curve. Finishing at 1.05 BTC after a 10% drawdown scores
0.945, which loses to finishing at 1.01 with a 0.5% drawdown. Gains
and drawdown count the same, so this bot buys strength only when the
move is broad across assets, funds positions from a fixed budget
split by relative strength, banks part of a large gain before a
reversal can take it back twice, and leaves a position that has
stopped working instead of hoping it recovers.

Only long positions exist, and the three traded assets (ETH, SOL, RAY)
are quoted in BTC. When alts fall against BTC there is nothing to buy;
the right move is to sit in BTC, and the entry rules below do that.

## Why a fourth version

The third version bought the practice window's rally on its ignition
candle (fills at step 231: ETH 38%, SOL 30%, RAY 29%) and held all
three positions to the closing sale. It finished at 1.068790 BTC and
scored 1.048468. Its equity curve shows where the score leaked:

1. Equity peaked at 1.075386 at step 276. The next candle knocked it
   to 1.054939, a 1.90% peak-to-trough drop, and the window ended at
   1.068790. That single candle set the whole drawdown. It cost
   about 1.9% of the balance and another 1.9% through the score's
   drawdown factor.
2. No exit rule could have dodged that candle. The spread was still
   1.6% at step 276 and every trend reading said hold. Reactive
   exits fill at the next open, after the damaging close has already
   marked the curve, so a tighter trailing stop only sells the dip
   and misses the recovery. The only protection is holding less
   exposure before the dip, which means banking part of the gain
   while the trade is winning.
3. Total exposure was 97%. The 3% left in BTC earned nothing during
   a 9-12% rally, while the exit rules already cap what a wrong
   entry can lose.

This version keeps the third version's entries, sizing split and
exits, and changes three things: it banks part of a position at
fixed gains, it runs exposure to 100%, and it moves the eligibility
fallback later with a top-up path. The third version's notes record
that trimming after a 5% gain was tested and dropped: at 5% the trim
fired during the rally's middle, sold the dip at step 255, and paid
fees to hold less of a move that kept rising. Banking at 7.5% and 9%
fires later, after the trend has proven itself, and the trimmed
asset is never re-bought during the same trade, so the banked part
stays banked.

## Decision rules

For each asset the bot keeps bias-corrected exponential averages over
7, 28 and 48 candles, the spread between the first two, returns over
4, 16, 24 and 32 candles, an efficiency ratio (the net move over a
lookback divided by the distance travelled candle by candle), a
volatility estimate (a 28-candle exponential average of absolute
one-candle returns), and its position state. On each candle line it settles the
pending order first, updates the readings, then decides.

A buy needs one of two entry paths, plus the guards around both.

Trend entry, all of these at the same candle:

- the spread is above 0.85% and higher than four candles ago;
- the 16-candle return is above 0.5%;
- the 32-candle return is above -0.2%, which keeps the bot out of
  bounces inside a longer fall;
- the 32-candle efficiency ratio is at least 0.20, so the path here
  was directional rather than sideways churn;
- the close is above the 48-candle trend average, and that average
  is higher than eight candles ago;
- at least two of the three assets show a spread above 0.3% right
  now, so the move has company;
- the asset is not the weakest of the three over 24 candles.

Breakout entry, all of these at the same candle:

- the close beats the highest close of the last 32 candles by 0.3%;
- the 4-candle return is at least 1.4% and the 16-candle return at
  least 0.8%;
- the 32-candle return is above -0.5% and the 16-candle efficiency
  ratio is at least 0.25;
- the close is above the 28-candle average;
- the same breadth and relative-strength tests as the trend path.

Sizing allocates the budget by rank. Total exposure (open positions
plus pending buys) is capped at 100% of holdings, and one asset at
65%. The strongest asset over 24 candles is sized at 48% of the
budget, the second at 38%, the third at 30%, each multiplied by a
volatility adjustment (the 0.22% reference volatility over the
asset's own, clamped between 0.82 and 1.12, so RAY is bought
slightly smaller than ETH) plus 6 percentage points per 1% of spread
above the entry bar. On the practice window this bought ETH 39%,
SOL 31% and RAY 30% at the ignition candle. A further tranche of
20% is added only when the close makes a new high for the trade and
the spread has strengthened by 0.3% since entry, at most twice,
with four candles between tranches, and never after a trim.

Banking gains works on the position's gain over its first fill
price. At 7.5% the bot sells 25% of total holdings in that asset;
at 9% it sells another 20%. Sell percents are of holdings, the only
unit the market takes, and the minimum trade is 20%, so against a
position of 30-40% of holdings the first trim sells roughly two
thirds of the position and the second most of what is left. The
remainder keeps the usual exits. The reasoning is the score's
arithmetic: after a 7.5% gain, a reversal costs twice, once in the
balance and once in the drawdown factor, while further upside only
counts once. Banking moves part of the gain into BTC, where no
later candle can reach it. On the practice window RAY crossed 7.5%
at step 249 and 9% at step 250, ETH added 20% at step 251 with the
room the trims freed, and SOL and ETH banked at steps 268 and 274.
Equity peaked at 1.080797 at step 274, finished at 1.076546, and
the worst drawdown was 1.26% from a mid-rally dip at step 254.

A position sells in full when any exit fires:

- the spread falls below -0.1%;
- the close drops a volatility-scaled trailing distance under the
  highest close since entry: eight times the typical candle move,
  clamped between 2.5% and 4.5%. The peak starts at the fill
  candle's higher of open and close, so a drop inside the first
  candle counts against the stop;
- the close falls 3% under the fill price;
- 56 candles pass without the close getting 0.2% above the fill
  price. A trend trade that has gone nowhere for fourteen hours is
  treated as wrong, not early.

After an exit, the asset waits 12 candles and must also see its
spread fall back under 0.1% before it can be bought again. That
re-arm rule means a failed signal has to reset before it can spend
money a second time.

Two guards sit around the rules. An entry with no filled trade ranks
below every entry that traded, so if nothing has filled by step 250
the bot buys 20% of the asset with the strongest spread and guards it
with a 0.8% trailing stop. The fallback sits at step 250 rather than
the third version's 236 because a forced trade only has to exist:
every candle it is not held is a candle it cannot lose money, and a
real rally before step 250 enters through the normal paths anyway.
If a missing candle lapses the fallback order, the bot retries on
later steps up to step 286, the last decision that can still fill.
If a real entry signal fires while the fallback position is open,
the bot tops it up by 20% and treats it as a normal trade, so the
guard cannot cap the rally it was waiting for. And no fresh signal
entries start at or after step 282, where six remaining candles
cannot earn back the round-trip fee. Holding a position into the
closing sale costs the same fee as selling, so late positions are
simply left alone.

## Ledger mirror

The bot does not estimate its balance. It runs the same integer
ledger as the replay: pBTC amounts, value floored as
floor(qty * price / 10^12), the fee floored as floor(x * 9970 /
10000), a buy spending floor(holdings * pct / 100) with holdings
marked at the latest closes as of that line, a 100% sell closing the
position, and orders filling at the next step's opens in decision
order, with an order dropped when its asset skips a step.

One detail needs care. The replay fills every pending order at the
start of a step, before the first line, so when this bot answers the
ETH line its holdings already include SOL and RAY fills at opens it
has not seen. It bounds that unseen movement: holdings at most 1% of
pending notional higher, sell proceeds at most 2% lower. It shrinks
the buy percent until the spend clears the replay's balance check
under the worst bound. A buy the replay refused while the bot had
booked it would corrupt every later decision; a slightly smaller buy
costs almost nothing. On the practice window, and on a window with
candles removed, the replay refuses no order from this bot except
the dropped fill whose candle was removed, which the bot books the
same way.

## Parameters

| parameter | value | meaning |
|---|---|---|
| fast / slow / trend averages | 7 / 28 / 48 candles | about 2 h, 7 h, 12 h readings |
| warm-up | 30 candles | bias-corrected averages are usable |
| trend entry spread | 0.85%, and rising | must clear 0.6% round-trip fees |
| momentum gates | 16-candle above 0.5%, 32-candle above -0.2% | strength now, no bear bounce |
| efficiency gate | 32-candle ratio at least 0.20 | directional path, not churn |
| breadth | 2 of 3 assets with spread above 0.3% | no lone-spike entries |
| relative strength | weakest of 3 over 24 candles excluded | buy leaders, skip laggards |
| breakout entry | 32-candle high +0.3%, 4-candle +1.4% | buys the ignition candle |
| sizing | budget shares 48/38/30% by rank | per-asset cap 65%, total cap 100% |
| volatility estimate | 28-candle average of absolute returns | sizes positions, scales the trailing stop |
| scale-in | +20% on a new high with a stronger spread | at most twice, never after a trim |
| gain banking | sell 25% at +7.5%, 20% more at +9% | percents of total holdings |
| exits | spread -0.1%, trailing 2.5-4.5%, hard stop 3%, 56-candle clock | |
| re-entry | 12-candle cooldown plus spread reset under 0.1% | |
| fallback | step 250, retry to 286, top-up on a real signal | guarantees one filled trade |

## How the parameters were picked

The practice window has three regimes: two flat, choppy days and a
third day where ETH, SOL and RAY rose 9-12% against BTC. Tuning on
the full window alone would mostly reward catching day three, so
candidates were scored on many windows at once: the full window,
three and six cold-start segments, a mirrored window (prices
inverted, so the rally becomes a BTC-led selloff), the reversed
window, the six reorderings of the three segments, and
block-bootstrap windows that resample 12-, 24-, 48- and 96-step
return blocks with the three assets kept in sync. A change had to
win on the full window without giving the gain back on the
resampled slices, and its neighbouring parameter values had to win
too.

Ideas that were tested and dropped in this round: exiting winning
positions at a fixed late step (step 276 scored 1.0542, but steps
270 to 282 swung between 1.0304 and 1.0542 with no plateau; that is
fitting one candle, not a rule); trimming at gains of 4-6% (scores
1.0382 to 1.0488, at or below the third version, because the trim
fires before the trend has proven itself); budget shares that sum
to exactly 100% (1.0425 to 1.0478: the volatility adjustment shrinks
every buy, so the oversubscribed shares are what actually fund the
budget); a single-asset leader entry ahead of breadth confirmation
(bootstrap median fell to 0.9969 and the worst resampled window to
0.9394); looser breakout bars (the mirrored window fell to 0.9640);
and scale-in tranches funded by a smaller first buy (1.0533 to
1.0566, below the chosen design, because the added tranches buy
higher than the first). What survived was gain banking at 7.5% and
9%, full exposure, and the later fallback with its top-up path.

The chosen values sit on a plateau rather than a spike. Moving any
single parameter one notch (banking gains 6.5-8.5%, second trim
8.5-10%, trim size 22-28%, exposure cap 97-100%, fallback step
236-262, entry bars, budget shares, stops) keeps the practice score
between 1.0466 and 1.0631, against the third version's 1.048468.
Every banking and sizing neighbour beats the third version; the two
weakest neighbours overall, faster/slower average pairs and a
stricter breadth bar at 1.0466, still clear the third version's own
plateau floor of 1.0374. The banking plateau is the widest: any
first-trim gain from 6.5% to 9% scores at least 1.0507.

## Results on the practice window

| entry | score (BTC) | final BTC | worst drawdown | trades |
|---|---|---|---|---|
| this bot | 1.062963 | 1.076546 | 1.26% | 8 |
| third version | 1.048468 | 1.068790 | 1.90% | 3 |
| second version | 1.031257 | 1.047546 | 1.55% | 5 |
| first version | 1.023354 | 1.038055 | 1.42% | 5 |
| hold baseline | 1.000000 | 1.000000 | 0.00% | 0 |
| momentum baseline | 0.620892 | 0.787967 | 21.20% | 440 |

The bot buys all three assets on the rally's ignition candle (fills
at step 231), banks most of RAY at steps 249 to 250, rotates 20%
into ETH at step 251, and banks part of SOL and ETH at steps 268
and 274, finishing with more BTC than the third version at a
shallower drawdown. Fees are 0.007500 BTC against the third
version's 0.006036; the extra trades pay for themselves. Cold-start
segments score 1.000000 (flat, no trades), 1.000000 (the breadth and
efficiency gates keep it out of the second segment's RAY spike), and
1.062963 (the rally). The mirrored window scores 0.998986 and the
reversed window 0.996202, both better than the third version's
0.996537 and 0.994240, because the later fallback holds its forced
trade for fewer candles. Across 70 block-bootstrap windows the
median score is 1.0065, the 10th percentile 0.9764, the worst
0.9424, with 37 of 70 above 1.0: banking rarely binds in resampled
windows, where positions usually exit before a 7.5% gain. Where banking does bind is the segment
reorderings, which put the rally first and a reversal after it. The
third version scores 0.8843 to 1.0485 there; this one scores 0.9984
to 1.0630, because most of the gain is already in BTC when the
reversal arrives. That is the failure mode the banking rule exists
for, and it is the main reason to expect the change to carry to the
final window rather than only fitting this one.

## What can go wrong

- A fast, deep selloff inside one or two candles marks equity down
  before any exit can fill. Exits fill at the next open, so the loss
  is bounded by position size times the drop to that open, not by
  the trailing stop alone. At 100% exposure this is the main risk,
  and it is why the trailing stop scales with volatility.
- Banking caps the best case. In a rally that runs 20% without a
  reversal, the trims sell two thirds of each position near 8% and
  the bot finishes well behind a version that held everything. The
  score's drawdown factor is the reason for accepting that trade:
  the same rally with one late reversal punishes the holder twice.
- A window of violent sideways swings can still whipsaw the entry
  bars. The breadth bar, the efficiency gate, the re-arm rule and
  the time stop keep this to a few small losses, which is what the
  bootstrap 10th percentile shows.
- The breakout path buys strength that has already moved 1.4% in an
  hour. A one-candle spike that immediately reverses costs the
  round-trip fee plus the fade to the exit; the breadth and
  efficiency gates exist to make that spike a shared, directional
  one rather than a single thin print.
- The first 30 candles (seven and a half hours) produce no spread
  signals. A trend that starts and ends inside that span is missed.
  The fallback still guarantees one filled trade.
- The final window is recorded after entries close. Nothing here is
  fitted to its prices; the parameters come from regime consistency
  across the practice window and resampled variants of it.
