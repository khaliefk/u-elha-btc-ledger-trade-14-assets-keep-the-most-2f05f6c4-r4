"""Long-only trend bot for the BTC Ledger replay.

The replay starts the bot with 1 BTC, sends one 15-minute candle per
line for ETH, SOL and RAY quoted in BTC, and scores the final BTC
balance multiplied by one minus the worst drawdown of the equity
curve. Orders are whole percents of total holdings, fill at the next
candle's open, and pay 0.3% per fill.

This bot buys strength only when several readings agree: a fast
average well above a slow one or a close breaking the recent high,
momentum over two horizons, a directional price path, company from
the other assets, and relative strength that is not the weakest of
the three. Position size follows the 24-candle strength ranking,
shrunk for volatile assets and capped so total exposure stays at or
below the whole balance. A position that gains 7.5% sells a quarter
of holdings back into BTC, and at 9% it sells another fifth; what
remains keeps riding under the normal exits. Positions close when
the trend spread turns negative, when price falls a
volatility-scaled distance under its peak, when it drops 3% under
the fill price, or when 56 candles pass without progress. If no
trade has filled by step 250 the bot buys 20% of the strongest
asset so the entry clears the one-trade bar, guarded by a tight
0.8% trailing stop.

Balances are tracked with the replay's integer ledger (pBTC units,
floored value and fee arithmetic), so sizing decisions use the same
numbers the replay will use. Buys decided while another asset's
fill is still unseen are shrunk until they clear the replay's
balance check under a conservative bound on that unseen fill.

Standard library only. Reads candle lines on stdin, writes one
decision line per candle on stdout, exits at end of input.
"""

import json
import sys

# ------------------------------------------------------------------
# Window and protocol constants
# ------------------------------------------------------------------

ASSETS = ("ETH", "SOL", "RAY")
STEP_MS = 900_000
WINDOW_STEPS = 288
LAST_FILLABLE_STEP = WINDOW_STEPS - 2      # decisions after this cannot fill
ENTRY_STOP_STEP = 282                      # no fresh entries at or after here
FALLBACK_FIRST_STEP = 250
MIN_HISTORY = 33                           # candles before signals may fire
START_PBTC = 10 ** 12
QTY_SCALE = 10 ** 12
FEE_NUM = 9970                             # keep 9970/10000 after the 0.3% fee
FEE_DEN = 10_000

# ------------------------------------------------------------------
# Indicator and rule parameters
# ------------------------------------------------------------------

FAST_SPAN = 7
SLOW_SPAN = 28
TREND_SPAN = 48
VOL_SPAN = 28
VOL_REFERENCE = 0.0022
VOL_ADJ_MIN = 0.82
VOL_ADJ_MAX = 1.12

TREND_SPREAD_BAR = 0.0085
SPREAD_RISE_LOOKBACK = 4
RET_MID_SPAN = 16
RET_LONG_SPAN = 32
RET_RANK_SPAN = 24
RET_SHORT_SPAN = 4
TREND_RISE_LOOKBACK = 8
BREADTH_SPREAD_BAR = 0.003
BREADTH_MIN_COUNT = 2

BREAKOUT_HIGH_SPAN = 32
BREAKOUT_MARGIN_NUM = 1003                 # close must beat the high by 0.3%
BREAKOUT_MARGIN_DEN = 1000

RANK_SHARES = {1: 48, 2: 38, 3: 30}
TOTAL_EXPOSURE_CAP = 100.0
ASSET_EXPOSURE_CAP = 65.0
SPREAD_BOOST_PER_POINT = 600.0             # +6 points per 1% over the bar

ADD_PCT = 20
MAX_ADDS = 2
ADD_GAP_STEPS = 4
ADD_SPREAD_GAIN = 0.003

BANK_ONE_GAIN_NUM = 1075                   # +7.5% over the first fill
BANK_ONE_GAIN_DEN = 1000
BANK_ONE_PCT = 25
BANK_TWO_GAIN_NUM = 109                    # +9% over the first fill
BANK_TWO_GAIN_DEN = 100
BANK_TWO_PCT = 20

