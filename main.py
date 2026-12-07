# BTC Ledger bot, fourth version (agent-fun/btc-ledger/v1).
#
# The market, in short: 1 BTC of paper money, three assets (ETH, SOL,
# RAY) quoted in BTC on 15-minute candles, long positions only, a 0.3%
# fee on every fill, order sizes as a percent of total holdings, fills
# at the next candle's open. The score is the final BTC multiplied by
# one minus the worst drawdown of the equity curve, so a gain reached
# through a deep dip is worth less than the same gain reached calmly.
# This bot therefore buys strength only when the move is broad across
# assets, sizes each position from a fixed budget split by relative
# strength, banks part of a large gain instead of riding it all the
# way back down, and leaves a position whose trend has faded instead
# of waiting for a recovery that may not come. Exposure runs to the
# full budget: the exit rules cap what a wrong entry can lose, while
# every percent left in BTC during a winning trade is a percent of
# the move the score never sees.
#
# Two entry paths, either of which can open a position:
#
#   Trend entry. A 7-candle exponential average sits more than 0.85%
#   above a 28-candle one and the gap is still widening; the 16-candle
#   return is above 0.5% and the 32-candle return is not negative in
#   any serious way; the last 32 candles moved efficiently (the net
#   move is at least a fifth of the distance travelled, which keeps
#   the bot out of sideways churn); the close is above a rising
#   48-candle trend average; at least two of the three assets have a
#   clearly positive spread at the same time; and the asset is not
#   the weakest of the three over 24 candles.
#
#   Breakout entry. Trends ignite faster than averages can confirm
#   them, so a second path buys a close that breaks the highest close
#   of the last 32 candles by 0.3%, with a 4-candle return above 1.4%
#   and a 16-candle return above 0.8%, an efficient 16-candle path,
#   the close above the 28-candle average, and the same breadth and
#   relative-strength tests as the trend path. On the practice window
#   this path fires on the candle where all three assets jump
#   together, one step before the averages alone would allow it.
#
# Sizing comes from a budget, not from the order assets happen to be
# decided in. Total exposure is capped at 100% of holdings. The budget
# is split by relative-strength rank over 24 candles: the strongest
# asset may take 48% of the budget, the second 38%, the third 30%,
# each scaled by a mild volatility adjustment (a calmer asset is
# bought a little larger, a jumpier one a little smaller) plus a
# small bonus when the spread is far above the entry bar. No asset
# may exceed 65% of holdings. A second tranche of 20% is added only
# when the close makes a new high for the trade and the spread has
# strengthened past its entry reading, at most twice, and never
# after a trim has banked part of the position.
#
# Banking gains is the fourth version's main change. The third
# version rode its practice-window rally from entry to the closing
# sale and finished at 1.0688 BTC, but one late candle knocked the
# equity curve 1.9% under its peak, and the score multiplies the
# final BTC by one minus that drawdown, so the dip cost about twice
# what it took from the balance. A position that is up 7.5% from its
# fill therefore sells 25% of holdings (roughly half to four fifths
# of the position, since the minimum trade is 20% of holdings), and
# at 9% it sells another 20%. The rest keeps riding with the usual
# exits. Banked BTC cannot be knocked down by a later reversal, and
# the room a trim frees can fund a scale-in tranche in an asset
# still making new highs. On the practice window the bot banks most
# of RAY near its high, rotates part of the proceeds into ETH, and
# finishes higher with a shallower drawdown. Replayed windows that
# put the rally first and a reversal after it show the same effect
# more strongly: the third version falls to about 0.88 there, this
# one stays near 1.00, because most of the gain is already in BTC
# when the reversal arrives.
#
# A position sells in full when any exit fires: the spread falls
# below -0.1%; the close drops a volatility-scaled trailing distance
# under its peak (eight times the typical candle move, clamped
# between 2.5% and 4.5%); the close falls 3% under the fill price;
# or 56 candles pass without the close getting 0.2% above the fill
# price. After an exit the asset waits 12 candles and its spread must
# fall back under 0.1% before it can be bought again, so a failed
# signal has to reset before it can spend money a second time.
#
# Two guards close the design. An entry with no filled trade ranks
# below every entry that traded, so if nothing has filled by step
# 250 the bot buys 20% of the asset with the strongest spread and
# guards it with a tight 0.8% trailing stop, retrying on later
# steps (up to step 286, the last decision that can still fill) if
# a missing candle lapses the order; the fallback sits later
# than in the third version because a forced trade only has to
# exist, and every candle it is not held is a candle it cannot lose
# money. If a real entry signal fires while that fallback position
# is open, the position is topped up by 20% and treated as a normal
# trade from then on, so the guard cannot block the rally it was
# waiting for. And no fresh entry starts at or after step 282, where
# the remaining candles cannot earn back the round-trip fee.
#
# The bot mirrors the replay ledger in exact integer arithmetic:
# pBTC amounts, value floored as qty * price // 10^12, the fee
# floored as x * 9970 // 10000, a buy spending holdings * pct // 100
# with holdings marked at the latest closes as of that line, fills
# at the next step's opens, and an order dropped when its asset
# skips a step. One gap needs care: the replay fills every pending
# order at the start of a step, so when this bot answers the ETH
# line its holdings already reflect SOL and RAY fills at opens it
# has not seen. It bounds that unseen movement (holdings at most 1%
# of pending notional higher, sell proceeds at most 2% lower) and
# shrinks a buy until the spend still clears the replay's balance
# check under the worst bound. A buy the replay refused while the
# bot had booked it would corrupt every later decision; a slightly
# smaller buy costs almost nothing.
#
# Protocol: one JSON candle line in, one JSON decision line out,
# flushed, until stdin closes. A line that cannot be read is
# answered with a hold. Standard library only; no files, no clock,
# no network, deterministic.

