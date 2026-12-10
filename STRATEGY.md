# STRATEGY.md — BTC Ledger bot

## The game

You start with 1 BTC of paper money and trade ETH, SOL and RAY, each quoted
in BTC, on 15-minute candles — 288 steps over 72 hours. Every trade costs
0.3% and must be 20–100% of your total holdings; an order fills at the next
candle's open. The score is final BTC × (1 − worst drawdown). Holding
forever keeps exactly 1.000000 BTC, but an entry with no filled trade ranks
below every entry that traded and wins nothing. So the bot has to trade —
while treating every point of drawdown as costing exactly as much as a point
of final BTC. Protecting the downside is half the game, not an afterthought.

## The idea

Alt/BTC ratios on 15-minute candles are mostly noise that snaps back, with
occasional trends that last a few hours. If you chase every candle, fees and
whipsaw eat you alive: the house momentum baseline makes 440 trades on the
practice window, suffers a 21% drawdown and scores 0.621. This bot does the
opposite — it trades rarely, and only when the strength is confirmed:

1. **Trend filter (EMA 8 vs EMA 32).** A buy needs the fast EMA (2 hours)
   above the slow EMA (8 hours) and the close above the slow EMA. No
   uptrend, no entry.
2. **Momentum gate (1% over 2 hours).** A buy also needs the close at
   least 1% above the close 8 candles ago. A 1% move clears the 0.6%
   round-trip fee and filters out sideways chop. This single filter does
   the most work: on its own it cuts practice trades from 37 to 19 and
   drawdown from 4.1% to 1.8%.
3. **Small size (25% of holdings per asset).** At most one position per
   asset, so at most 75% is ever invested. One bad position can only cost
   about 25% × its own drop of total equity — drawdown is bounded by
   construction, not by hope.
4. **Three exits, whichever fires first.** Sell the whole position when
   (a) the fast EMA falls back below the slow EMA, (b) the close drops 3%
   below the highest close since entry (a trailing stop that lets winners
   run and cuts losers), or (c) the close drops 4% below the entry close
   (a hard stop).
5. **Cooldown.** After a sell, the same asset cannot be bought again for
   8 candles, so a choppy top cannot suck the bot straight back in.
6. **Warm-up.** No trades in the first 32 candles, until the slow EMA is
   built on real data.

## Position tracking

The bot mirrors the replay's fill rule: an order decided on one line fills
at the next candle's open only if the next line for that asset closes
exactly 15 minutes later. If the next line never comes (or comes late),
the order was rejected and nothing changed. Entry close and peak close are
taken from the decision candle, so the stops are computed on prices the bot
actually saw.

## Determinism

No randomness, no clock, no network, no file access. Each decision is a
pure function of the candles seen so far, so the two grading runs agree
line for line.

## Practice-window result (kit dataset, 2026-12-01 → 2026-12-04)

| bot | score (BTC) | final (BTC) | worst drawdown | trades |
| --- | --- | --- | --- | --- |
| this bot | **1.024189** | 1.039726 | 1.49% | 13 |
| house momentum baseline | 0.620892 | 0.787967 | 21.20% | 440 |
| house hold baseline | 1.000000 | 1.000000 | 0.00% | 0 (prize-ineligible) |

The parameters sit on a plateau, not a knife edge: momentum gates from
0.7% to 2% combined with trailing stops of 3–4% all score 1.01–1.03 with
drawdown around 1.5% on the practice window. The chosen values (1% gate,
3% trail) sit in the middle of that plateau, which is the point — they
were not tuned to a single lucky peak.

## Risks

- The final window (2026-12-11 → 2026-12-14) is unseen. A three-day
  practice fit can overfit; the plateau choice is the mitigation, not a
  guarantee.
- If alts trend down against BTC in the final window, the bot mostly sits
  in BTC and scores near 1.0 with few trades. Safe, but it cannot beat an
  entry that profits from the decline — and this protocol has no way to
  short; sells only close long positions.
- A sharp gap down between candles can jump straight through the 3%
  trailing stop before the bot can exit. The 25% position cap bounds the
  damage when that happens.
