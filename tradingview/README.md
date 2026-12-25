# Qullamaggie Signals on TradingView (US, SG, HK)

`Qullamaggie_Signals.pine` is the same daily rule set as the Telegram engine (after-close mode), as a TradingView
indicator. It marks next-session BUY STOP plans with Entry, Stop loss, TP1 and the TP2 trailing rule.

## 1. Add it to a chart
1. TradingView > Pine Editor (bottom panel) > New > Indicator. Delete the template, paste the whole file, **Save**,
   then **Add to chart**.
2. Use a **daily** chart. Works on US tickers (NASDAQ/NYSE/AMEX), Singapore (`SGX:`) and Hong Kong (`HKEX:`).
3. On the last bar you'll see green (entry), red (SL) and blue (TP1) lines with a label when there is a plan.
   Past setups are marked with small triangles/diamonds, and "BUY" where a buy stop would have filled.

## 2. Scan a whole market (Pine Screener, paid plan)
The Pine Screener runs one indicator over one watchlist or index at a time (daily timeframe, last 500 bars).
1. **Build a candidate list per market** with the normal Stock Screener: Market = USA, Singapore or Hong Kong;
   filters such as Price × Volume (turnover) above your minimum, Performance 3M > +30%, Volatility > 3%.
   Add all results to a watchlist (e.g. "Qulla US", "Qulla SG", "Qulla HK"). Refresh it weekly.
   (You can also scan an index such as S&P 500, HSI or STI directly, but those are mostly large caps.)
2. **Pine Screener** (Products > Screeners > Pine): pick the watchlist, pick "Qullamaggie Signals", timeframe 1D.
3. Add the filter **Signal ≥ 1** and press Scan after the market closes.
   Columns: Signal (1 = breakout, 2 = EP day 2, -1 = blocked), Entry, Stop loss, TP1, Risk %, ADR %,
   Below pivot %, Turnover $M, Market (2 green, 1 yellow, 0 red), TP2 trail SMA.

## 3. Get alerts on your phone
On a watchlist: Create alert > Condition "Qullamaggie Signals" > **Any alert() function call**, once per bar close.
Each alert carries ticker, entry, SL, TP1 and TP2. Turn on "Notify in app" for TradingView mobile push.
(Watchlist alerts need a paid plan. Telegram from TradingView needs a webhook relay; the existing GitHub
engine already sends US plans to Telegram.)

## Differences from the Python engine
- Pine cannot rank the whole market, so "top 1-2% on 1/3/6-month return" becomes fixed thresholds:
  1M ≥ +25% or 3M ≥ +50% or 6M ≥ +100% (inputs). Adjust if the scan returns too many or too few.
- Market filter: Nasdaq for US stocks; **STI for SGX and Hang Seng for HKEX** (the document only uses the Nasdaq;
  the local indexes are my adaptation).
- EP fundamentals (revenue/EPS growth, surprise) are not checked in Pine: EP plans say "check the news".
- Turnover is converted to USD (default minimum $5M/day). Minimum price default 1 (local currency) for SG/HK.
- Earnings block uses TradingView's next-earnings date, which can be missing for SG/HK stocks.