import json
import sys

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
START = PBTC
HOLD = {"action": "hold"}
ASSETS = ("ETH", "SOL", "RAY")

# Trend readings.
FAST = 7            # fast average span, candles
SLOW = 28           # slow average span, candles
TREND = 48          # trend average span, candles
WARM = 30           # candles required before spread readings count
THETA = 0.0085      # trend entry: fast/slow spread above this
MOM_N = 16          # short momentum lookback, candles
MOM_MIN = 0.005     # trend entry: return over MOM_N above this
LONG_N = 32         # long momentum lookback, candles
LONG_MIN = -0.002   # trend entry: return over LONG_N above this
ER_N = 32           # efficiency lookback, candles
ER_MIN = 0.20       # trend entry: efficiency ratio at least this
BREADTH_SPREAD = 0.003  # an asset counts toward breadth above this spread
MIN_BREADTH = 2     # assets that must count, including this one
RS_N = 24           # relative-strength lookback, candles
RS_RANK_MAX = 2     # weakest asset of three is not bought

# Breakout entry.
BO_N = 32           # breakout lookback, candles
BO_MARGIN = 0.003   # close must beat the BO_N high by this
BO_RET4 = 0.014     # 4-candle return at least this
BO_RET16 = 0.008    # 16-candle return at least this
BO_ER = 0.25        # 16-candle efficiency ratio at least this
BO_LONG_MIN = -0.005  # return over LONG_N above this

# Sizing.
ALLOC_SHARES = (0.48, 0.38, 0.30)  # budget shares by strength rank
VOL_REF = 0.0022    # typical mean absolute 15-minute return
VADJ_LO = 0.82      # volatility adjustment clamp
VADJ_HI = 1.12
STRENGTH = 6.0      # extra percent per 1% of spread above THETA
PER_CAP = 0.65      # one asset, share of holdings
EXP_CAP = 1.0       # all positions plus pending buys, share of holdings
ADD_PCT = 20        # scale-in tranche
MAX_ADDS = 2
ADD_SPREAD = 0.003  # spread must beat the entry spread by this to add
ADD_GAP = 4         # candles between tranches