EXIT_SPREAD_FLOOR = -0.001
TRAIL_VOL_MULT = 8.0
TRAIL_MIN = 0.025
TRAIL_MAX = 0.045
HARD_STOP_NUM = 97                         # 3% under the first fill
HARD_STOP_DEN = 100
PROGRESS_NUM = 1002                        # 0.2% over the first fill
PROGRESS_DEN = 1000
TIME_STOP_CANDLES = 56
COOLDOWN_CANDLES = 12
REARM_SPREAD_CEIL = 0.001

FALLBACK_PCT = 20
FALLBACK_TRAIL = 0.008


def _ema_alpha(span):
    return 2.0 / (span + 1)


def _value(qty, price):
    return qty * price // QTY_SCALE


def _after_fee(amount):
    return amount * FEE_NUM // FEE_DEN


class SeriesTracker:
    """Per-asset readings built from that asset's own candles.

    Averages use the bias-corrected exponential form: a weighted
    sum and a weight sum are carried separately and divided, which
    keeps the first readings usable without seeding them with the
    first close.
    """

    __slots__ = (
        "closes", "spreads", "trends", "count", "prev_close",
        "fast_num", "fast_den", "slow_num", "slow_den",
        "trend_num", "trend_den", "vol_num", "vol_den",
        "latest_close", "spread", "vol",
    )

    def __init__(self):
        self.closes = []
        self.spreads = []
        self.trends = []
        self.count = 0
        self.prev_close = None
        self.fast_num = self.fast_den = 0.0
        self.slow_num = self.slow_den = 0.0
        self.trend_num = self.trend_den = 0.0
        self.vol_num = self.vol_den = 0.0
        self.latest_close = None
        self.spread = None
        self.vol = None

    def add_candle(self, close):
        a_fast = _ema_alpha(FAST_SPAN)
        a_slow = _ema_alpha(SLOW_SPAN)
        a_trend = _ema_alpha(TREND_SPAN)
        self.fast_num = (1.0 - a_fast) * self.fast_num + close
        self.fast_den = (1.0 - a_fast) * self.fast_den + 1.0
        self.slow_num = (1.0 - a_slow) * self.slow_num + close
        self.slow_den = (1.0 - a_slow) * self.slow_den + 1.0
        self.trend_num = (1.0 - a_trend) * self.trend_num + close
        self.trend_den = (1.0 - a_trend) * self.trend_den + 1.0
        fast = self.fast_num / self.fast_den
        slow = self.slow_num / self.slow_den
        trend = self.trend_num / self.trend_den
        self.spread = fast / slow - 1.0
        if self.prev_close is not None:
            a_vol = _ema_alpha(VOL_SPAN)
            move = abs(close / self.prev_close - 1.0)
            self.vol_num = (1.0 - a_vol) * self.vol_num + move
            self.vol_den = (1.0 - a_vol) * self.vol_den + 1.0
            self.vol = self.vol_num / self.vol_den
        self.prev_close = close
        self.closes.append(close)
        self.spreads.append(self.spread)
        self.trends.append(trend)
        self.count += 1
        self.latest_close = close

    def slow_average(self):
        return self.slow_num / self.slow_den

    def trend_average(self):
        return self.trend_num / self.trend_den

    def pct_return(self, span):
        if self.count <= span:
            return None
        return self.closes[-1] / self.closes[-1 - span] - 1.0

    def efficiency(self, span):
        if self.count <= span:
            return None
        travelled = 0
        for i in range(self.count - span, self.count):
            travelled += abs(self.closes[i] - self.closes[i - 1])
        if travelled == 0:
            return 0.0
        return abs(self.closes[-1] - self.closes[-1 - span]) / travelled

    def prior_high(self, span):
        if self.count <= span:
            return None
        return max(self.closes[-1 - span:-1])


