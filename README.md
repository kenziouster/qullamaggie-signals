# Qullamaggie signals (paper trading)

Autonomous paper trader for the Qullamaggie Trading System (Breakout + Episodic Pivot) on US stocks.
GitHub Actions runs `qulla_engine.py` on a schedule and sends alerts to Telegram:
BUY (stock, entry, stop loss, TP), SELL (TP1 at day 3-5, trailing 10/20-day SMA exit, stops),
Nasdaq market-light changes, and a weekly paper P&L report. It never places real orders.

## Setup
1. Settings > Secrets and variables > Actions > New repository secret:
   `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.
2. Actions tab > qullamaggie > Run workflow: `notify-test` (you should get a Telegram message), then `run`
   (first market scan, about 10 minutes).
3. Nothing else: the schedule in `.github/workflows/qullamaggie.yml` takes over. The paper book is saved in `state/`.

Rules: `docs/strategy.md`. Operations: `docs/operations.md`.
