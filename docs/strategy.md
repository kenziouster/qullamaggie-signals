# Qullamaggie Trading System: rules as coded

Source: "Qullamaggie 交易系统解析" (uploaded doc, from the Speculation Lab video of 2026-10-17). Where the document
leaves a number open, the engine's choice is marked **[engine]**.

## 1. Market filter (doc §7)
Nasdaq Composite (`^IXIC`) 10-day vs 20-day SMA ("rising" = higher than 2 bars ago).
| Light | Condition | Engine action |
|---|---|---|
| GREEN | 10 > 20, both rising | All setups, full risk |
| YELLOW | One line flat / turning | Half risk **[engine]** (doc: "be careful") |
| RED | 10 < 20, or both falling | No breakout buys. EP at half risk |

## 2. Paper-book sizing (doc §3; not shown in alerts)
- Risk per trade `RISK_PCT` × `PAPER_EQUITY` ($100k virtual), default 0.5% (doc: 0.25–1%).
- Shares = risk ÷ (entry − SL). If that is more than 25% of the account (<$100k) or 20% (≥$100k), buy the cap.
- At most 4 positions, no leverage.

## 3. Breakout (doc §4)
**Screen (after every close; the doc says weekly):**
- Top 2% of the market on 1-, 3- or 6-month return (any of the three).
- ADR(20) ≥ 5% (ADR = average of high/low − 1).
- 20-day average dollar volume ≥ $5M **[engine]** (doc: 50–100 × account, never under a few million).
- More than 50 names → tighten: top % down to 1%, then ADR and dollar volume up.

**Pattern [engine thresholds]:**
- Leg 1: a move of ≥30% within ~3 months into the base high.
- Leg 2: base of 10–40 trading days (2 weeks to 2 months), at most 35% deep, lows not still falling, last 5 days'
  range ≤ 85% of the early base's range (tightening), price holding a rising 10, 20 or 50-day SMA.
- Pivot = highest high of the base. Close must be below the pivot and within 1.5 ADR (max 10%) of it.
- Earnings within 3 days → blocked.

**Entry (live):** price trades above **max(5-min opening-range high, pivot)**. The doc's rule that a cross of the
OR high inside the base does not count is why the pivot is part of the level. OR length: `OR_MINUTES` (5 default;
the doc allows 1/5/60 minutes; data is 5-minute bars, so 5 or 60).
**SL:** low of the day at the trigger. Skipped if wider than 1 × ADR.
**Late flag:** if price is already more than 0.5 ADR above the entry when the engine sees it.

## 4. Episodic Pivot (doc §5)
- Gap ≥ 10% (pre-market price or open vs the prior close).
- Volume: at least 0.3 × average daily volume by the trigger **[engine]**; "STRONG" if the first 20 minutes
  traded ≥ 1 × ADV (doc: the best ones trade a full day's volume in 15–20 minutes).
- Earnings: revenue YoY and EPS YoY ≥ 30% **[engine]** (doc: triple digits best, mid/high double digits OK),
  last surprise ≥ +10% **[engine]**. Weak numbers → rejected. Missing data or a non-earnings catalyst →
  "UNVERIFIED": sent at half size with a warning to check the news.
- Bonus noted when the stock was flat over the 6 months before (≤ +30%).
- Entry above the opening-range high, SL = low of the day, at most 1.5 × ADR.
- Trail SMA: 10 if the gap was ≥ 20%, else 20 **[engine]**.

## 5. Exits for longs (doc §4.5)
- **TP1:** from day 3 to day 5 after entry, on the first close above entry: sell 1/2 (doc: 1/3–1/2) and move the
  stop to entry. Each BUY also shows entry + 2R as a reference price **[engine]**; the rule is time-based.
- **TP2:** the rest is sold on the first **close** below the 10-day SMA (fast movers: rode the 10 SMA or +25% in
  20 days) or the 20-day SMA (slower ones). Warning at 15:45 New York, confirmed after the close.
- **Market turns RED** **[engine]**: positions in profit that have not reached TP1 sell 1/2 and move the stop to
  entry (after the doc's Tesla 2020 example, where he cut early as the market weakened). Every light change is alerted.
- If day 5 passes without strength, the original stop stays and the trail SMA rule applies from then on.

## 6. Parabolic short (doc §6), OFF by default
Turn on with `PARABOLIC_SHORT=on` only if the user insists; the doc quotes Qullamaggie advising against shorting
until you have made millions. Candidate: +50% in ≤20 days (cap ≥ $2B) or +200% (smaller), ≥3 up closes in a row.
Entry below the opening-range low, SL = high of the day, TP1 = 10 SMA (cover 1/2, stop to entry), TP2 = 20 SMA.
The first-red-5-min-candle and VWAP-fail entries from the doc are not coded.

## 7. What is not tested
- No historical backtest yet: Yahoo intraday history only covers ~60 days, so the opening-range entry cannot be
  replayed over years. The logic was tested end to end on synthetic data (breakout, EP, TP1, trail exit, stops).
- Doc expectations: win rate 25–35%, profits from a few large winners. Expect many small losses in a row.
