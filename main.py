# BTC Ledger bot — trend + trailing-stop trader (Python 3.13, standard library only).
#
# Protocol (agent-fun/btc-ledger/v1): one JSON candle line on stdin per asset per
# 15-minute step, in the order ETH, SOL, RAY; exactly one decision line on stdout
# before the next line is sent:
#   {"action":"hold"} | {"action":"buy","pct":N} | {"action":"sell","pct":N}
# N is a whole percent of total holdings, 20..100. Anything else counts as a hold.
# Prices are decimal integer strings in pBTC (10^-12 BTC) per whole unit.
# Orders fill at the open of the asset's NEXT candle, with a 0.3% fee.
# The run is scored on final BTC x (1 - worst drawdown), so drawdown control is
# as important as gains. The bot is fully deterministic: no randomness, no clock,
# no network, no file access; every decision is a pure function of the candles.
#
# Strategy (see STRATEGY.md for the full write-up):
#   * Per asset, exponential moving averages of the close: fast (8 candles = 2h)
#     and slow (32 candles = 8h), plus 8-candle momentum.
#   * BUY 25% of total holdings when the fast EMA is above the slow EMA, the
#     close is above the slow EMA, 8-candle momentum is at least +1%, and the
#     asset is not already held (at most one 25% position per asset, 75% max
#     invested).
#   * SELL 100% of the position when the fast EMA crosses back below the slow
#     EMA, or the close falls 3% below the highest close since entry (trailing
#     stop), or 4% below the entry close (hard stop).
#   * After a sell, wait 8 candles before buying the same asset again (whipsaw
#     cooldown). Nothing is bought during the 32-candle warm-up.
#   * Position state mirrors the replay: an order decided on a line fills at the
#     next candle's open only when the next line for that asset closes exactly
#     one step (15 min) later; otherwise it was rejected and nothing changed.
#
# The grader runs `python3 -P -s /bot/main.py` with this directory mounted at /bot.

import json
import sys

STEP_MS = 15 * 60_000

FAST_SPAN = 8        # fast EMA span, in candles (2 hours)
SLOW_SPAN = 32       # slow EMA span, in candles (8 hours)
MOMENTUM_LOOKBACK = 8   # candles (2 hours) for the entry momentum filter
MOMENTUM_MIN = 0.01     # entry needs close at least 1% above the close 8 ago
BUY_PCT = 25            # percent of total holdings per buy (min allowed is 20)
SELL_PCT = 100          # always exit the whole position
TRAIL_PCT = 0.03        # trailing stop: sell if close falls 3% below peak since entry
HARD_STOP_PCT = 0.04    # hard stop: sell if close falls 4% below the entry close
COOLDOWN = 8            # candles to wait after a sell before re-buying the asset

HOLD = {"action": "hold"}


class AssetState:
    """Per-asset view: close history, EMA state, position state."""

    def __init__(self):
        self.closes = []          # float closes (log scale not needed; ratios only)
        self.ema_fast = None      # float EMA of close, span FAST_SPAN
        self.ema_slow = None      # float EMA of close, span SLOW_SPAN
        self.held = False         # a filled buy is open (per the fill mirror below)
        self.pending = None       # (side, t) of the order decided on the last line
        self.entry_close = None   # close at the candle the buy was decided on
        self.peak_close = None    # highest close seen while holding
        self.cooldown_until = -1  # step index; buys blocked while step < this
        self.step = -1            # candles seen for this asset
        self.last_t = None        # close time (ms) of the last accepted candle


def _ema_update(prev, price, span):
    alpha = 2.0 / (span + 1.0)
    if prev is None:
        return price
    return alpha * price + (1.0 - alpha) * prev


def decide(line, states):
    """One decision for one candle line. Never raises: any unreadable line is a hold."""
    try:
        c = json.loads(line)
    except (ValueError, RecursionError):
        return HOLD
    if not isinstance(c, dict):
        return HOLD
    asset = c.get("asset")
    t = c.get("t")
    open_s = c.get("open")
    close_s = c.get("close")
    if not isinstance(asset, str) or type(t) is not int:
        return HOLD
    if not (isinstance(open_s, str) and open_s.isascii() and open_s.isdigit()
            and isinstance(close_s, str) and close_s.isascii() and close_s.isdigit()):
        return HOLD
    if len(open_s) > 20 or len(close_s) > 20:
        return HOLD

    st = states.get(asset)
    if st is None:
        st = states[asset] = AssetState()
    st.step += 1

    # Ignore a repeated or out-of-order candle for this asset instead of
    # feeding it to the indicators: a duplicated line must not corrupt the
    # EMAs. (No effect on a clean feed, which has strictly increasing t.)
    if st.last_t is not None and t <= st.last_t:
        return HOLD
    st.last_t = t

    # The order decided on this asset's previous line filled at this candle's
    # open only when this is the very next step; otherwise it was rejected.
    if st.pending is not None and t == st.pending[1] + STEP_MS:
        if st.pending[0] == "buy":
            st.held = True
            st.entry_close = st.pending[2]
            st.peak_close = st.pending[2]
        else:
            st.held = False
            st.entry_close = None
            st.peak_close = None
            st.cooldown_until = st.step + COOLDOWN
    st.pending = None

    close = float(int(close_s))

    # Update indicators on the close. EMAs seed on the first close.
    st.ema_fast = _ema_update(st.ema_fast, close, FAST_SPAN)
    st.ema_slow = _ema_update(st.ema_slow, close, SLOW_SPAN)
    st.closes.append(close)

    # Warm-up: no signal until the slow EMA has seen a full span of candles.
    if st.step < SLOW_SPAN:
        return HOLD

    if st.held:
        # Track the peak close since entry for the trailing stop.
        if close > st.peak_close:
            st.peak_close = close
        # Exit: trend turned down, trailing stop hit, or hard stop hit.
        trend_down = st.ema_fast < st.ema_slow
        trail_hit = close <= st.peak_close * (1.0 - TRAIL_PCT)
        hard_hit = st.entry_close is not None and close <= st.entry_close * (1.0 - HARD_STOP_PCT)
        if trend_down or trail_hit or hard_hit:
            st.pending = ("sell", t, close)
            return {"action": "sell", "pct": SELL_PCT}
        return HOLD

    # Not holding: enter only on an uptrend with positive momentum, after cooldown.
    if st.step < st.cooldown_until:
        return HOLD
    if len(st.closes) <= MOMENTUM_LOOKBACK:
        return HOLD
    momentum = close / st.closes[-1 - MOMENTUM_LOOKBACK] - 1.0
    uptrend = st.ema_fast > st.ema_slow and close > st.ema_slow
    if uptrend and momentum > MOMENTUM_MIN:
        st.pending = ("buy", t, close)
        return {"action": "buy", "pct": BUY_PCT}
    return HOLD


def main():
    """Answer every line on stdin with one decision line on stdout, flushed at
    once, until end of input. Lines are split on '\\n' alone; an empty line is
    answered with a hold, like every line."""
    states = {}
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(decide(line, states), separators=(",", ":")) + "\n")
        out.flush()


main()
