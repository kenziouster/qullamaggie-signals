# Operations

## 1. Settings (environment variables)
| Variable | Meaning | Default |
|---|---|---|
| `PAPER_EQUITY` | Virtual paper-trading account in USD (alerts never show share counts) | `100000` |
| `RISK_PCT` | Paper risk per trade, e.g. `0.005` = 0.5% | `0.005` |
| `MAX_POSITIONS` | Open positions | `4` |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Telegram delivery | unset |
| `ALERT_WEBHOOK` | Optional Slack/Discord webhook | unset |
| `OR_MINUTES` | Opening range length (5 or 60) | `5` |
| `MARKET_FILTER` | `on` / `off` | `on` |
| `PARABOLIC_SHORT` | `on` / `off` | `off` |
| `WATCHLIST` | Comma list to scan instead of the whole market (ranks only inside it) | unset |
| `AGENT_HOME` | State folder | `~/qulla-agent` |

## 2. Telegram in 3 minutes
1. In Telegram open **@BotFather** → `/newbot` → pick a name → copy the token.
2. Send any message to your new bot.
3. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser; the number at `"chat":{"id": …}` is your
   chat id.
4. Put both in the environment and run `python3 qulla_engine.py notify-test`.

## 3. Install
```
mkdir ~/qulla-agent && cp scripts/qulla_engine.py ~/qulla-agent/
pip install numpy pandas yfinance requests
cd ~/qulla-agent && python3 qulla_engine.py check
python3 qulla_engine.py universe --refresh
python3 qulla_engine.py run        # first scan: ~5-10 min, builds the watchlist and liquid list
```

## 4. Run it autonomously (pick one)
**A. Daemon (simplest; PC or VPS that stays on during US hours)**
`python3 qulla_engine.py daemon` handles the time zone and the whole schedule. Windows: start it from Task
Scheduler "At log on"; Linux VPS: a systemd service or `nohup`.
Malaysia/Singapore time (UTC+8): pre-market 22:10, open 22:30 (21:30 in US summer time), close 05:00.

**C. GitHub Actions (no PC, free)** — `deploy/github-actions/`: put `qulla_engine.py` and the `.github` folder
in a private repo, add the secrets `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`, then run the workflow once by hand
with `cmd = run`. The paper book is committed back to the repo after every job. Live checks run every 10 minutes
(GitHub may delay a scheduled job by several minutes; late entries are flagged). Free private-repo quota is
2,000 minutes a month; this uses roughly 1,500–2,000, so check Settings > Billing after the first week.

**B. Cron (UTC, Mon–Fri)** — the engine checks New York time itself, so these windows cover summer and winter:
| Job | Cron (UTC) |
|---|---|
| premarket | `10,25 13,14 * * 1-5` |
| live | `*/3 13-20 * * 1-5` |
| preclose | `45 19,20 * * 1-5` |
| run | `30 21,22 * * 1-5` |
| universe | `0 14 * * 6` → `universe --refresh` |

## 5. Daily use (fully autonomous paper trading)
- Every BUY is paper-traded automatically (up to 4 open). Exits (stop, TP1, trail SMA, market turning RED) are
  applied by the engine and sent as SELL alerts. Nothing needs your input.
- Friday after the close: weekly paper P&L report (`weekly`).
- Optional: `drop SYM` / `add SYM ENTRY SL` to edit the paper book by hand.
- `status` / `report` for the paper book. `touch ~/qulla-agent/HALT` stops all signals.

## 6. Files in `~/qulla-agent/`
`universe.json`, `prices.pkl`, `watch.json` (tomorrow's breakouts), `liquid.json` (EP scan list),
`ep_today.json`, `state.json` (paper book), `signals.csv`, `trades.csv`, `summary.json`, `log.jsonl`, `HALT`.