class PositionState:
    """One asset's open position as the bot's ledger sees it."""

    __slots__ = (
        "qty", "first_fill_price", "fill_candle_count", "peak_price",
        "entry_spread", "adds_done", "last_add_step", "banked_first",
        "banked_second", "trimmed", "is_fallback", "made_progress",
    )

    def __init__(self):
        self.qty = 0
        self.first_fill_price = None
        self.fill_candle_count = None
        self.peak_price = None
        self.entry_spread = None
        self.adds_done = 0
        self.last_add_step = -10 ** 9
        self.banked_first = False
        self.banked_second = False
        self.trimmed = False
        self.is_fallback = False
        self.made_progress = False

    def clear(self):
        self.qty = 0
        self.first_fill_price = None
        self.fill_candle_count = None
        self.peak_price = None
        self.entry_spread = None
        self.adds_done = 0
        self.banked_first = False
        self.banked_second = False
        self.trimmed = False
        self.is_fallback = False
        self.made_progress = False


class TrendBot:
    def __init__(self):
        self.trackers = {a: SeriesTracker() for a in ASSETS}
        self.positions = {a: PositionState() for a in ASSETS}
        self.btc = START_PBTC
        self.pending = []            # orders decided, not yet settled here
        self.filled_trades = 0
        self.first_t = None
        self.current_step = -1
        self.last_t = {a: None for a in ASSETS}
        self.cooldown_until = {a: -1 for a in ASSETS}
        self.awaiting_reset = {a: False for a in ASSETS}
        self.reset_seen = {a: True for a in ASSETS}

    # --------------------------------------------------------------
    # Ledger mirror
    # --------------------------------------------------------------

    def total_holdings(self):
        total = self.btc
        for asset in ASSETS:
            qty = self.positions[asset].qty
            if qty > 0:
                total += _value(qty, self.trackers[asset].latest_close)
        return total

    def exposure_percent(self, holdings):
        held = 0
        for asset in ASSETS:
            qty = self.positions[asset].qty
            if qty > 0:
                held += _value(qty, self.trackers[asset].latest_close)
        held += sum(o["amount"] for o in self.pending if o["side"] == "buy")
        return held * 100.0 / holdings

    def asset_percent(self, asset, holdings):
        qty = self.positions[asset].qty
        if qty <= 0:
            return 0.0
        return _value(qty, self.trackers[asset].latest_close) * 100.0 / holdings

    def _buy_clears_replay_check(self, pct, step, holdings):
        """Worst-case balance check for a buy of pct percent.

        Orders from the previous step for assets whose lines have
        not arrived yet have already filled in the replay at opens
        this bot has not seen. Holdings are bounded at most 1% of
        that pending notional higher than the mirror shows, and
        sell proceeds at most 2% lower. The buy must still clear
        the replay's check (spend against balance less waiting
        buys) under those bounds.
        """
        notional = 0
        unseen_buy_spend = 0
        unseen_sell_proceeds = 0
        for order in self.pending:
            if order["fill_step"] != step:
                continue
            if order["side"] == "buy":
                notional += order["amount"]
                unseen_buy_spend += order["amount"]
            else:
                marked = _value(order["amount"],
                                self.trackers[order["asset"]].latest_close)
                notional += marked
                unseen_sell_proceeds += _after_fee(marked)
        holdings_high = holdings + notional // 100
        waiting = sum(o["amount"] for o in self.pending
                      if o["side"] == "buy" and o["fill_step"] > step)
        balance_low = (self.btc - unseen_buy_spend - waiting
                       + unseen_sell_proceeds * 98 // 100)
        return holdings_high * pct // 100 <= balance_low

    def _shrink_buy(self, pct, step, holdings):
        while pct >= 20 and not self._buy_clears_replay_check(pct, step, holdings):
            pct -= 1
        return pct

    def _settle_fills(self, asset, step, open_px, close_px):
        tracker = self.trackers[asset]
        position = self.positions[asset]
        remaining = []
        for order in self.pending:
            if order["asset"] != asset or order["fill_step"] != step:
                remaining.append(order)
                continue
            if order["side"] == "buy":
                bought = _after_fee(order["amount"]) * QTY_SCALE // open_px
                if bought == 0:
                    continue            # quantity floored to zero: no fill
                was_flat = position.qty == 0
                self.btc -= order["amount"]
                position.qty += bought
                self.filled_trades += 1
                if was_flat:
                    position.first_fill_price = open_px
                    position.fill_candle_count = tracker.count + 1
                    position.peak_price = max(open_px, close_px)
                    position.entry_spread = order["entry_spread"]
                    position.adds_done = 0
                    position.last_add_step = -10 ** 9
                    position.banked_first = False
                    position.banked_second = False
                    position.trimmed = False
                    position.made_progress = False
                    position.is_fallback = order["kind"] == "fallback"
                elif order["kind"] == "topup":
                    position.is_fallback = False
                    position.entry_spread = order["entry_spread"]
                    position.adds_done = 0
                    position.last_add_step = order["decided_step"]
            else:
                gross = _value(order["amount"], open_px)
                self.btc += _after_fee(gross)
                position.qty -= order["amount"]
                self.filled_trades += 1
                if position.qty == 0:
                    self.cooldown_until[asset] = tracker.count + 1 + COOLDOWN_CANDLES
                    self.awaiting_reset[asset] = True
                    self.reset_seen[asset] = False
                    position.clear()
        self.pending = remaining

    def _drop_lapsed_orders(self, step):
        # An order whose asset had no candle at its fill step never
        # fills in the replay; forget it the same way here.
        self.pending = [o for o in self.pending if o["fill_step"] >= step]

    def _place_buy(self, asset, pct, step, holdings, kind, entry_spread):
        order = {
            "asset": asset, "side": "buy", "pct": pct,
            "amount": holdings * pct // 100,
            "decided_step": step, "fill_step": step + 1,
            "kind": kind, "entry_spread": entry_spread,
        }
        self.pending.append(order)
        return {"action": "buy", "pct": pct}

    def _place_sell(self, asset, pct, step, holdings, close_px):
        position = self.positions[asset]
        already_selling = sum(o["amount"] for o in self.pending
                              if o["side"] == "sell" and o["asset"] == asset)
        left = position.qty - already_selling
        if left <= 0:
            return {"action": "hold"}
        wanted = holdings * pct // 100
        qty = wanted * QTY_SCALE // close_px
        if qty <= 0:
            return {"action": "hold"}
        if qty >= left:
            qty = left
        order = {
            "asset": asset, "side": "sell", "pct": pct, "amount": qty,
            "decided_step": step, "fill_step": step + 1,
            "kind": "sell", "entry_spread": None,
        }
        self.pending.append(order)
        return {"action": "sell", "pct": pct}

    def _fixed_buy(self, asset, pct, step, holdings, kind, entry_spread):
        """A buy at a fixed percent (add, top-up, fallback)."""
        if pct > TOTAL_EXPOSURE_CAP - self.exposure_percent(holdings):
            return {"action": "hold"}
        if pct > ASSET_EXPOSURE_CAP - self.asset_percent(asset, holdings):
            return {"action": "hold"}
        if self._shrink_buy(pct, step, holdings) != pct:
            return {"action": "hold"}
        return self._place_buy(asset, pct, step, holdings, kind, entry_spread)

    # --------------------------------------------------------------
    # Signal readings shared across assets
    # --------------------------------------------------------------

    def _breadth_confirmed(self):
        strong = 0
        for asset in ASSETS:
            spread = self.trackers[asset].spread
            if spread is not None and spread > BREADTH_SPREAD_BAR:
                strong += 1
        return strong >= BREADTH_MIN_COUNT

    def _strength_rank(self, asset):
        """Rank by 24-candle return, 1 strongest; also flags weakest."""
        mine = self.trackers[asset].pct_return(RET_RANK_SPAN)
        if mine is None:
            return None, True
        stronger = 0
        for other in ASSETS:
            if other == asset:
                continue
            theirs = self.trackers[other].pct_return(RET_RANK_SPAN)
            if theirs is not None and theirs > mine:
                stronger += 1
        return stronger + 1, stronger >= 2

    def _entry_signal(self, asset):
        tracker = self.trackers[asset]
        if tracker.count < MIN_HISTORY:
            return False
        close = tracker.closes[-1]
        ret_short = tracker.pct_return(RET_SHORT_SPAN)
        ret_mid = tracker.pct_return(RET_MID_SPAN)
        ret_long = tracker.pct_return(RET_LONG_SPAN)
        eff_mid = tracker.efficiency(RET_MID_SPAN)
        eff_long = tracker.efficiency(RET_LONG_SPAN)
        if None in (ret_short, ret_mid, ret_long, eff_mid, eff_long):
            return False
        if not self._breadth_confirmed():
            return False
        _, weakest = self._strength_rank(asset)
        if weakest:
            return False
        # Trend path: spread wide and rising, momentum positive on
        # both horizons, directional path, price over a rising
        # long average.
        spread_then = tracker.spreads[-1 - SPREAD_RISE_LOOKBACK]
        trend = tracker.trend_average()
        trend_then = tracker.trends[-1 - TREND_RISE_LOOKBACK]
        if (tracker.spread > TREND_SPREAD_BAR
                and tracker.spread > spread_then
                and ret_mid > 0.005
                and ret_long > -0.002
                and eff_long >= 0.20
                and close > trend
                and trend > trend_then):
            return True
        # Breakout path: close through the recent high with a fast
        # short return behind it.
        high = tracker.prior_high(BREAKOUT_HIGH_SPAN)
        if (close * BREAKOUT_MARGIN_DEN > high * BREAKOUT_MARGIN_NUM
                and ret_short >= 0.014
                and ret_mid >= 0.008
                and ret_long > -0.005
                and eff_mid >= 0.25
                and close > tracker.slow_average()):
            return True
        return False

    # --------------------------------------------------------------
    # Per-candle decision
    # --------------------------------------------------------------

    def decide(self, asset, t, open_px, close_px):
        # Candles for one asset arrive in close order. A repeated or
        # out-of-order line carries no new candle; answering hold
        # keeps the trackers and the ledger mirror untouched.
        last_t = self.last_t[asset]
        if last_t is not None and t <= last_t:
            return {"action": "hold"}
        self.last_t[asset] = t
        if self.first_t is None:
            self.first_t = t
        step = (t - self.first_t) // STEP_MS
        if step < 0:
            return {"action": "hold"}
        if step > self.current_step:
            self._drop_lapsed_orders(step)
            self.current_step = step

        self._settle_fills(asset, step, open_px, close_px)
        tracker = self.trackers[asset]
        tracker.add_candle(close_px)
        position = self.positions[asset]

        if self.awaiting_reset[asset] and tracker.spread < REARM_SPREAD_CEIL:
            self.reset_seen[asset] = True

        made_new_high = False
        if position.qty > 0:
            if position.peak_price is not None and close_px > position.peak_price:
                made_new_high = True
            if position.peak_price is None or close_px > position.peak_price:
                position.peak_price = close_px
            if close_px * PROGRESS_DEN >= position.first_fill_price * PROGRESS_NUM:
                position.made_progress = True

        if step > LAST_FILLABLE_STEP:
            return {"action": "hold"}

        holdings = self.total_holdings()

        if position.qty > 0:
            return self._decide_held(asset, step, close_px, holdings, made_new_high)
        return self._decide_flat(asset, step, holdings)

    def _decide_held(self, asset, step, close_px, holdings, made_new_high):
        tracker = self.trackers[asset]
        position = self.positions[asset]

        vol = tracker.vol if tracker.vol is not None else 0.0
        if position.is_fallback:
            trail = FALLBACK_TRAIL
        else:
            trail = min(TRAIL_MAX, max(TRAIL_MIN, TRAIL_VOL_MULT * vol))
        candles_held = tracker.count - position.fill_candle_count
        if (tracker.spread < EXIT_SPREAD_FLOOR
                or close_px < position.peak_price * (1.0 - trail)
                or close_px * HARD_STOP_DEN <= position.first_fill_price * HARD_STOP_NUM
                or (candles_held >= TIME_STOP_CANDLES and not position.made_progress)):
            return self._place_sell(asset, 100, step, holdings, close_px)

        if (not position.banked_first
                and close_px * BANK_ONE_GAIN_DEN >= position.first_fill_price * BANK_ONE_GAIN_NUM):
            answer = self._place_sell(asset, BANK_ONE_PCT, step, holdings, close_px)
            if answer["action"] == "sell":
                position.banked_first = True
                position.trimmed = True
            return answer
        if (position.banked_first and not position.banked_second
                and close_px * BANK_TWO_GAIN_DEN >= position.first_fill_price * BANK_TWO_GAIN_NUM):
            answer = self._place_sell(asset, BANK_TWO_PCT, step, holdings, close_px)
            if answer["action"] == "sell":
                position.banked_second = True
                position.trimmed = True
            return answer

        if step < ENTRY_STOP_STEP and not position.trimmed:
            if position.is_fallback:
                if self._entry_signal(asset):
                    return self._fixed_buy(asset, ADD_PCT, step, holdings,
                                           "topup", tracker.spread)
            elif (position.adds_done < MAX_ADDS
                    and step - position.last_add_step >= ADD_GAP_STEPS
                    and made_new_high
                    and position.entry_spread is not None
                    and tracker.spread >= position.entry_spread + ADD_SPREAD_GAIN):
                answer = self._fixed_buy(asset, ADD_PCT, step, holdings,
                                         "add", position.entry_spread)
                if answer["action"] == "buy":
                    position.adds_done += 1
                    position.last_add_step = step
                return answer
        return {"action": "hold"}

    def _decide_flat(self, asset, step, holdings):
        tracker = self.trackers[asset]
        rearmed = (not self.awaiting_reset[asset]
                   or (self.reset_seen[asset]
                       and tracker.count >= self.cooldown_until[asset]))

        if step < ENTRY_STOP_STEP and rearmed and self._entry_signal(asset):
            rank, _ = self._strength_rank(asset)
            share = RANK_SHARES[rank]
            vol = tracker.vol
            if vol is None or vol <= 0:
                vol_adj = VOL_ADJ_MAX
            else:
                vol_adj = min(VOL_ADJ_MAX, max(VOL_ADJ_MIN, VOL_REFERENCE / vol))
            boost = SPREAD_BOOST_PER_POINT * max(0.0, tracker.spread - TREND_SPREAD_BAR)
            pct = int(share * vol_adj + boost)
            pct = min(pct,
                      int(TOTAL_EXPOSURE_CAP - self.exposure_percent(holdings)),
                      int(ASSET_EXPOSURE_CAP - self.asset_percent(asset, holdings)),
                      100)
            pct = self._shrink_buy(pct, step, holdings)
            if pct >= 20:
                return self._place_buy(asset, pct, step, holdings,
                                       "entry", tracker.spread)
            return {"action": "hold"}

        if (self.filled_trades == 0
                and FALLBACK_FIRST_STEP <= step <= LAST_FILLABLE_STEP
                and not any(o["side"] == "buy" for o in self.pending)):
            strongest = None
            strongest_spread = None
            for other in ASSETS:
                spread = self.trackers[other].spread
                if spread is None:
                    continue
                if strongest_spread is None or spread > strongest_spread:
                    strongest_spread = spread
                    strongest = other
            if strongest == asset:
                return self._fixed_buy(asset, FALLBACK_PCT, step, holdings,
                                       "fallback", tracker.spread)
        return {"action": "hold"}


def _parse_price(raw):
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    if isinstance(raw, str):
        text = raw.strip()
        if text.isdigit():
            value = int(text)
            return value if value > 0 else None
    return None


def _parse_candle(line):
    try:
        obj = json.loads(line)
    except (ValueError, TypeError):
        return None
    if not isinstance(obj, dict):
        return None
    asset = obj.get("asset")
    if asset not in ASSETS:
        return None
    t = obj.get("t")
    if isinstance(t, bool) or not isinstance(t, int):
        return None
    open_px = _parse_price(obj.get("open"))
    close_px = _parse_price(obj.get("close"))
    if open_px is None or close_px is None:
        return None
    return asset, t, open_px, close_px


def main():
    bot = TrendBot()
    out = sys.stdout
    for line in sys.stdin:
        answer = {"action": "hold"}
        parsed = _parse_candle(line)
        if parsed is not None:
            try:
                answer = bot.decide(*parsed)
            except Exception:
                answer = {"action": "hold"}
        out.write(json.dumps(answer, separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
