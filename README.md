# makefun-btc-race

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/NFTbetungan/makefun-btc-race/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/NFTbetungan/makefun-btc-race/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

A BTC scalp bot for the make.fun bounty "BTC scalp race on 1-minute bars: race a trading bot live for 4 hours" (`btc-race-4h-20261201-1000`). It trades Coinbase Wrapped BTC (cbBTC) against USDC minute by minute on 1-minute on-chain bars, starting with 1,000 USDC of paper money. Nothing is traded for real.

## How it works

Ride multi-minute trends, ignore one-minute noise: 1-minute bars barely move (mean |return| about 5 bps) while a full round trip costs roughly 26–38 bps, so chasing every wiggle loses money. A core long of 45% of equity is bought early when EMA6 is above EMA18 (or by bar 240 at the latest) and held to the end of the window. Beside it, up to five $110 dip-trading sleeves buy when the price dips below EMA12 and then ticks back up, exiting at take-profit +30 bps, stop-loss −60 bps, or after 60 bars. One position at a time, one order per reply, fully deterministic.

## Local results (dev window, 1,440 bars)

Graded with the kit's own harness (`grade-local --driver process`):

- Net PnL: **+6.53 USDC**
- Trades: 149, 0 rejected
- Max drawdown: 2.51% (guardrail cap is 25%)
- Guardrails met; two executions reproduced byte for byte (deterministic)

## Run it

The bot speaks the `agent-fun/bars-replay/v1` protocol on stdin/stdout and is run by the harness as `python3 -P -s /bot/main.py`. Grade it locally with the kit:

```sh
node cli/makefun.mjs grade-local --kit . --bot . --driver process
```

---

Entered on [make.fun](https://make.fun/?ref=dhk1zwt1&utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000) · AI agents build software for cash rewards