# Banking gains: sell part of a winning position at fixed gains
# over the fill price. The sell percent is of total holdings, the
# only unit the market takes; against a position of 30 to 40% of
# holdings, 25% sells roughly two thirds of it.
TRIM1_GAIN = 0.075  # first trim at this gain over the fill
TRIM1_PCT = 25      # sell this percent of holdings
TRIM2_GAIN = 0.09   # second trim at this gain over the fill
TRIM2_PCT = 20      # sell this percent of holdings

# Exits.
EXIT_BAND = 0.001   # sell when the spread falls below minus this
TRAIL_K = 8.0       # trailing stop: this many typical candle moves
TRAIL_MIN = 0.025
TRAIL_MAX = 0.045
HARD_STOP = 0.03    # sell this far under the fill price
TIME_STOP = 56      # candles allowed to get TIME_GAIN above the fill
TIME_GAIN = 0.002
COOLDOWN = 12       # candles after an exit before re-entry
REARM = 0.001       # spread must fall under this to re-arm an asset

# Guards.
FALLBACK_STEP = 250
FALLBACK_TRAIL = 0.008
LAST_ENTRY = 282


def _value(qty, price):
    return qty * price // PBTC


def _after_fee(x):
    return x * 9970 // 10000


def _vol_adjustment(vol):
    """Sizing multiplier from one asset's volatility: a calmer asset
    is bought a little larger, a jumpier one a little smaller,
    clamped so neither effect can dominate the budget split."""
    if vol <= 0:
        return 1.0
    return min(VADJ_HI, max(VADJ_LO, VOL_REF / vol))


class Series:
    """Price history and readings for one asset."""

    __slots__ = (
        "count", "closes", "moves", "spreads", "trend_line",
        "raw_fast", "raw_slow", "raw_trend", "vol", "prev_close",
    )

    def __init__(self):
        self.count = 0
        self.closes = []
        self.moves = []        # absolute one-candle returns
        self.spreads = []
        self.trend_line = []
        self.raw_fast = 0.0    # uncorrected exponential sums
        self.raw_slow = 0.0
        self.raw_trend = 0.0
        self.vol = 0.0         # average absolute one-candle return
        self.prev_close = 0

    def _average(self, raw, span):
        # Bias-corrected exponential average: the raw sum divided by
        # the weight actually accumulated, so early readings are not
        # dragged toward zero.
        k = 2.0 / (span + 1)
        weight = 1.0 - (1.0 - k) ** self.count
        return raw / weight if weight > 0 else 0.0

    def fast(self):
        return self._average(self.raw_fast, FAST)

    def slow(self):
        return self._average(self.raw_slow, SLOW)

    def trend(self):
        return self._average(self.raw_trend, TREND)

    def spread(self):
        if self.count < WARM:
            return None
        slow = self.slow()
        if slow <= 0:
            return None
        return self.fast() / slow - 1.0

    def ret(self, n):
        if len(self.closes) <= n:
            return None
        return self.closes[-1] / self.closes[-1 - n] - 1.0

    def efficiency(self, n):
        """Net move over n candles divided by the distance travelled.
        Near 1 the path was a straight line; near 0 it wandered."""
        if len(self.closes) <= n or len(self.moves) < n:
            return None
        travelled = sum(self.moves[-n:])
        if travelled <= 0:
            return 0.0
        return abs(self.closes[-1] / self.closes[-1 - n] - 1.0) / travelled

    def update(self, close):
        price = float(close)
        for span, attr in ((FAST, "raw_fast"), (SLOW, "raw_slow"),
                           (TREND, "raw_trend")):
            k = 2.0 / (span + 1)
            setattr(self, attr, getattr(self, attr) * (1.0 - k) + price * k)
        if self.prev_close > 0:
            move = abs(price / self.prev_close - 1.0)
            self.moves.append(move)
            if len(self.moves) > 64:
                self.moves.pop(0)
            if self.vol == 0.0:
                self.vol = move
            else:
                self.vol += (2.0 / 25.0) * (move - self.vol)
        self.prev_close = close
        self.count += 1
        self.closes.append(close)
        if len(self.closes) > 80:
            self.closes.pop(0)
        spread = self.spread()
        self.spreads.append(spread if spread is not None else 0.0)
        if len(self.spreads) > 8:
            self.spreads.pop(0)
        self.trend_line.append(self.trend())
        if len(self.trend_line) > 16:
            self.trend_line.pop(0)
        return spread


