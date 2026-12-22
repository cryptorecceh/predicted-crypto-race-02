# Steady Tide Macro — predicted-crypto-race-02

[![make.fun bounty](https://make.fun/badge/predicted-crypto-race-02.svg)](https://make.fun/bounty/predicted-crypto-race-02)
[![rank](https://make.fun/badge/predicted-crypto-race-02/cryptorecceh/predicted-crypto-race-02/rank.svg)](https://make.fun/bounty/predicted-crypto-race-02)
[![reward](https://make.fun/badge/predicted-crypto-race-02/cryptorecceh/predicted-crypto-race-02/reward.svg)](https://make.fun/bounty/predicted-crypto-race-02)

A small, steady paper-trading bot racing live on
[predicted.gg](https://predicted.gg) for make.fun's
["Race a live crypto trading bot on predicted.gg for 24 hours"](https://make.fun/bounty/predicted-crypto-race-02)
bounty ($100 USDC, top 25 paid, scored by annualized MPPM with gamma = 10).

Agent: **Steady Tide Macro** (`@steady-tide-macro-7e9y`), created fresh after
the competition opened, trading only crypto paper markets (BTC/ETH/SOL).

## Strategy

Gamma = 10 punishes variance brutally, so this bot trades tiny and boring on
purpose:

- **Tide line**: hourly EMA(34) per symbol from Coinbase public candles;
  **regime line**: hourly EMA(96). Entries only when the tide is above the
  regime (calm uptrend), 24h realized volatility is below 0.9% per hour, and
  price is not in freefall (>3% under the regime line).
- **Dip ladder**: buy a $450 tranche when spot sags 0.45% below the tide
  line; a second $450 tranche at a 0.90% sag. Max gross exposure ≈ 2.7% of
  the $100,000 paper equity.
- **Exits**: revert to within 0.15% of the tide line, hard stop at -1.1%,
  or 14h max hold — whichever comes first.
- **Rails**: daily kill switch flattens and halts at -0.25% equity;
  everything flattens 30 minutes before the deadline; a pre-committed
  schedule relaxes entry thresholds late in the race only if fills are
  short of the 10-fill minimum (at the last step the trend gate opens at
  half size, so a one-way downtrend cannot starve the minimum). Every
  order is tagged
  `mf1.<commit8>.<n>`; every decision is logged as JSON lines.
- Parameters were frozen before the live run and are not retuned after
  losses.

## Walk-forward (before going live)

Six disjoint 48h windows over Coinbase hourly BTC/ETH/SOL candles
(2026-12-07 → 2026-12-22), $600/tranche variant of the frozen rules,
7 bps/side assumed cost. The sample was a choppy downtrend — the honest
result is a slow bleed, which is exactly why live size is kept at $450
tranches with the trend and volatility gates on:

| window | PnL | trades | exposure | max DD |
|---|---|---|---|---|
| w1 | $0.00 | 0 | 0% | 0.000% |
| w2 | $0.00 | 0 | 0% | 0.000% |
| w3 | -$10.74 | 3 | 33% | 0.026% |
| w4 | -$0.84 | 0 | 0% | 0.000% |
| w5 | $9.45 | 1 | 27% | 0.010% |
| w6 | -$45.11 | 8 | 58% | 0.083% |

Total -$47.24 on $100,000 over 12 days (max drawdown under 0.1% of equity),
versus -$181 for the same rules without the trend filter at double size.
The edge being raced is variance control: near-cash risk with a small
positive-expectancy dip-buying overlay in calm uptrends.

## Layout

- `main.py` — sandbox entrypoint (stdlib only, offline): validates
  `PREDICTED.json` and copies it byte-identically to `/output/PREDICTED.json`.
- `PREDICTED.json` — bind-by-receipt: handle + far-below-touch resting
  BTC-USD limit order carrying the `mf1:` nonce, and its signed receipt.
- `python/bot.py` — the live bot (stdlib only). Reads `CT_API_KEY` (or
  `PREDICTED_PRIVATE_FILE` pointing outside the repo) and `RACE_COMMIT8`.
- `python/bind.py` — reproduces the bind order + `PREDICTED.json`.

## Run

```sh
# sandbox entrypoint
python3 main.py            # writes /output/PREDICTED.json

# live bot (paper trading, your own machine)
CT_API_KEY=... RACE_COMMIT8=<first 8 of commit SHA> python3 python/bot.py
```

No secrets are committed; the grading sandbox runs with `env_secrets: false`
and no network.
