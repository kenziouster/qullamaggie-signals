# Qullamaggie signals (paper trading)

Autonomous paper trader for the Qullamaggie Trading System (Breakout + Episodic Pivot) on US stocks.
Once a day after the US close (07:05 China time, Tue-Sat) GitHub Actions runs `qulla_engine.py` and sends
one Telegram plan for the next session: BUY STOP orders (stock, entry, stop loss, TP1, TP2 trailing rule),
SELL actions for open paper positions, the Nasdaq market light, and on Fridays a weekly paper P&L report.
The paper book fills yesterday's orders from the next day's prices automatically. It never places real orders.

## Setup
1. Settings > Secrets and variables > Actions > New repository secret:
   `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.
2. Actions tab > qullamaggie > Run workflow: `notify-test` (you should get a Telegram message), then `run`
   (first market scan, about 10 minutes).
3. Nothing else: the schedule in `.github/workflows/qullamaggie.yml` takes over. The paper book is saved in `state/`.

Rules: `docs/strategy.md`. Operations: `docs/operations.md`.