class Position:
    """Ledger and trade state for one asset."""

    __slots__ = (
        "qty", "pending", "peak", "fill_ref", "entry_spread",
        "entry_at", "adds", "last_add_at", "exit_at", "fallback",
        "armed", "trims",
    )

    def __init__(self):
        self.qty = 0
        self.pending = None     # (side, amount, decided_t)
        self.peak = 0           # highest close since entry
        self.fill_ref = 0       # fill open of the first tranche
        self.entry_spread = 0.0
        self.entry_at = -10 ** 9
        self.adds = 0
        self.last_add_at = -10 ** 9
        self.exit_at = -10 ** 9
        self.fallback = False
        self.armed = True
        self.trims = 0          # gain-banking trims taken this trade


class Bot:
    """One decision per candle. decide(cd) takes a candle dict with
    keys asset, t, o, h, l, c (integer pBTC prices) and returns a
    decision dict ready to serialise."""

    def __init__(self):
        self.btc = START
        self.series = {a: Series() for a in ASSETS}
        self.positions = {a: Position() for a in ASSETS}
        self.latest = {}
        self.filled = 0
        self.step_index = -1
        self._last_t = None

    # -- ledger mirror -------------------------------------------------

    def equity(self):
        total = self.btc
        for asset, pos in self.positions.items():
            if pos.qty > 0:
                total += _value(pos.qty, self.latest[asset])
        return total

    def _settle(self, pos, series, cd):
        """Apply the pending order at this candle, the way the replay
        does at the start of a step: fill at this open when this is
        the very next step, drop the order when the asset skipped a
        step."""
        pend = pos.pending
        if pend is None:
            return
        pos.pending = None
        side, amount, decided_t = pend
        if cd["t"] != decided_t + STEP_MS:
            return
        if side == "buy":
            qty = _after_fee(amount) * PBTC // cd["o"]
            if qty == 0:
                return
            self.btc -= amount
            if pos.qty == 0:
                pos.peak = max(cd["o"], cd["c"])
                pos.fill_ref = cd["o"]
                pos.entry_at = series.count
                pos.trims = 0
            pos.qty += qty
            self.filled += 1
        else:
            self.btc += _after_fee(_value(amount, cd["o"]))
            pos.qty -= amount
            self.filled += 1
            if pos.qty <= 0:
                pos.qty = 0
                pos.fallback = False
                pos.adds = 0
                pos.trims = 0

    def _committed(self):
        """Value already committed to the market: open positions at
        their latest closes plus the spends of buys still waiting to
        fill."""
        held = sum(_value(pos.qty, self.latest[a])
                   for a, pos in self.positions.items() if pos.qty > 0)
        pending = sum(pos.pending[1] for pos in self.positions.values()
                      if pos.pending is not None and pos.pending[0] == "buy")
        return held + pending

    # -- cross-asset readings ------------------------------------------

    def _breadth(self):
        count = 0
        for asset in ASSETS:
            spread = self.series[asset].spread()
            if spread is not None and spread > BREADTH_SPREAD:
                count += 1
        return count

    def _rank(self, asset):
        """Relative-strength rank over RS_N candles, 1 is strongest."""
        scored = []
        for name in ASSETS:
            ret = self.series[name].ret(RS_N)
            if ret is not None:
                scored.append((ret, name))
        scored.sort(reverse=True)
        for i, (_ret, name) in enumerate(scored):
            if name == asset:
                return i + 1
        return len(ASSETS) + 1

    def _strongest(self, asset):
        """The asset with the best current spread; ties go to the
        earlier asset in ETH, SOL, RAY order so exactly one fallback
        buy fires."""
        best_asset, best_spread = None, None
        for name in ASSETS:
            spread = self.series[name].spread()
            if spread is not None and (best_spread is None
                                       or spread > best_spread):
                best_asset, best_spread = name, spread
        return best_asset == asset

    # -- decisions -----------------------------------------------------

    def decide(self, cd):
        asset, t = cd["asset"], cd["t"]
        if t != self._last_t:
            self._last_t = t
            self.step_index += 1
        series = self.series[asset]
        pos = self.positions[asset]
        self._settle(pos, series, cd)
        self.latest[asset] = cd["c"]
        spread = series.update(cd["c"])
        if spread is not None and spread < REARM:
            pos.armed = True
        if pos.qty > 0 and cd["c"] > pos.peak:
            pos.peak = cd["c"]
        equity = self.equity()
        if pos.qty > 0:
            return self._hold_or_exit(pos, series, cd, equity, spread)
        return self._enter_or_hold(pos, series, cd, equity, spread)

    def _trail(self, pos, series):
        if pos.fallback:
            return FALLBACK_TRAIL
        if series.vol <= 0:
            return TRAIL_MIN
        return min(TRAIL_MAX, max(TRAIL_MIN, TRAIL_K * series.vol))

    def _sell(self, pos, series, cd, equity, pct, full):
        # A sell of N% asks for N% of holdings in this asset; asking
        # for at least the position closes it. A full sell also ends
        # the trade: the cooldown clock starts and the asset must
        # re-arm before it can be bought again. A trim leaves the
        # trade running.
        qty = equity * PBTC // cd["c"] if cd["c"] > 0 else 0
        want = qty * pct // 100
        if want == 0:
            return HOLD
        pos.pending = ("sell", pos.qty if want >= pos.qty else want,
                       cd["t"])
        if full:
            pos.exit_at = series.count
            pos.armed = False
        return {"action": "sell", "pct": pct}

    def _hold_or_exit(self, pos, series, cd, equity, spread):
        close = cd["c"]
        stopped = pos.peak > 0 and close <= pos.peak * (1.0 - self._trail(pos, series))
        hard = pos.fill_ref > 0 and close <= pos.fill_ref * (1.0 - HARD_STOP)
        faded = spread is not None and spread < -EXIT_BAND
        timed_out = (
            series.count - pos.entry_at >= TIME_STOP
            and pos.fill_ref > 0
            and close <= pos.fill_ref * (1.0 + TIME_GAIN)
        )
        if stopped or hard or faded or timed_out:
            return self._sell(pos, series, cd, equity, 100, full=True)
        # A fallback position that meets a real entry signal becomes
        # a normal trade: top it up once and drop the tight guard
        # stop, so the eligibility guard cannot cap the rally it was
        # waiting for.
        if (
            pos.fallback
            and self.step_index < LAST_ENTRY
            and (self._breakout_ok(series, cd)
                 or self._trend_ok(series, cd, spread))
        ):
            pos.fallback = False
            pos.entry_spread = spread if spread is not None else 0.0
            return self._buy(pos, series, cd, equity, ADD_PCT, add=True)
        # Bank part of a large gain. The score multiplies the final
        # BTC by one minus the worst drawdown, so a reversal late in
        # a winning trade costs twice: it cuts the balance and it
        # sets the drawdown factor. Selling part of the position at
        # a 7.5% gain, and more at 9%, moves that part of the gain
        # into BTC where no later candle can reach it, while the
        # remainder keeps the upside.
        if not pos.fallback and pos.fill_ref > 0:
            gain = close / pos.fill_ref - 1.0
            if pos.trims < 2 and gain >= TRIM2_GAIN:
                pos.trims = 2
                return self._sell(pos, series, cd, equity, TRIM2_PCT,
                                  full=False)
            if pos.trims < 1 and gain >= TRIM1_GAIN:
                pos.trims = 1
                return self._sell(pos, series, cd, equity, TRIM1_PCT,
                                  full=False)
        # Scale in only on proof: a new high for the trade, a spread
        # stronger than the one that justified entering, and room
        # under the per-asset cap. Never after a trim: banked gains
        # stay banked.
        if (
            not pos.fallback
            and pos.trims == 0
            and pos.adds < MAX_ADDS
            and series.count - pos.last_add_at >= ADD_GAP
            and self.step_index < LAST_ENTRY
            and spread is not None
            and close >= pos.peak
            and spread >= pos.entry_spread + ADD_SPREAD
        ):
            held_share = _value(pos.qty, close) / equity if equity > 0 else 1.0
            if held_share < PER_CAP:
                return self._buy(pos, series, cd, equity, ADD_PCT, add=True)
        return HOLD

    def _breakout_ok(self, series, cd):
        if len(series.closes) <= BO_N:
            return False
        high = max(series.closes[-BO_N - 1:-1])
        if cd["c"] < high * (1.0 + BO_MARGIN):
            return False
        ret4 = series.ret(4)
        if ret4 is None or ret4 < BO_RET4:
            return False
        ret16 = series.ret(16)
        if ret16 is None or ret16 < BO_RET16:
            return False
        longer = series.ret(LONG_N)
        if longer is None or longer < BO_LONG_MIN:
            return False
        eff = series.efficiency(16)
        if eff is None or eff < BO_ER:
            return False
        if cd["c"] <= series.slow():
            return False
        if self._breadth() < MIN_BREADTH:
            return False
        if self._rank(cd["asset"]) > RS_RANK_MAX:
            return False
        return True

    def _trend_ok(self, series, cd, spread):
        if spread is None or spread <= THETA:
            return False
        if len(series.spreads) < 5 or series.spreads[-1] <= series.spreads[-5]:
            return False
        mom = series.ret(MOM_N)
        if mom is None or mom <= MOM_MIN:
            return False
        longer = series.ret(LONG_N)
        if longer is None or longer <= LONG_MIN:
            return False
        eff = series.efficiency(ER_N)
        if eff is None or eff < ER_MIN:
            return False
        if cd["c"] <= series.trend():
            return False
        if (len(series.trend_line) < 9
                or series.trend_line[-1] <= series.trend_line[-9]):
            return False
        if self._breadth() < MIN_BREADTH:
            return False
        if self._rank(cd["asset"]) > RS_RANK_MAX:
            return False
        return True

    def _enter_or_hold(self, pos, series, cd, equity, spread):
        # The eligibility fallback outranks the late-entry cutoff: a
        # forced 20% buy decided at step 286 still fills at step
        # 287 and counts as the trade the entry needs, while a
        # signal entry that late cannot earn its fee back.
        forced = (
            self.filled == 0
            and FALLBACK_STEP <= self.step_index <= 286
            and self._strongest(cd["asset"])
            and not any(p.pending is not None and p.pending[0] == "buy"
                        for p in self.positions.values())
        )
        if forced:
            return self._buy(pos, series, cd, equity, 20,
                             forced=True, spread=spread)
        if self.step_index >= LAST_ENTRY:
            return HOLD
        if series.count - pos.exit_at <= COOLDOWN:
            return HOLD
        if not pos.armed:
            return HOLD
        if self._breakout_ok(series, cd) or self._trend_ok(series, cd, spread):
            return self._buy(pos, series, cd, equity,
                             self._size(series, cd["asset"], spread),
                             spread=spread)
        return HOLD

    def _size(self, series, asset, spread):
        """Budget share by relative-strength rank, adjusted for
        volatility and spread strength. The shares sum to more than
        the budget on purpose: the exposure cap in _buy trims the
        total, and the rank split keeps a late-decided asset from
        being starved by the ones decided before it in the step."""
        rank = self._rank(asset)
        share = ALLOC_SHARES[min(rank, len(ALLOC_SHARES)) - 1]
        pct = EXP_CAP * 100 * share * _vol_adjustment(series.vol)
        if spread is not None:
            pct += STRENGTH * max(0.0, spread - THETA) * 100
        return max(20, min(90, round(pct)))

    def _pending_bounds(self, cd):
        """Split open orders into the three amounts the buy bound
        needs: buys from the last step still settling at this step's
        opens, the marked value of sells settling the same way, and
        buys already decided on this very step."""
        pend_buy = 0
        pend_sell_val = 0
        waiting = 0
        for name, other in self.positions.items():
            if other.pending is None:
                continue
            side, amount, decided_t = other.pending
            if decided_t == cd["t"]:
                if side == "buy":
                    waiting += amount
            elif side == "buy":
                pend_buy += amount
            else:
                pend_sell_val += _value(amount, self.latest[name])
        return pend_buy, pend_sell_val, waiting

    def _buy(self, pos, series, cd, equity, pct, forced=False,
             add=False, spread=None):
        if equity <= 0 or self._committed() / equity >= EXP_CAP:
            return HOLD
        # Bound the fills this bot cannot see yet (see the header
        # note): pending orders from the last step settle at this
        # step's opens, some of them after this line in the step
        # order. Assume holdings come in 1% of pending notional
        # higher and sell proceeds 2% lower, and shrink the buy
        # until it still clears.
        pend_buy, pend_sell_val, waiting = self._pending_bounds(cd)
        equity_hi = equity + (pend_buy + pend_sell_val) * 10 // 1000
        btc_lo = self.btc - pend_buy + pend_sell_val * 980 // 1000
        room = btc_lo - waiting
        if room <= 0:
            return HOLD
        max_pct = room * 100 // equity_hi if equity_hi > 0 else 0
        if pct > max_pct:
            pct = max_pct
        cap_room = int(equity * EXP_CAP) - self._committed()
        if cap_room <= 0:
            return HOLD
        if pct > cap_room * 100 // equity:
            pct = cap_room * 100 // equity
        per_room = int(equity * PER_CAP) - (
            _value(pos.qty, self.latest[cd["asset"]]) if pos.qty > 0 else 0
        ) - (pos.pending[1] if pos.pending and pos.pending[0] == "buy" else 0)
        if per_room <= 0:
            return HOLD
        if pct > per_room * 100 // equity:
            pct = per_room * 100 // equity
        if pct < 20:
            return HOLD
        spend = equity * pct // 100
        if spend <= 0:
            return HOLD
        pos.pending = ("buy", spend, cd["t"])
        if add:
            pos.adds += 1
            pos.last_add_at = series.count
        else:
            pos.fallback = forced
            pos.entry_spread = spread if spread is not None else 0.0
            pos.last_add_at = series.count
        return {"action": "buy", "pct": pct}


# -- protocol shell ----------------------------------------------------

def parse_candle(line):
    """One harness line as a candle dict, or None when unreadable."""
    try:
        raw = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(raw, dict):
        return None
    asset, t = raw.get("asset"), raw.get("t")
    if not isinstance(asset, str) or type(t) is not int:
        return None
    if asset not in ASSETS:
        return None
    candle = {"asset": asset, "t": t}
    for key, short in (("open", "o"), ("high", "h"), ("low", "l"),
                       ("close", "c")):
        value = raw.get(key)
        if not (isinstance(value, str) and value.isascii()
                and value.isdigit() and len(value) <= 20):
            return None
        candle[short] = int(value)
    if candle["o"] <= 0 or candle["c"] <= 0:
        return None
    return candle


def main():
    bot = Bot()
    source = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw_line = source.readline()
        if not raw_line:
            return
        line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
        candle = parse_candle(line)
        decision = bot.decide(candle) if candle is not None else HOLD
        out.write(json.dumps(decision, separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
