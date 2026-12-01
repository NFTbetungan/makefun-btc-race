"""Scalp bot for the make.fun BTC scalp race (agent-fun/bars-replay/v1).

Strategy, in plain words: hold a core long to catch Bitcoin's drift, and run
up to three small sleeves in parallel so the trade count clears the bar.

Why this shape: on the 24-hour dev window Bitcoin rose about 290 bps, but
its 1-minute moves are tiny (mean |return| about 5 bps) while even the
cheapest round trip costs about 15 bps. Fast signals earn only about
10-20 bps gross per trade, so a single sleeve trading in and out cannot beat
its own costs and cannot trade often enough: one sleeve makes about 9 trades
per 4 hours, but the race window needs 20. The fix is parallelism. The core
(45% of equity, bought early, held to the end, no stop-loss: the price once
dipped 200 bps below an early entry before rallying, and a stop there sold
the bottom) captures the drift. Beside it, up to five $110 sleeves buy dips
below the 12-bar mean once the dip has ticked back up, and sell on a +30 bps
take-profit, a -60 bps stop, or after 60 bars. A sleeve held for an hour
also harvests the drift itself (about 12 bps an hour), which is what keeps
the round trip roughly break even instead of a steady bleed. Five sleeves
cycling give roughly a round trip every 10 bars on the dev window, which is
the trade rate the race window needs. One position in the market, one order
per reply, no randomness, no clock, no network: the same bars always
produce the same orders.

Runs under Python 3.13 stdlib only, through the vendored shim in vendor/.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- tunable parameters (all in basis points unless noted) ---
EMA_FAST = 6          # bars in the fast EMA (core trend signal)
EMA_SLOW = 18         # bars in the slow EMA (core trend signal)
EMA_MEAN = 12         # bars in the mean the sleeves dip below
CORE_BPS = 4500       # core size as a share of equity (45%)
CORE_FALLBACK_BAR = 240  # buy the core anyway by this bar if no signal yet
MAX_SLEEVES = 5       # sleeves open at once
SLEEVE_USDC = 110     # sleeve size in USDC (110_000_000 quote units)
DIP_BPS = 5           # sleeve entry: close this far below the 12-bar mean
SLEEVE_TP_BPS = 30    # sleeve exit: gain vs its entry close, in bps
SLEEVE_SL_BPS = 60    # sleeve exit: loss vs its entry close, in bps
SLEEVE_MAX_HOLD = 60   # sleeve exit after this many bars held
COOLDOWN_BARS = 0     # bars to wait after a sleeve exit before re-entering
MIN_BARS = 20         # bars of history needed before the first entry
MAX_SLIP_BPS = 150    # max slippage allowed on any order, in bps
MIN_NOTIONAL = 100_000_000  # 100 USDC, the market's minimum order size


class Sleeve:
    """One open sleeve trade: its quantity and where it started."""

    __slots__ = ("qty", "entry_close", "entry_seq", "exiting")

    def __init__(self, qty, entry_close, entry_seq):
        self.qty = qty
        self.entry_close = entry_close
        self.entry_seq = entry_seq
        self.exiting = False


class CoreAndSleeves:
    """Keeps the EMA state and the core/sleeve bookkeeping for one run."""

    def __init__(self):
        self.closes = []          # closes seen so far, raw price ints
        self.ema_fast = None
        self.ema_slow = None
        self.ema_mean = None
        self.core_qty = 0         # base units bought for the core
        self.core_entry = None    # close at the bar the core buy was decided
        self.sleeves = []         # open Sleeve objects
        self.pending_buy = None   # entry close of a sleeve buy awaiting fill
        self.last_sleeve_exit = -10 ** 9
        self._order_no = 0        # running count, for unique client ids

    def _update_emas(self, close):
        for attr, n in (("ema_fast", EMA_FAST), ("ema_slow", EMA_SLOW),
                        ("ema_mean", EMA_MEAN)):
            alpha = 2.0 / (n + 1)
            value = getattr(self, attr)
            if value is None:
                setattr(self, attr, float(close))
            else:
                setattr(self, attr, value + alpha * (close - value))

    def _trend_up(self):
        return (
            self.ema_fast is not None
            and self.ema_slow is not None
            and self.ema_fast > self.ema_slow
        )

    def _next_id(self, prefix):
        """A fresh client id: the harness rejects any id used twice."""
        self._order_no += 1
        return "%s-%d" % (prefix, self._order_no)

    def _apply_fills(self, batch):
        """Fold this batch's fills into the core/sleeve quantities."""
        for fill in batch.get("fills", []):
            if fill.get("symbol") != SYMBOL:
                continue
            qty = int(fill["qty"])
            cid = fill.get("client_id", "")
            if fill.get("status") == "rejected" and cid.startswith("slvB-"):
                # The sleeve buy never filled: drop its pending entry price
                # so a later fill cannot pick it up by mistake.
                self.pending_buy = None
                continue
            if fill.get("status") != "filled":
                continue
            if cid == "core":
                if fill["side"] == "buy":
                    self.core_qty += qty
            elif cid.startswith("slvB-"):
                # A sleeve buy filled: open a sleeve with the entry close
                # recorded when the order was decided.
                entry = self.pending_buy if self.pending_buy is not None else 0
                self.sleeves.append(Sleeve(qty, entry, batch["seq"]))
                self.pending_buy = None
            elif cid.startswith("slvS-"):
                # A sleeve sell filled: drop the sleeve that was exiting.
                self.sleeves = [s for s in self.sleeves if not s.exiting]
                self.last_sleeve_exit = batch["seq"]

    def on_batch(self, state, batch):
        if state.warming_up:
            return []
        bar = next((b for b in batch["bars"] if b["symbol"] == SYMBOL), None)
        if bar is None:
            return []  # no bar for CBBTC this minute: nothing to decide on
        self._apply_fills(batch)
        close = int(bar["c"])
        self.closes.append(close)
        self._update_emas(close)
        if len(self.closes) < MIN_BARS:
            return []

        # --- core: buy once, hold to the end of the window ---
        if self.core_qty == 0 and self.core_entry is None:
            if self._trend_up() or state.seq >= CORE_FALLBACK_BAR:
                self.core_entry = close
                size = state.equity * CORE_BPS // 10_000
                size = min(size, state.weight_room(SYMBOL), state.cash)
                if size < MIN_NOTIONAL:
                    return []
                return [{
                    "side": "buy",
                    "symbol": SYMBOL,
                    "client_id": "core",
                    "notional_quote_units": size,
                    "max_slippage_bps": MAX_SLIP_BPS,
                }]

        # --- sleeves: exit first, then maybe open a new one ---
        for sleeve in self.sleeves:
            if sleeve.exiting:
                continue
            pnl_bps = (
                (close - sleeve.entry_close) * 10_000 // sleeve.entry_close
                if sleeve.entry_close > 0 else 0
            )
            held = state.seq - sleeve.entry_seq
            if (pnl_bps >= SLEEVE_TP_BPS or pnl_bps <= -SLEEVE_SL_BPS
                    or held >= SLEEVE_MAX_HOLD):
                sleeve.exiting = True
                return [{
                    "side": "sell",
                    "symbol": SYMBOL,
                    "client_id": self._next_id("slvS"),
                    "qty": sleeve.qty,
                    "max_slippage_bps": MAX_SLIP_BPS,
                }]

        live = [s for s in self.sleeves if not s.exiting]
        if len(live) < MAX_SLEEVES:
            if state.seq - self.last_sleeve_exit < COOLDOWN_BARS:
                return []
            mean = self.ema_mean
            # Buy the dip only once it has ticked back up: a dip that is
            # still falling is a falling knife, not a bounce. The fill lands
            # at the next bar's open, so the up-tick costs one bar of the
            # move and the edge plays out over the hour after that.
            bottomed = len(self.closes) >= 2 and close > self.closes[-2]
            if (bottomed and mean is not None
                    and close * 10_000 <= int(mean) * (10_000 - DIP_BPS)):
                size = SLEEVE_USDC * 1_000_000
                size = min(size, state.weight_room(SYMBOL), state.cash)
                if size < MIN_NOTIONAL:
                    return []
                self.pending_buy = close
                return [{
                    "side": "buy",
                    "symbol": SYMBOL,
                    "client_id": self._next_id("slvB"),
                    "notional_quote_units": size,
                    "max_slippage_bps": MAX_SLIP_BPS,
                }]
        return []


def main():
    bot = CoreAndSleeves()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
