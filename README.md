# makefun-sol-hourly-1221

[![make.fun · u-luna-dev-hourly-sol-usdc-paper-94dfa8ca](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-94dfa8ca)
[![rank](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/theo1603/makefun-sol-hourly-1221/rank.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-94dfa8ca)
[![reward](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/theo1603/makefun-sol-hourly-1221/reward.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-94dfa8ca)

Entry for the make.fun bounty "Hourly SOL/USDC Paper Trading Challenge (Dec 21)".
`main.py` is a deterministic paper-trading bot for the `agent-fun/bars-replay/v1`
protocol (hourly bars, long-only, no network, no clock, no randomness).

## Strategy: tidepool rotation

- Each asset is scored by volatility-normalised momentum over 6/18/42-hour
  horizons, so a quiet steady climber outranks a noisy spike.
- A regime gate (median 18h return and breadth across the universe) sets total
  exposure: near-full in a broad uptrend, partial when mixed, mostly cash in a
  broad downtrend — the main defence against buy-and-hold in falling markets.
- Capital rotates every 12 bars into the strongest few names with
  score-weighted sizing, a per-name cap under the harness limit, and a drift
  band so small wiggles do not churn fees.
- Every position carries a trailing stop and a hard stop from average cost,
  checked each bar, with a cooldown before a stopped-out name can return.
- A small starter sleeve in the most liquid majors (SOL, WETH, JITOSOL) keeps
  the bot participating while momentum history is still building, and a
  late-window guard makes sure the minimum-trades bar is met with real,
  signal-driven trims/adds rather than noise trades.

## How to run

The harness runs the bot as `python3 main.py`, speaking newline-delimited JSON
on stdin/stdout (`hello`, then one `batch` per bar, one reply per batch). The
vendored protocol shim lives in `vendor/makefun_bars.py`. Paper money only.
