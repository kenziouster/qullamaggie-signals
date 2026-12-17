#!/usr/bin/env python3
"""
Qullamaggie Trading System engine (US stocks). SIGNALS + PAPER BOOK ONLY. It never places broker orders.
Source: "Qullamaggie 交易系统解析" (video breakdown, Speculation Lab, 2026-10-17). See references/strategy.md.

This script is the only component allowed to decide signals, entry, stop loss (SL) and take profit (TP).

THREE SETUPS
  BREAKOUT (long)   Weekly-style scan after each close: top 1-2% of the market on 1/3/6-month return, ADR(20) >= 5%,
                    20-day dollar volume >= $5M (doc: "at least several million"). Pattern: a >= 30% move inside ~3 months,
                    then a 2-week..2-month base (10-40 bars) with higher lows and tightening ranges, holding a rising
                    10/20 (or 50) SMA. Pivot = top of the base. No buy within 3 days of earnings.
                    Trigger (live): price trades above max(opening-range high, pivot). OR = first 5-min bar.
                    SL = low of the day at the trigger. Skip if SL is wider than 1 x ADR.
  EPISODIC PIVOT    Gap >= 10% on a surprise catalyst (mostly earnings) with heavy early volume. Fundamentals are
  (long)            checked (revenue and EPS YoY >= 30% and a positive surprise >= 10%). Unverified catalysts are
                    sent at half risk with a warning. Trigger: price above the opening-range high.
                    SL = low of the day, at most 1.5 x ADR wide.
  PARABOLIC SHORT   OFF by default (Qullamaggie himself advises against it until you are very large).
                    +50% in <= 20 bars (cap >= $2B) or +200% (smaller), >= 3 up closes in a row.
                    Trigger: price breaks the opening-range low. SL = high of the day. TP1 = 10 SMA, TP2 = 20 SMA.

EXITS (longs, from the document)
  TP1   On day 3-5 after entry, on the first close above entry: sell 1/2 (doc: 1/3-1/2) and move SL to entry.
        The signal also shows a reference price of entry + 2R for that first strength.
  TP2   The rest trails a moving average: 10 SMA for fast movers, 20 SMA for slower ones. Sell on the FIRST
        CLOSE below it (pre-close warning at 15:45 New York, confirmed after the close). Intraday breaks do not count.

MARKET FILTER  Nasdaq Composite (^IXIC) 10 vs 20 SMA.
  GREEN  10 > 20 and both rising          -> all setups, full risk
  YELLOW one of them flat or turning down  -> half risk
  RED    10 < 20, or both falling          -> no breakouts; EP at half risk only

PAPER BOOK  every signal is paper-traded automatically (up to 4 open), sized on a virtual PAPER_EQUITY account
       (default $100k) at RISK_PCT (0.5%) risk, capped at 20% per stock. Alerts show no share counts.
MARKET CHANGE  when the Nasdaq light changes, an alert goes out; on a turn to RED, positions in profit that have
       not reached TP1 sell 1/2 and move the stop to entry [engine rule, after the doc's Tesla 2020 example].
WEEKLY  Friday after the close: paper P&L report.

Commands
  check | notify-test | universe [--refresh]
  run          after the US close: manage the paper book, rebuild the breakout watchlist, NOTIFY
  scan         same scan as run, prints only (no state changes, no messages)
  premarket    09:00-09:29 New York: pre-market gappers >= 10% (EP watch), NOTIFY
  live         during the session: triggers for watchlist breakouts, EPs, (parabolic shorts), stop hits
  preclose     15:40-15:55 New York: warn when an open position is about to close below its trail SMA
  daemon       runs all of the above on schedule by itself (leave it running on a PC/VPS)
  weekly       paper-trading P&L report (daemon: Fridays after the close)
  status | report | add SYM ENTRY SL [--setup X] [--shares N] | drop SYM
"""
import argparse, datetime as dt, json, math, os, re, sys, time, traceback
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

# =============================================================================================
# CONFIG. Do not edit without the user's instruction (SKILL.md hard rule 5).
# =============================================================================================
CFG = {
    # scan (breakouts)
    "min_price": 5.0, "dv_floor": 5e6, "dv_mult": 0, "adr_min": 5.0, "top_pct": 2.0, "max_candidates": 50,
    "prior_move_min": 0.30, "prior_window": 63, "base_min": 10, "base_max": 40, "base_depth_max": 0.35,
    "tighten_ratio": 0.85, "near_pivot_adr": 1.5, "near_pivot_max": 0.10, "earnings_block_days": 3,
    # live triggers
    "or_minutes": 5, "bo_stop_adr_max": 1.0, "late_adr": 0.5,
    "ep_gap_min": 0.10, "ep_day_vol": 2.0, "ep_vol_min": 0.30, "ep_vol_strong": 1.0, "ep_stop_adr_max": 1.5,
    "ep_growth_min": 0.30, "ep_surprise_min": 10.0, "ep_flat_base_max": 0.30,
    # parabolic short (off by default)
    "parabolic_short": "off", "ps_large_cap": 2e9, "ps_move_large": 0.50, "ps_move_small": 2.0,
    "ps_window": 20, "ps_up_days": 3,
    # exits
    "tp1_ref_r": 2.0, "partial_day_min": 3, "partial_day_max": 5, "partial_frac": 0.5, "fast_ret20": 0.25,
    # market filter
    "index": "^IXIC", "ma_fast": 10, "ma_slow": 20, "market_filter": "on",
    # size
    "risk_pct": 0.005, "max_positions": 4, "max_weight_small": 0.25, "max_weight": 0.20, "small_account": 100000,
    # data
    "history": "14mo", "universe_max_age_days": 7, "live_every_min": 3,
}
SYMBOL_LISTS = "https://raw.githubusercontent.com/rreichel3/US-Stock-Symbols/main/{ex}/{ex}_full_tickers.json"
NY = ZoneInfo("America/New_York")
HOME = os.path.expanduser(os.environ.get("AGENT_HOME", "~/qulla-agent"))
F = {k: os.path.join(HOME, v) for k, v in {
    "state": "state.json", "summary": "summary.json", "log": "log.jsonl", "universe": "universe.json",
    "prices": "prices.pkl", "trades": "trades.csv", "signals": "signals.csv", "halt": "HALT",
    "watch": "watch.json", "ep": "ep_today.json", "liquid": "liquid.json"}.items()}


def env(k, d=None):
    v = os.environ.get(k)
    return v if v not in (None, "") else d


def cfg(k):
    over = {"risk_pct": "RISK_PCT", "max_positions": "MAX_POSITIONS", "market_filter": "MARKET_FILTER",
            "parabolic_short": "PARABOLIC_SHORT", "or_minutes": "OR_MINUTES", "adr_min": "ADR_MIN"}
    if k in over and env(over[k]) is not None:
        v = env(over[k])
        return v.lower() if isinstance(CFG[k], str) else type(CFG[k])(v)
    return CFG[k]


def account():
    """Virtual paper-trading account (alerts show no share sizes)."""
    return float(env("PAPER_EQUITY", "100000"))


def now_utc():
    a = env("ENGINE_ASOF")          # testing: pretend it is this UTC time
    return dt.datetime.fromisoformat(a).replace(tzinfo=dt.timezone.utc) if a else dt.datetime.now(dt.timezone.utc)


def now_ny():
    return now_utc().astimezone(NY)


def log(event, **kw):
    os.makedirs(HOME, exist_ok=True)
    rec = {"ts": now_utc().isoformat(timespec="seconds"), "event": event, **kw}
    with open(F["log"], "a") as fh:
        fh.write(json.dumps(rec, default=str) + "\n")


def save_json(p, obj):
    os.makedirs(HOME, exist_ok=True)
    with open(p + ".tmp", "w") as fh:
        json.dump(obj, fh, indent=1, default=str)
    os.replace(p + ".tmp", p)


def load_json(p, default):
    try:
        return json.load(open(p))
    except Exception:
        return default


def notify(text):
    """Print a NOTIFY block (for an agent to relay) and push to Telegram / webhook. Never raises."""
    print("\n=== NOTIFY ===\n" + text + "\n=== END NOTIFY ===")
    log("notify", text=text)
    sent = []
    if env("ENGINE_NO_PUSH"):
        return sent
    try:
        import requests
        tok, chat = env("TELEGRAM_BOT_TOKEN"), env("TELEGRAM_CHAT_ID")
        if tok and chat:
            for i in range(0, len(text), 3900):
                r = requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                                  json={"chat_id": chat, "text": text[i:i + 3900], "disable_web_page_preview": True}, timeout=15)
                if not r.ok:
                    log("telegram_error", status=r.status_code, body=r.text[:300])
            sent.append("telegram")
        if env("ALERT_WEBHOOK"):
            requests.post(env("ALERT_WEBHOOK"), json={"text": text, "content": text[:1900]}, timeout=15); sent.append("webhook")
    except Exception as e:
        log("notify_failed", error=str(e))
    return sent


def f2(x):
    return f"{x:,.2f}"

# =============================================================================================
# UNIVERSE AND DATA
# =============================================================================================
def build_universe(refresh=False):
    u = load_json(F["universe"], None)
    if u and not refresh:
        age = (now_utc() - dt.datetime.fromisoformat(u["built"])).days
        if age <= CFG["universe_max_age_days"] or u.get("source") == "user":
            return u
    if env("WATCHLIST"):
        syms = [s.strip().upper().replace(".", "-") for s in env("WATCHLIST").split(",") if s.strip()]
        u = {"built": now_utc().isoformat(), "source": "user", "stocks": [{"symbol": s, "name": s, "cap": None} for s in syms]}
        save_json(F["universe"], u); return u
    import requests
    seen, stocks = set(), []
    for ex in ("nasdaq", "nyse", "amex"):
        r = requests.get(SYMBOL_LISTS.format(ex=ex), timeout=60); r.raise_for_status()
        for x in r.json():
            s, name = x["symbol"].strip(), x.get("name", "")
            if not s or any(c in s for c in "^/ ") or len(s) > 5:
                continue
            if re.search(r"\b(Warrants?|Units?|Rights?|Preferred|Notes due)\b|Depositary Shares Each", name):
                continue
            try:
                cap = float(x.get("marketCap") or 0)
                px = float(str(x.get("lastsale", "0")).replace("$", "") or 0)
                vol = float(x.get("volume") or 0)
            except ValueError:
                continue
            # loose pre-filter; the real liquidity test uses 20-day dollar volume
            if px >= CFG["min_price"] * 0.6 and cap >= 50e6 and px * vol >= 0.5e6:
                sym = s.replace(".", "-")
                if sym not in seen:
                    seen.add(sym); stocks.append({"symbol": sym, "name": name, "cap": cap})
    u = {"built": now_utc().isoformat(), "source": "rreichel3/US-Stock-Symbols", "stocks": stocks}
    save_json(F["universe"], u); log("universe", n=len(stocks))
    return u


def _clean(x):
    x = x[["Open", "High", "Low", "Close", "Volume"]].dropna()
    return x[(x.Close > 0)]


def download_daily(symbols, chunk=200):
    import yfinance as yf
    out = {}
    def grab(b):
        for a in range(3):
            try:
                return yf.download(b, period=CFG["history"], interval="1d", auto_adjust=True, group_by="ticker",
                                   progress=False, threads=True)
            except Exception:
                time.sleep(5 * (a + 1))
    for i in range(0, len(symbols), chunk):
        b = symbols[i:i + chunk]; d = grab(b)
        if d is None:
            continue
        for s in b:
            try:
                x = _clean(d[s] if isinstance(d.columns, pd.MultiIndex) else d)
                x.index = pd.to_datetime(x.index).tz_localize(None).normalize()
                if len(x) >= 60:
                    out[s] = x
            except Exception:
                pass
    return out


def drop_incomplete(frames):
    ny = now_ny(); today = pd.Timestamp(ny.date())
    done = ny.time() >= dt.time(16, 10)
    out = {}
    for s, d in frames.items():
        d = d[d.index <= today]
        if len(d) and d.index[-1] == today and not done:
            d = d.iloc[:-1]
        out[s] = d
    return out


def load_daily(symbols, fresh=True):
    if env("ENGINE_DATA_PKL"):
        frames = pd.read_pickle(env("ENGINE_DATA_PKL"))
        frames = {s: d for s, d in frames.items() if s in set(symbols)}
    elif not fresh and os.path.exists(F["prices"]) and time.time() - os.path.getmtime(F["prices"]) < 20 * 3600:
        frames = pd.read_pickle(F["prices"])
    else:
        frames = download_daily(symbols)
        if fresh:                                   # only full scans replace the cache
            pd.to_pickle(frames, F["prices"])
    return drop_incomplete(frames)


def download_intraday(symbols, prepost=False):
    """Today's 5-minute bars (New York time). {symbol: DataFrame}."""
    if not symbols:
        return {}
    if env("ENGINE_INTRADAY_PKL"):
        fr = pd.read_pickle(env("ENGINE_INTRADAY_PKL"))
        t = now_ny()
        out = {}
        for s in symbols:
            if s in fr:
                x = fr[s]; x = x[x.index <= t]
                if not prepost:
                    x = x[x.index.time >= dt.time(9, 30)]
                out[s] = x
        return out
    import yfinance as yf
    out = {}
    for i in range(0, len(symbols), 200):
        b = symbols[i:i + 200]
        try:
            d = yf.download(b, period="1d", interval="5m", prepost=prepost, auto_adjust=False, group_by="ticker",
                            progress=False, threads=True)
        except Exception as e:
            log("intraday_failed", error=str(e)); continue
        for s in b:
            try:
                x = _clean(d[s] if isinstance(d.columns, pd.MultiIndex) else d)
                idx = pd.to_datetime(x.index)
                x.index = idx.tz_convert(NY) if idx.tz is not None else idx.tz_localize("UTC").tz_convert(NY)
                x = x[x.index.date == now_ny().date()]
                if len(x):
                    out[s] = x
            except Exception:
                pass
    return out


def next_earnings(sym):
    """Next earnings date (date) or None. Best effort."""
    try:
        import yfinance as yf
        cal = yf.Ticker(sym).calendar
        ds = cal.get("Earnings Date") if isinstance(cal, dict) else None
        if ds:
            ds = [pd.Timestamp(x).date() for x in (ds if isinstance(ds, (list, tuple)) else [ds])]
            fut = [x for x in ds if x >= now_ny().date()]
            return min(fut) if fut else None
    except Exception:
        pass
    return None


def fundamentals(sym):
    """EP check: revenue and EPS YoY of the latest quarter, last surprise %. Best effort; None = unknown."""
    out = {"rev_yoy": None, "eps_yoy": None, "eps_turn": False, "surprise": None, "last_report": None}
    if env("ENGINE_FUND_JSON"):
        return {**out, **load_json(env("ENGINE_FUND_JSON"), {}).get(sym, {})}
    try:
        import yfinance as yf
        t = yf.Ticker(sym)
        q = t.quarterly_income_stmt
        if q is not None and q.shape[1] >= 5:
            q = q.sort_index(axis=1, ascending=False)
            def yoy(row):
                if row not in q.index:
                    return None, False
                a, b = q.loc[row].iloc[0], q.loc[row].iloc[4]
                if pd.isna(a) or pd.isna(b):
                    return None, False
                if b <= 0:
                    return None, bool(a > 0)
                return float(a / b - 1), False
            out["rev_yoy"], _ = yoy("Total Revenue")
            for row in ("Diluted EPS", "Basic EPS", "Net Income"):
                g, turn = yoy(row)
                if g is not None or turn:
                    out["eps_yoy"], out["eps_turn"] = g, turn; break
        ed = t.get_earnings_dates(limit=8)
        if ed is not None and len(ed):
            ed = ed.dropna(subset=["Reported EPS"]) if "Reported EPS" in ed else ed
            if len(ed):
                row = ed.sort_index(ascending=False).iloc[0]
                out["last_report"] = str(pd.Timestamp(ed.sort_index(ascending=False).index[0]).date())
                s = row.get("Surprise(%)")
                out["surprise"] = None if s is None or pd.isna(s) else float(s)
    except Exception as e:
        log("fundamentals_failed", sym=sym, error=str(e))
    return out

# =============================================================================================
# MARKET FILTER
# =============================================================================================
def market_state(idx):
    if idx is None or len(idx) < 30:
        return {"state": "UNKNOWN", "text": "Nasdaq data missing: treat as YELLOW", "risk_mult": 0.5, "breakouts": True}
    c = idx.Close
    f, s = c.rolling(cfg("ma_fast")).mean(), c.rolling(cfg("ma_slow")).mean()
    fu, su = f.iloc[-1] > f.iloc[-3], s.iloc[-1] > s.iloc[-3]
    if f.iloc[-1] > s.iloc[-1] and fu and su:
        st, mult, bo = "GREEN", 1.0, True
    elif f.iloc[-1] < s.iloc[-1] or (not fu and not su):
        st, mult, bo = "RED", 0.5, False
    else:
        st, mult, bo = "YELLOW", 0.5, True
    if cfg("market_filter") == "off":
        mult, bo = 1.0, True
    txt = (f"Nasdaq {c.iloc[-1]:,.0f} | 10 SMA {f.iloc[-1]:,.0f} ({'up' if fu else 'down'}) | "
           f"20 SMA {s.iloc[-1]:,.0f} ({'up' if su else 'down'}) -> {st}")
    return {"state": st, "text": txt, "risk_mult": mult, "breakouts": bo, "date": str(c.index[-1].date())}

# =============================================================================================
# BREAKOUT PATTERN (daily bars)
# =============================================================================================
def sma(x, n):
    return float(np.mean(x[-n:]))


def breakout_pattern(d, adr):
    """Return (setup dict, None) or (None, reason)."""
    h, l, c = d.High.values, d.Low.values, d.Close.values
    n = len(c)
    if n < 130:
        return None, "not enough history"
    bm = CFG["base_max"]
    p = n - bm + int(np.argmax(h[-bm:]))           # peak = start of the base
    blen = n - p
    if blen < CFG["base_min"]:
        return None, f"still running (high {blen - 1} days ago)"
    H = float(h[p])
    L0 = float(np.min(l[max(0, p - CFG["prior_window"]):p + 1]))
    move = H / L0 - 1
    if move < CFG["prior_move_min"]:
        return None, f"prior move only +{move:.0%}"
    base_l = l[p:]
    blow = float(base_l.min()); depth = 1 - blow / H
    if depth > CFG["base_depth_max"]:
        return None, f"base too deep ({depth:.0%})"
    if int(np.argmin(base_l)) > 0.75 * (blen - 1):
        return None, "lows still falling"
    if len(base_l) >= 10 and base_l[-5:].min() < base_l[-10:-5].min() * 0.99:
        return None, "no higher lows"
    rng = (h - l) / c
    early = float(np.mean(rng[p:p + max(5, blen // 2)])); late = float(np.mean(rng[-5:]))
    if late > CFG["tighten_ratio"] * early:
        return None, "ranges not tightening"
    s10, s20, s50 = sma(c, 10), sma(c, 20), sma(c, 50)
    r10, r20, r50 = s10 > np.mean(c[-15:-5]), s20 > np.mean(c[-25:-5]), s50 > np.mean(c[-55:-5])
    last = float(c[-1])
    if last >= s10 * 0.98 and r10:
        ride = 10
    elif last >= s20 * 0.98 and r20:
        ride = 20
    elif last >= s50 * 0.98 and r50:
        ride = 50
    else:
        return None, "not holding a rising 10/20/50 SMA"
    if last >= H:
        return None, "closed above the pivot already"
    dist = H / last - 1
    if dist > min(CFG["near_pivot_adr"] * adr / 100, CFG["near_pivot_max"]):
        return None, f"{dist:.1%} below pivot (too far)"
    ret20 = last / c[-21] - 1
    fast = ride == 10 or ret20 >= CFG["fast_ret20"]
    return {"pivot": round(H, 2), "base_days": blen, "prior_move": round(move, 3), "depth": round(depth, 3),
            "tight": round(late / early, 2), "ride_sma": ride, "trail_sma": 10 if fast else 20,
            "dist": round(dist, 4), "close": round(last, 2), "base_low": round(blow, 2), "last_low": round(float(l[-1]), 2),
            "sma10": round(s10, 2), "sma20": round(s20, 2), "sma50": round(s50, 2)}, None


def parabolic_candidate(d, cap):
    c = d.Close.values
    if len(c) < 25:
        return None
    w = CFG["ps_window"]
    move = c[-1] / np.min(d.Low.values[-w:]) - 1
    big = cap is not None and cap >= CFG["ps_large_cap"]
    need = CFG["ps_move_large"] if big else CFG["ps_move_small"]
    ups = 0
    for i in range(len(c) - 1, 0, -1):
        if c[i] > c[i - 1]:
            ups += 1
        else:
            break
    if move >= need and ups >= CFG["ps_up_days"]:
        return {"move": round(float(move), 3), "up_days": ups, "close": round(float(c[-1]), 2),
                "sma10": round(sma(c, 10), 2), "sma20": round(sma(c, 20), 2), "large": big}
    return None

# =============================================================================================
# SIZING
# =============================================================================================
def sizing(entry, sl, mult=1.0):
    acct = account()
    if not acct:
        return None
    risk_ps = abs(entry - sl)
    if risk_ps <= 0:
        return None
    risk_usd = acct * cfg("risk_pct") * mult
    wmax = CFG["max_weight_small"] if acct < CFG["small_account"] else CFG["max_weight"]
    sh = math.floor(risk_usd / risk_ps)
    capped = False
    if sh * entry > acct * wmax:
        sh, capped = math.floor(acct * wmax / entry), True
    return {"shares": sh, "value": round(sh * entry, 2), "weight": round(sh * entry / acct, 3),
            "risk_usd": round(sh * risk_ps, 2), "risk_pct": round(sh * risk_ps / acct, 4), "capped": capped}


def size_line(sz):
    if not sz:
        return "Size: set ACCOUNT_SIZE to get a share count"
    return (f"Size: {sz['shares']} shares ≈ ${sz['value']:,.0f} ({sz['weight']:.0%} of account), "
            f"risk ${sz['risk_usd']:,.0f} ({sz['risk_pct']:.2%})" + (" [capped by max weight]" if sz["capped"] else ""))

# =============================================================================================
# STATE / PAPER BOOK
# =============================================================================================
def load_state():
    return load_json(F["state"], {"open": [], "closed": [], "fired": {}, "done": {}, "pending": []})


def append_csv(path, rec):
    os.makedirs(HOME, exist_ok=True)
    pd.DataFrame([rec]).to_csv(path, mode="a", header=not os.path.exists(path), index=False)


def open_slots(st):
    return cfg("max_positions") - len(st["open"])


def add_position(st, sig):
    pos = {k: sig[k] for k in ("symbol", "setup", "side", "entry", "sl", "trail_sma", "tp1_ref") if k in sig}
    pos.update({"date": sig["date"], "init_sl": sig["sl"], "shares": (sig.get("size") or {}).get("shares"),
                "remaining": 1.0, "partial": False, "realized_r": 0.0, "last_bar": sig["date"],
                "tp1": sig.get("tp1"), "tp2": sig.get("tp2")})
    st["open"].append(pos)


def close_position(st, pos, price, reason, date):
    r0 = abs(pos["entry"] - pos["init_sl"]) or 1e-9
    sign = 1 if pos.get("side", "long") == "long" else -1
    r = pos["realized_r"] + pos["remaining"] * sign * (price - pos["entry"]) / r0
    rec = {"symbol": pos["symbol"], "setup": pos["setup"], "side": pos.get("side", "long"), "entry_date": pos["date"],
           "exit_date": date, "entry": pos["entry"], "init_sl": pos["init_sl"], "exit": round(price, 2),
           "reason": reason, "r": round(r, 2),
           "pnl_usd": round(r * r0 * pos["shares"], 2) if pos.get("shares") else None}
    st["closed"].append(rec); append_csv(F["trades"], rec)
    st["open"] = [p for p in st["open"] if p is not pos]
    return rec

# =============================================================================================
# DAILY CYCLE
# =============================================================================================
def daily_scan(frames, caps):
    """Momentum screen -> breakout setups. Returns dict."""
    stocks = {s: d for s, d in frames.items() if not s.startswith("^") and len(d) >= 130}
    if not stocks:
        return {"setups": [], "screened": 0, "liquid": {}, "parabolic": [], "thresholds": {}}
    C = pd.DataFrame({s: d.Close for s, d in stocks.items()})
    last = C.ffill().iloc[-1]
    rets = {k: (last / C.ffill().iloc[-1 - k] - 1) for k in (21, 63, 126) if len(C) > k + 1}
    ranks = pd.DataFrame({k: v.rank(pct=True) * 100 for k, v in rets.items()})
    adr, dv, adv = {}, {}, {}
    for s, d in stocks.items():
        t = d.iloc[-20:]
        adr[s] = float(((t.High / t.Low).mean() - 1) * 100)
        dv[s] = float((t.Close * t.Volume).mean()); adv[s] = float(t.Volume.mean())
    adr, dv = pd.Series(adr), pd.Series(dv)
    acct = account()
    dv_min = max(CFG["dv_floor"], CFG["dv_mult"] * acct)
    top, amin = CFG["top_pct"], cfg("adr_min")
    def screen(top, amin, dmin):
        ok = (ranks.max(axis=1) >= 100 - top) & (adr >= amin) & (dv >= dmin) & (last >= CFG["min_price"])
        return list(ok[ok].index)
    sel = screen(top, amin, dv_min)
    while len(sel) > CFG["max_candidates"]:        # doc: more than 50 -> raise the bars
        if top > 1.0:
            top = round(top - 0.25, 2)
        else:
            amin += 0.5; dv_min *= 1.25
        sel = screen(top, amin, dv_min)
    setups, rejected = [], {}
    for s in sel:
        su, why = breakout_pattern(stocks[s], adr[s])
        if su:
            su.update({"symbol": s, "adr": round(adr[s], 2), "dollar_vol": round(dv[s]),
                       "rank": {f"{k}d": round(float(ranks.loc[s, k]), 1) for k in ranks.columns}})
            setups.append(su)
        else:
            rejected[s] = why
    # earnings block (only for setups: small number of lookups)
    today = now_ny().date()
    for su in setups:
        e = next_earnings(su["symbol"]) if not env("ENGINE_DATA_PKL") else None
        su["earnings"] = str(e) if e else None
        su["earnings_block"] = bool(e and (e - today).days <= CFG["earnings_block_days"] + 1)
    setups.sort(key=lambda x: (x["earnings_block"], x["dist"], x["tight"]))
    liquid = {s: {"prev_close": round(float(last[s]), 4), "adv": round(adv[s]), "adr": round(float(adr[s]), 2),
                  "ret126": round(float(rets[126][s]), 3) if 126 in rets and not pd.isna(rets[126][s]) else None,
                  "sma10": round(sma(stocks[s].Close.values, 10), 2), "sma20": round(sma(stocks[s].Close.values, 20), 2)}
              for s in dv.index if dv[s] >= dv_min and last[s] >= CFG["min_price"]}
    ep_today = []
    for s in liquid:
        d = stocks[s]
        if len(d) < 30:
            continue
        b, prev = d.iloc[-1], d.iloc[-2]
        gap = b.Open / prev.Close - 1
        adv_prev = float(d.Volume.iloc[-21:-1].mean())
        vr = b.Volume / max(adv_prev, 1)
        rngb = b.High - b.Low
        if gap >= CFG["ep_gap_min"] and vr >= CFG["ep_day_vol"] and rngb > 0 and (b.Close - b.Low) / rngb >= 0.5:
            c0 = d.Close.values
            pre = c0[-2] / c0[-128] - 1 if len(c0) > 128 else None
            ep_today.append({"symbol": s, "gap": round(float(gap), 4), "vol_ratio": round(float(vr), 2),
                             "high": round(float(b.High), 2), "low": round(float(b.Low), 2), "close": round(float(b.Close), 2),
                             "adr": round(float(adr[s]), 2), "ret126": None if pre is None else round(float(pre), 3),
                             "sma10": round(sma(c0, 10), 2), "sma20": round(sma(c0, 20), 2)})
    para = []
    if cfg("parabolic_short") == "on":
        for s in liquid:
            pc = parabolic_candidate(stocks[s], caps.get(s))
            if pc:
                pc["symbol"] = s; pc["adr"] = round(float(adr[s]), 2); para.append(pc)
    return {"setups": setups, "screened": len(sel), "rejected": rejected, "liquid": liquid, "parabolic": para, "ep_today": ep_today,
            "thresholds": {"top_pct": top, "adr_min": amin, "dollar_vol_min": round(dv_min)},
            "candle": str(C.index[-1].date())}


def manage_positions(st, frames):
    """Walk each open position through new daily candles. Returns event lines."""
    ev = []
    for pos in list(st["open"]):
        d = frames.get(pos["symbol"])
        if d is None or not len(d):
            continue
        ed = pd.Timestamp(pos["date"])
        lastp = pd.Timestamp(pos.get("last_bar") or pos["date"])
        bars = d[d.index >= ed]
        closed = False
        for t, b in bars.iterrows():
            if t < lastp or (t == lastp and t != ed) or closed:
                continue
            day = int((bars.index <= t).sum()) - 1               # 0 = entry day
            ds = str(t.date())
            hist = d[d.index <= t].Close.values
            if pos.get("side", "long") == "long":
                if b.Low < pos["sl"] - 1e-9:
                    px = min(pos["sl"], b.Open) if day > 0 else pos["sl"]
                    rec = close_position(st, pos, px, "breakeven stop" if pos["partial"] else "stop loss", ds)
                    ev.append(f"🔴 {pos['symbol']}: stop {f2(pos['sl'])} hit on {ds} -> closed, {rec['r']:+.2f}R"); closed = True; continue
                if day == 0:
                    continue
                if not pos["partial"] and pos.get("tp1_ref") and b.High >= pos["tp1_ref"]:
                    frac = CFG["partial_frac"]; r0 = pos["entry"] - pos["init_sl"]
                    pos["realized_r"] += frac * (pos["tp1_ref"] - pos["entry"]) / r0
                    pos["remaining"] -= frac; pos["partial"] = True; pos["sl"] = pos["entry"]
                    ev.append(f"🟡 {pos['symbol']} TP1 hit at {f2(pos['tp1_ref'])} (day {day}): 1/2 sold, MOVE STOP to entry {f2(pos['entry'])}. "
                              f"Rest trails the {pos['trail_sma']}-day SMA.")
                elif not pos["partial"] and CFG["partial_day_min"] <= day <= CFG["partial_day_max"] and b.Close > pos["entry"]:
                    frac = CFG["partial_frac"]
                    r0 = pos["entry"] - pos["init_sl"]
                    pos["realized_r"] += frac * (b.Close - pos["entry"]) / r0
                    pos["remaining"] -= frac; pos["partial"] = True; pos["sl"] = pos["entry"]
                    ev.append(f"🟡 {pos['symbol']} TP1 (day {day}, close {f2(b.Close)}): SELL 1/2 at the next open "
                              f"and MOVE STOP to entry {f2(pos['entry'])}. Rest trails the {pos['trail_sma']}-day SMA.")
                elif not pos["partial"] and day == CFG["partial_day_max"] and b.Close <= pos["entry"]:
                    ev.append(f"⚪ {pos['symbol']}: day {day}, no first strength (close {f2(b.Close)} ≤ entry). Keep stop {f2(pos['sl'])}.")
                n = pos["trail_sma"]
                if (pos["partial"] or day > CFG["partial_day_max"]) and len(hist) >= n:
                    m = float(np.mean(hist[-n:]))
                    if b.Close < m:
                        rec = close_position(st, pos, float(b.Close), f"close below {n} SMA", ds)
                        ev.append(f"🔵 {pos['symbol']} TP2: closed {f2(b.Close)} below the {n}-day SMA ({f2(m)}) -> "
                                  f"SELL the rest (at the close / next open). Trade {rec['r']:+.2f}R"); closed = True; continue
            else:                                                 # parabolic short
                if b.High > pos["sl"] + 1e-9 and day > 0:
                    rec = close_position(st, pos, max(pos["sl"], b.Open), "stop loss", ds)
                    ev.append(f"🔴 {pos['symbol']} short: stop {f2(pos['sl'])} hit -> covered, {rec['r']:+.2f}R"); closed = True; continue
                if day == 0:
                    continue
                s10, s20 = float(np.mean(hist[-10:])), float(np.mean(hist[-20:]))
                r0 = pos["init_sl"] - pos["entry"]
                if not pos["partial"] and b.Low <= s10:
                    pos["realized_r"] += 0.5 * (pos["entry"] - s10) / r0; pos["remaining"] = 0.5
                    pos["partial"] = True; pos["sl"] = pos["entry"]
                    ev.append(f"🟡 {pos['symbol']} short TP1: reached the 10 SMA {f2(s10)} -> cover 1/2, stop to entry {f2(pos['entry'])}")
                if pos["partial"] and b.Low <= s20:
                    rec = close_position(st, pos, s20, "20 SMA target", ds)
                    ev.append(f"🔵 {pos['symbol']} short TP2: reached the 20 SMA {f2(s20)} -> cover the rest, {rec['r']:+.2f}R"); closed = True; continue
        if not closed:
            pos["last_bar"] = str(d.index[-1].date())
    return ev


def scan_core(fresh=True):
    u = build_universe()
    caps = {s["symbol"]: s.get("cap") for s in u["stocks"]}
    st = load_state()
    syms = sorted(set(caps) | {p["symbol"] for p in st["open"]}) + [CFG["index"]]
    frames = load_daily(syms, fresh=fresh)
    mk = market_state(frames.get(CFG["index"]))
    res = daily_scan(frames, caps)
    res["market"] = mk; res["universe"] = len(u["stocks"]); res["with_data"] = len(frames)
    return res, frames, st


def fmt_setup(x, mk):
    tent_sl = max(x["base_low"], round(x["pivot"] * (1 - x["adr"] / 100), 2))
    s = (f"• {x['symbol']}: pivot {f2(x['pivot'])} (close {f2(x['close'])}, {x['dist']:.1%} below) | "
         f"ADR {x['adr']:.1f}% | base {x['base_days']}d after +{x['prior_move']:.0%} | rides {x['ride_sma']} SMA")
    s += f" | SL ≈ {f2(tent_sl)}"
    if x.get("earnings"):
        s += f" | earnings {x['earnings']}" + (" ⛔ BLOCKED" if x["earnings_block"] else "")
    return s


def cmd_scan(a):
    res, frames, st = scan_core(fresh=not a.cached)
    out = {k: v for k, v in res.items() if k not in ("liquid", "rejected")}
    out["liquid_count"] = len(res["liquid"])
    print(json.dumps(out, indent=1, default=str))


def build_orders(res, mk):
    """Next-day buy-stop orders (after-close mode). Entry, SL, TP decided here."""
    orders = []
    if mk.get("breakouts", True):
        for x in res["setups"]:
            if x["earnings_block"]:
                continue
            entry = round(x["pivot"] + 0.01, 2)
            adr_usd = x["adr"] / 100 * entry
            sl = round(max(x["last_low"], entry - CFG["bo_stop_adr_max"] * adr_usd) - 0.01, 2)
            r = entry - sl
            orders.append({"symbol": x["symbol"], "setup": "Breakout", "entry": entry, "sl": sl,
                           "tp1_ref": round(entry + CFG["tp1_ref_r"] * r, 2), "trail_sma": x["trail_sma"],
                           "trail_now": x[f"sma{x['trail_sma']}"], "stop_adr": round(r / adr_usd, 2),
                           "notes": [f"Pivot {f2(x['pivot'])}, close {f2(x['close'])} ({x['dist']:.1%} below). "
                                     f"Base {x['base_days']}d after +{x['prior_move']:.0%}; ADR {x['adr']:.1f}%."]})
    for c in res.get("ep_today", []):
        entry, sl = round(c["high"] + 0.01, 2), round(c["low"] - 0.01, 2)
        adr_usd = c["adr"] / 100 * entry
        if (entry - sl) > CFG["ep_stop_adr_max"] * adr_usd:
            continue
        g = grade_ep(dict(c))
        if g["grade"] == "REJECT":
            continue
        notes = [f"Gapped {c['gap']:+.0%} today on {c['vol_ratio']:.1f}x normal volume, closed {f2(c['close'])}."] + g["notes"]
        if g["grade"] == "UNVERIFIED":
            notes.append("⚠️ Check the news/numbers before buying.")
        trail = 10 if c["gap"] >= 0.2 else 20
        r = entry - sl
        orders.append({"symbol": c["symbol"], "setup": "Episodic Pivot (EP)", "entry": entry, "sl": sl,
                       "tp1_ref": round(entry + CFG["tp1_ref_r"] * r, 2), "trail_sma": trail,
                       "trail_now": c[f"sma{trail}"], "stop_adr": round(r / adr_usd, 2), "notes": notes})
    return orders


def fmt_order(o):
    return "\n".join([f"🟢 BUY STOP {o['symbol']} — {o['setup']}",
                      f"Entry: {f2(o['entry'])} (buy only if price trades above; order valid tomorrow only)",
                      f"Stop loss: {f2(o['sl'])} ({(o['entry'] - o['sl']) / o['entry']:.1%} below entry, {o['stop_adr']:.2f} x ADR)",
                      f"TP1: sell 1/2 at {f2(o['tp1_ref'])} (+{CFG['tp1_ref_r']:.0f}R limit), or on day 3–5 if in profit; then move stop to {f2(o['entry'])}",
                      f"TP2: sell the rest on the first close below the {o['trail_sma']}-day SMA (now {f2(o['trail_now'])})"]
                     + ["   " + n for n in o["notes"]])


def fill_pending(st, frames):
    """Paper fills for yesterday's buy-stop orders using the next daily candle."""
    ev, keep = [], []
    for o in st.get("pending", []):
        d = frames.get(o["symbol"])
        nxt = d[d.index > pd.Timestamp(o["candle"])] if d is not None else None
        if nxt is None or not len(nxt):
            keep.append(o); continue
        b = nxt.iloc[0]; day = str(nxt.index[0].date())
        if b.High >= o["entry"]:
            if open_slots(st) <= 0 or any(p["symbol"] == o["symbol"] for p in st["open"]):
                ev.append(f"⏭ {o['symbol']} triggered but the paper book is full."); continue
            px = round(max(float(b.Open), o["entry"]), 2)
            sig = {**o, "side": "long", "entry": px, "date": day,
                   "size": sizing(px, o["sl"]) if px > o["sl"] else None}
            add_position(st, sig)
            append_csv(F["signals"], {k: sig.get(k) for k in ("date", "symbol", "setup", "entry", "sl", "tp1_ref", "trail_sma")})
            ev.append(f"✅ {o['symbol']} bought at {f2(px)} on {day} (stop {f2(o['sl'])}).")
        else:
            ev.append(f"⌛ {o['symbol']} did not reach {f2(o['entry'])} on {day}; order expired.")
    st["pending"] = keep
    return ev


def cmd_run(a):
    if os.path.exists(F["halt"]):
        print("HALTED: " + open(F["halt"]).read()); return
    res, frames, st = scan_core(fresh=True)
    ev = fill_pending(st, frames)
    ev += manage_positions(st, frames)
    mk = res["market"]
    prev = st.get("market_state")
    if prev and prev != mk["state"] and mk["state"] != "UNKNOWN":
        ev.insert(0, f"🚦 Market changed {prev} -> {mk['state']}.")
        if mk["state"] == "RED":
            # doc §4.6 (Tesla 2020): when the market weakened he cut positions early. [engine] rule:
            # every position not yet at TP1 and in profit sells 1/2 now and moves its stop to entry.
            for pos in st["open"]:
                d = frames.get(pos["symbol"])
                if d is None or pos["partial"] or pos.get("side", "long") != "long":
                    continue
                px = float(d.Close.iloc[-1])
                if px > pos["entry"]:
                    r0 = pos["entry"] - pos["init_sl"]
                    pos["realized_r"] += CFG["partial_frac"] * (px - pos["entry"]) / r0
                    pos["remaining"] -= CFG["partial_frac"]; pos["partial"] = True; pos["sl"] = pos["entry"]
                    ev.append(f"🟠 {pos['symbol']}: market turned RED -> SELL 1/2 at the next open (close {f2(px)}), MOVE STOP to entry {f2(pos['entry'])}.")
                else:
                    ev.append(f"🟠 {pos['symbol']}: market turned RED and the trade is not in profit -> keep stop {f2(pos['sl'])}, no adds.")
        elif prev == "RED":
            ev.append("Breakout buys are allowed again.")
    if mk["state"] != "UNKNOWN":
        st["market_state"] = mk["state"]
    orders = build_orders(res, mk)
    st["pending"] = [{**o, "candle": res.get("candle")} for o in orders]
    save_json(F["watch"], {"candle": res.get("candle"), "built": now_utc().isoformat(), "market": mk,
                           "setups": res["setups"], "orders": orders, "parabolic": res["parabolic"]})
    save_json(F["liquid"], {"candle": res.get("candle"), "stocks": res["liquid"]})
    save_json(F["state"], st)
    save_json(F["summary"], {k: v for k, v in res.items() if k != "liquid"} | {"events": ev, "orders": orders})
    nxt = (pd.Timestamp(res.get("candle")) + pd.offsets.BDay(1)).date() if res.get("candle") else "next session"
    lines = [f"📊 Qullamaggie plan for {nxt} (after the {res.get('candle')} close)", f"Market: {mk['text']}"]
    if mk["state"] == "RED":
        lines.append("⛔ RED: no breakout buys. EP orders only.")
    elif mk["state"] == "YELLOW":
        lines.append("⚠️ YELLOW: be careful (paper risk halved).")
    lines += ["", "SELL / position actions:"] + (ev or ["(none)"])
    if st["open"]:
        lines += ["", f"Open positions ({len(st['open'])}/{cfg('max_positions')}) — stop orders to keep in place:"]
        for p in st["open"]:
            d = frames.get(p["symbol"]); n = p.get("trail_sma", 10)
            m = float(d.Close.iloc[-n:].mean()) if d is not None and len(d) >= n else float("nan")
            last = float(d.Close.iloc[-1]) if d is not None else float("nan")
            lines.append(f"• {p['symbol']}: entry {f2(p['entry'])}, last {f2(last)}, STOP {f2(p['sl'])}"
                         + ("" if p["partial"] else f", TP1 ref {f2(p['tp1_ref'])}")
                         + f"; sell the rest if it closes below the {n}-day SMA (~{f2(m)})")
    lines += ["", f"BUY orders for {nxt} ({len(orders)}):"]
    lines += [fmt_order(o) for o in orders[:12]] or ["(none)"]
    blocked = [x["symbol"] for x in res["setups"] if x["earnings_block"]]
    if blocked:
        lines.append("Skipped (earnings within 3 days): " + ", ".join(blocked))
    notify("\n".join(lines))
    log("run", setups=len(res["setups"]), orders=len(orders), events=len(ev))

# =============================================================================================
# INTRADAY
# =============================================================================================
def session_bars(x):
    return x[(x.index.time >= dt.time(9, 30)) & (x.index.time < dt.time(16, 0))]


def or_bars(bars):
    """Bars that make up the opening range (first OR_MINUTES)."""
    n = max(1, cfg("or_minutes") // 5)
    return bars.iloc[:n], bars.iloc[n:]


def fmt_signal(sig):
    em = "🟢 BUY" if sig["side"] == "long" else "🔻 SHORT"
    lines = [f"{em} {sig['symbol']} — {sig['setup']}  ({sig['time']} NY)",
             f"Entry: {f2(sig['entry'])} ({sig['entry_note']}); last {f2(sig['last'])}" + (" ⚠️ LATE: already extended, don't chase" if sig.get("late") else ""),
             f"Stop loss: {f2(sig['sl'])} ({sig['sl_note']}) — {abs(sig['entry'] - sig['sl']) / sig['entry']:.1%} away, {sig['stop_adr']:.2f} x ADR"]
    if sig["side"] == "long":
        lines += [f"TP1: day 3–5 first strength (ref {f2(sig['tp1_ref'])} = +{CFG['tp1_ref_r']:.0f}R) -> sell 1/2, move stop to {f2(sig['entry'])}",
                  f"TP2: sell the rest on the first CLOSE below the {sig['trail_sma']}-day SMA (now {f2(sig['trail_now'])}); I'll warn at 15:45 NY"]
    else:
        lines += [f"TP1: {f2(sig['tp1'])} (10 SMA) -> cover 1/2, stop to entry", f"TP2: {f2(sig['tp2'])} (20 SMA) -> cover the rest"]
    lines += sig.get("notes", [])
    return "\n".join(lines)


def ep_candidates_from(bars_map, liquid, premarket):
    out = {}
    for s, x in bars_map.items():
        info = liquid.get(s)
        if not info or not len(x):
            continue
        if premarket:
            pm = x[x.index.time < dt.time(9, 30)]
            if not len(pm):
                continue
            px, vol = float(pm.Close.iloc[-1]), float(pm.Volume.sum())
        else:
            sb = session_bars(x)
            if not len(sb):
                continue
            px, vol = float(sb.Open.iloc[0]), float(sb.Volume.sum())
        gap = px / info["prev_close"] - 1
        if gap >= CFG["ep_gap_min"]:
            out[s] = {"symbol": s, "gap": round(gap, 4), "price": round(px, 2), "vol": vol,
                      "vol_ratio": round(vol / max(info["adv"], 1), 2), **info}
    return out


def grade_ep(c):
    fu = fundamentals(c["symbol"])
    c["fund"] = fu
    notes, ok, unknown = [], True, False
    g = CFG["ep_growth_min"]
    if fu["rev_yoy"] is None:
        unknown = True
    elif fu["rev_yoy"] < g:
        ok = False
    if fu["eps_yoy"] is None and not fu["eps_turn"]:
        unknown = True
    elif fu["eps_yoy"] is not None and fu["eps_yoy"] < g:
        ok = False
    if fu["surprise"] is not None and fu["surprise"] < CFG["ep_surprise_min"]:
        ok = False
    rep = fu.get("last_report")
    recent = bool(rep and (now_ny().date() - pd.Timestamp(rep).date()).days <= 3)
    if not recent:
        unknown = True
        notes.append("Catalyst is not a fresh earnings report (or unknown): check the news yourself.")
    rv = "n/a" if fu["rev_yoy"] is None else f"{fu['rev_yoy']:+.0%}"
    ep = "turned profitable" if fu["eps_turn"] else ("n/a" if fu["eps_yoy"] is None else f"{fu['eps_yoy']:+.0%}")
    sp = "n/a" if fu["surprise"] is None else f"{fu['surprise']:+.0f}%"
    notes.insert(0, f"Earnings: revenue YoY {rv}, EPS YoY {ep}, surprise {sp}" + (f" (reported {rep})" if rep else ""))
    if c.get("ret126") is not None and c["ret126"] <= CFG["ep_flat_base_max"]:
        notes.append(f"Bonus: flat before the gap (6-month change {c['ret126']:+.0%}).")
    elif c.get("ret126") is not None:
        notes.append(f"Already up {c['ret126']:+.0%} in 6 months before the gap (fails more often).")
    c["grade"] = "REJECT" if not ok else ("UNVERIFIED" if unknown else "A")
    c["notes"] = notes
    return c


def cmd_premarket(a):
    ny = now_ny()
    if not a.force and not (dt.time(8, 0) <= ny.time() < dt.time(9, 30)):
        print("premarket: outside 08:00-09:29 New York"); return
    liquid = load_json(F["liquid"], {}).get("stocks", {})
    if not liquid:
        print("premarket: no liquid list yet (run `run` after a close first)"); return
    bars = download_intraday(list(liquid), prepost=True)
    cands = ep_candidates_from(bars, liquid, premarket=True)
    st = load_state(); today = str(ny.date())
    ep = load_json(F["ep"], {})
    if ep.get("date") != today:
        ep = {"date": today, "cands": {}, "open_scan": False}
    new = [s for s in cands if s not in ep["cands"]]
    for s in new:
        ep["cands"][s] = grade_ep(cands[s])
    for s in cands:
        ep["cands"][s].update({k: cands[s][k] for k in ("gap", "price", "vol", "vol_ratio")})
    save_json(F["ep"], ep)
    if new:
        lines = ["🌅 Pre-market EP watch (gap ≥ 10%)"]
        for s in sorted(new, key=lambda s: -cands[s]["gap"]):
            c = ep["cands"][s]
            lines.append(f"• {s} {c['gap']:+.1%} at {f2(c['price'])}, pre-mkt vol {c['vol_ratio']:.2f}x ADV — {c['grade']}")
            lines += ["   " + n for n in c["notes"][:2]]
        lines.append("Trigger after the open: price above the 5-min opening-range high. Stop = low of the day.")
        notify("\n".join(lines))
    else:
        print(json.dumps({"premarket_gappers": len(cands), "new": 0}))


def cmd_live(a):
    if os.path.exists(F["halt"]):
        print("HALTED"); return
    ny = now_ny(); today = str(ny.date())
    orm = cfg("or_minutes")
    t_or = (dt.datetime.combine(ny.date(), dt.time(9, 30)) + dt.timedelta(minutes=orm)).time()
    if not a.force and (not (t_or <= ny.time() < dt.time(16, 0)) or ny.weekday() >= 5):
        print("live: market not open / opening range not complete"); return
    watch = load_json(F["watch"], {}); liquid = load_json(F["liquid"], {}).get("stocks", {})
    mk = watch.get("market") or {"state": "UNKNOWN", "risk_mult": 0.5, "breakouts": True, "text": "unknown"}
    st = load_state(); fired = st["fired"].setdefault(today, [])
    st["fired"] = {k: v for k, v in st["fired"].items() if k >= str((ny - dt.timedelta(days=10)).date())}
    ep = load_json(F["ep"], {})
    if ep.get("date") != today:
        ep = {"date": today, "cands": {}, "open_scan": False}
    # full-market EP scan once, ~20 minutes after the open (volume test needs it)
    if liquid and not ep.get("open_scan") and ny.time() >= dt.time(9, 50):
        bars_all = download_intraday(list(liquid))
        for s, c in ep_candidates_from(bars_all, liquid, premarket=False).items():
            if s not in ep["cands"]:
                ep["cands"][s] = grade_ep(c)
        ep["open_scan"] = True
    setups = [x for x in watch.get("setups", []) if not x.get("earnings_block")]
    para = watch.get("parabolic", []) if cfg("parabolic_short") == "on" else []
    syms = sorted({x["symbol"] for x in setups} | set(ep["cands"]) | {p["symbol"] for p in para} | {p["symbol"] for p in st["open"]})
    bars = download_intraday(syms)
    msgs, sigs = [], []
    tstr = ny.strftime("%H:%M")

    def trig_long(x, level):
        """First bar after the OR whose high crosses level; LOD up to and including it."""
        sb = session_bars(x)
        orb, rest = or_bars(sb)
        if not len(orb) or not len(rest):
            return None
        orh = float(orb.High.max())
        lvl = max(orh, level or 0)
        hit = rest[rest.High > lvl + 1e-9]
        if not len(hit):
            return None
        upto = sb[sb.index <= hit.index[0]]
        return {"orh": orh, "entry": round(lvl + 0.01, 2), "lod": float(upto.Low.min()), "last": float(sb.Close.iloc[-1]),
                "vol": float(sb.Volume.sum()), "vol20": float(sb[sb.index < sb.index[0] + pd.Timedelta(minutes=20)].Volume.sum())}

    # breakouts
    for x in setups:
        s = x["symbol"]
        if s + ":BO" in fired or s not in bars:
            continue
        tr = trig_long(bars[s], x["pivot"])
        if not tr:
            continue
        fired.append(s + ":BO")
        if not mk.get("breakouts", True):
            msgs.append(f"⛔ {s} broke out above {f2(tr['entry'])}, but the Nasdaq filter is RED: no breakout buys."); continue
        sl = round(tr["lod"] - 0.01, 2); adr_usd = x["adr"] / 100 * tr["entry"]
        stop_adr = (tr["entry"] - sl) / adr_usd
        if stop_adr > CFG["bo_stop_adr_max"]:
            msgs.append(f"⏭ {s} triggered at {f2(tr['entry'])} but the day's low {f2(sl)} is {stop_adr:.2f} x ADR away (> 1): skipped."); continue
        n = x["trail_sma"]
        sig = {"symbol": s, "setup": "Breakout", "side": "long", "date": today, "time": tstr,
               "entry": tr["entry"], "entry_note": f"above {orm}-min OR high {f2(tr['orh'])} & pivot {f2(x['pivot'])}",
               "sl": sl, "sl_note": "low of the day", "stop_adr": stop_adr, "last": tr["last"],
               "late": tr["last"] > tr["entry"] + CFG["late_adr"] * adr_usd,
               "tp1_ref": round(tr["entry"] + CFG["tp1_ref_r"] * (tr["entry"] - sl), 2), "trail_sma": n,
               "trail_now": x[f"sma{n}"], "size": sizing(tr["entry"], sl, mk.get("risk_mult", 1.0)),
               "notes": [f"Base {x['base_days']}d after +{x['prior_move']:.0%}; ADR {x['adr']:.1f}%. Market {mk['state']}."]}
        sigs.append(sig)
    # episodic pivots
    for s, c in ep["cands"].items():
        if s + ":EP" in fired or s not in bars or c.get("grade") == "REJECT":
            continue
        tr = trig_long(bars[s], None)
        if not tr:
            continue
        info = liquid.get(s, c); adv = max(info.get("adv", 1), 1)
        vr = tr["vol"] / adv
        if vr < CFG["ep_vol_min"]:
            continue                                      # volume not there yet; re-check next run
        fired.append(s + ":EP")
        sl = round(tr["lod"] - 0.01, 2); adr_usd = info.get("adr", 5) / 100 * tr["entry"]
        stop_adr = (tr["entry"] - sl) / adr_usd
        if stop_adr > CFG["ep_stop_adr_max"]:
            msgs.append(f"⏭ EP {s} triggered at {f2(tr['entry'])} but the stop is {stop_adr:.2f} x ADR (> 1.5): skipped."); continue
        mult = mk.get("risk_mult", 1.0) * (0.5 if c["grade"] == "UNVERIFIED" else 1.0)
        v20 = tr["vol20"] / adv
        notes = [f"Gap {c['gap']:+.1%}; volume so far {vr:.2f}x ADV (first 20 min {v20:.2f}x" + (", STRONG)" if v20 >= CFG["ep_vol_strong"] else ")")] + c["notes"]
        if c["grade"] == "UNVERIFIED":
            notes.append("⚠️ Catalyst/fundamentals not verified: confirm the news before buying.")
        notes.append(f"Optional add: above the 60-min high. Market {mk['state']}.")
        trail = 10 if c["gap"] >= 0.2 else 20
        sig = {"symbol": s, "setup": "Episodic Pivot (EP)", "side": "long", "date": today, "time": tstr,
               "entry": tr["entry"], "entry_note": f"above {orm}-min OR high", "sl": sl, "sl_note": "low of the day",
               "stop_adr": stop_adr, "last": tr["last"], "late": tr["last"] > tr["entry"] + CFG["late_adr"] * adr_usd,
               "tp1_ref": round(tr["entry"] + CFG["tp1_ref_r"] * (tr["entry"] - sl), 2), "trail_sma": trail,
               "trail_now": info.get(f"sma{trail}", float("nan")), "size": sizing(tr["entry"], sl, mult), "notes": notes}
        sigs.append(sig)
    # parabolic shorts
    for p in para:
        s = p["symbol"]
        if s + ":PS" in fired or s not in bars:
            continue
        sb = session_bars(bars[s]); orb, rest = or_bars(sb)
        if not len(orb) or not len(rest):
            continue
        orl = float(orb.Low.min()); hit = rest[rest.Low < orl - 1e-9]
        if not len(hit):
            continue
        fired.append(s + ":PS")
        upto = sb[sb.index <= hit.index[0]]
        entry, sl = round(orl - 0.01, 2), round(float(upto.High.max()) + 0.01, 2)
        if p["sma10"] >= entry:
            continue
        adr_usd = p["adr"] / 100 * entry
        sigs.append({"symbol": s, "setup": "Parabolic Short (high risk)", "side": "short", "date": today, "time": tstr,
                     "entry": entry, "entry_note": f"below {orm}-min OR low", "sl": sl, "sl_note": "high of the day",
                     "stop_adr": (sl - entry) / adr_usd, "last": float(sb.Close.iloc[-1]), "tp1": p["sma10"], "tp2": p["sma20"],
                     "size": sizing(entry, sl, 1.0), "notes": ["Needs borrow. Qullamaggie: his biggest yearly losses come from shorts."]})
    # register signals in the paper book
    for sig in sigs:
        if open_slots(st) > 0 and not any(p["symbol"] == sig["symbol"] for p in st["open"]):
            add_position(st, sig)
        else:
            sig["notes"].append(f"Paper book full ({cfg('max_positions')} positions): not paper-traded.")
        append_csv(F["signals"], {k: sig.get(k) for k in ("date", "time", "symbol", "setup", "side", "entry", "sl",
                                                          "tp1_ref", "tp1", "tp2", "trail_sma", "stop_adr")} |
                   {"shares": (sig.get("size") or {}).get("shares")})
        msgs.insert(0, fmt_signal(sig))
    # stop hits on open positions (intraday)
    for pos in list(st["open"]):
        x = bars.get(pos["symbol"])
        if x is None or pos["date"] == today:
            continue
        sb = session_bars(x)
        if not len(sb) or pos["symbol"] + ":STOP" in fired:
            continue
        if (pos.get("side", "long") == "long" and sb.Low.min() < pos["sl"]) or (pos.get("side") == "short" and sb.High.max() > pos["sl"]):
            fired.append(pos["symbol"] + ":STOP")
            msgs.append(f"🔴 STOP HIT {pos['symbol']}: traded through {f2(pos['sl'])} (last {f2(float(sb.Close.iloc[-1]))}). "
                        f"Exit if your stop order did not fill. The book closes it after the close.")
    save_json(F["ep"], ep); save_json(F["state"], st)
    if msgs:
        notify("\n\n".join(msgs))
    else:
        print(json.dumps({"live": tstr, "watching": len(setups), "ep_cands": len(ep["cands"]), "signals": 0}))


def cmd_preclose(a):
    ny = now_ny()
    if not a.force and not (dt.time(15, 40) <= ny.time() < dt.time(15, 56)):
        print("preclose: outside 15:40-15:55 New York"); return
    st = load_state(); today = str(ny.date())
    if st["done"].get("preclose") == today and not a.force:
        print("preclose: already sent today"); return
    longs = [p for p in st["open"] if p.get("side", "long") == "long"]
    if not longs:
        print("preclose: no open longs"); st["done"]["preclose"] = today; save_json(F["state"], st); return
    frames = load_daily([p["symbol"] for p in longs], fresh=False)
    bars = download_intraday([p["symbol"] for p in longs])
    warn = []
    for p in longs:
        d, x = frames.get(p["symbol"]), bars.get(p["symbol"])
        if d is None or x is None or not len(session_bars(x)):
            continue
        n = p["trail_sma"]; last = float(session_bars(x).Close.iloc[-1])
        hist = d[d.index < pd.Timestamp(ny.date())].Close.values
        days = int((d.index > pd.Timestamp(p["date"])).sum()) + 1
        if len(hist) < n - 1 or not (p["partial"] or days > CFG["partial_day_max"]):
            continue
        m = (hist[-(n - 1):].sum() + last) / n
        if last < m:
            warn.append(f"⚠️ {p['symbol']} at {f2(last)} is set to CLOSE below its {n}-day SMA ({f2(m)}): SELL the rest before the close.")
    st["done"]["preclose"] = today; save_json(F["state"], st)
    if warn:
        notify("🕒 Pre-close check (15:45 NY)\n" + "\n".join(warn))
    else:
        print("preclose: all positions above their trail SMA")

# =============================================================================================
# DAEMON (autonomous scheduler)
# =============================================================================================
def cmd_daemon(a):
    print(f"daemon started; home {HOME}. Ctrl+C to stop.")
    notify("🤖 Qullamaggie signal engine started.")
    st_last = {}
    class A:  # namespace for sub-commands
        force = False; cached = False
    while True:
        try:
            ny = now_ny(); d = str(ny.date()); t = ny.time(); wk = ny.weekday() < 5
            def once(key, fn):
                if st_last.get(key) != d:
                    st_last[key] = d; fn(A)
            if wk and dt.time(16, 20) <= t < dt.time(23, 0):
                once("run", cmd_run)
                if ny.weekday() == 4:
                    once("weekly", cmd_weekly)
        except KeyboardInterrupt:
            raise
        except Exception as e:
            log("daemon_error", error=str(e), tb=traceback.format_exc())
            if time.time() - st_last.get("err_t", 0) > 3600:       # at most one error message per hour
                st_last["err_t"] = time.time()
                notify(f"⚠️ Qullamaggie engine error: {e}")
        time.sleep(30)

# =============================================================================================
# OTHER COMMANDS
# =============================================================================================
def cmd_status(a):
    st = load_state()
    print(json.dumps({"open": st["open"], "closed": len(st["closed"]),
                      "total_r": round(sum(c["r"] for c in st["closed"]), 2)}, indent=1, default=str))


def cmd_report(a):
    s = load_json(F["summary"], {}); st = load_state(); cl = st["closed"]
    w = [c for c in cl if c["r"] > 0]
    print(json.dumps({"last_run": s.get("candle"), "market": s.get("market"), "setups": len(s.get("setups", [])),
                      "open": len(st["open"]), "closed": len(cl), "win_rate": round(len(w) / len(cl), 3) if cl else None,
                      "avg_r": round(np.mean([c["r"] for c in cl]), 2) if cl else None,
                      "pnl_usd": round(sum(c["pnl_usd"] or 0 for c in cl), 2)}, indent=1, default=str))


def paper_stats(trades):
    if not trades:
        return "no closed trades"
    r = [t["r"] for t in trades]; w = [x for x in r if x > 0]
    usd = sum(t.get("pnl_usd") or 0 for t in trades)
    return (f"{len(r)} trades, win rate {len(w) / len(r):.0%}, avg {np.mean(r):+.2f}R, total {sum(r):+.2f}R, "
            f"P&L ${usd:+,.0f} ({usd / account():+.2%} of the ${account():,.0f} paper account)")


def cmd_weekly(a):
    st = load_state(); cutoff = str((now_ny() - dt.timedelta(days=7)).date())
    wk = [t for t in st["closed"] if t["exit_date"] > cutoff]
    lines = [f"📅 Weekly paper-trading report (to {now_ny().date()})", f"This week: {paper_stats(wk)}",
             f"All time: {paper_stats(st['closed'])}"]
    for t in wk:
        lines.append(f"• {t['symbol']} {t['setup']}: {t['entry']} -> {t['exit']} ({t['reason']}) {t['r']:+.2f}R")
    lines.append(f"Open ({len(st['open'])}): " + (", ".join(f"{p['symbol']} entry {f2(p['entry'])} SL {f2(p['sl'])}"
                                                         for p in st["open"]) or "none"))
    lines.append("Reminder: the doc's win rate is 25-35%; a few big winners pay for many small losses.")
    notify("\n".join(lines))


def cmd_add(a):
    st = load_state()
    sz = sizing(a.entry, a.sl) if a.shares is None else {"shares": a.shares}
    add_position(st, {"symbol": a.symbol.upper(), "setup": a.setup, "side": "long", "entry": a.entry, "sl": a.sl,
                      "trail_sma": a.trail, "tp1_ref": round(a.entry + 2 * (a.entry - a.sl), 2),
                      "date": a.date or str(now_ny().date()), "size": sz})
    save_json(F["state"], st); print(f"added {a.symbol.upper()}")


def cmd_drop(a):
    st = load_state(); n = len(st["open"])
    st["open"] = [p for p in st["open"] if p["symbol"] != a.symbol.upper()]
    save_json(F["state"], st); print(f"dropped {n - len(st['open'])}")


def cmd_check(a):
    out = {"home": HOME, "paper_equity": account(), "risk_pct": cfg("risk_pct"), "max_positions": cfg("max_positions"),
           "parabolic_short": cfg("parabolic_short"),
           "telegram": bool(env("TELEGRAM_BOT_TOKEN") and env("TELEGRAM_CHAT_ID")), "webhook": bool(env("ALERT_WEBHOOK"))}
    try:
        f = download_daily([CFG["index"], "AAPL"])
        out["daily_data"] = {s: str(d.index[-1].date()) for s, d in f.items()}
        out["market"] = market_state(f.get(CFG["index"]))["text"]
    except Exception as e:
        out["data_error"] = str(e)
    print(json.dumps(out, indent=1, default=str))


def cmd_notify_test(a):
    s = notify("✅ Qullamaggie signal engine: test message. Signals will arrive here.")
    print("pushed to: " + (", ".join(s) or "nothing (no Telegram/webhook set)"))


def cmd_universe(a):
    u = build_universe(refresh=a.refresh); print(json.dumps({"stocks": len(u["stocks"]), "built": u["built"]}))


def main():
    p = argparse.ArgumentParser(description="Qullamaggie Trading System signal engine")
    sp = p.add_subparsers(dest="cmd", required=True)
    for name in ("check", "notify-test", "run", "status", "report", "daemon", "weekly"):
        sp.add_parser(name)
    q = sp.add_parser("scan"); q.add_argument("--cached", action="store_true")
    q = sp.add_parser("universe"); q.add_argument("--refresh", action="store_true")
    for name in ("premarket", "live", "preclose"):
        q = sp.add_parser(name); q.add_argument("--force", action="store_true")
    q = sp.add_parser("add"); q.add_argument("symbol"); q.add_argument("entry", type=float); q.add_argument("sl", type=float)
    q.add_argument("--setup", default="Manual"); q.add_argument("--shares", type=int); q.add_argument("--trail", type=int, default=10)
    q.add_argument("--date")
    q = sp.add_parser("drop"); q.add_argument("symbol")
    a = p.parse_args()
    fn = {"check": cmd_check, "notify-test": cmd_notify_test, "run": cmd_run, "scan": cmd_scan, "status": cmd_status,
          "report": cmd_report, "daemon": cmd_daemon, "universe": cmd_universe, "premarket": cmd_premarket,
          "live": cmd_live, "preclose": cmd_preclose, "weekly": cmd_weekly, "add": cmd_add, "drop": cmd_drop}[a.cmd]
    try:
        fn(a)
    except Exception as e:
        log("error", cmd=a.cmd, error=str(e), tb=traceback.format_exc())
        if a.cmd in ("run", "live", "premarket", "preclose"):
            notify(f"⚠️ Qullamaggie `{a.cmd}` failed: {e}")
        raise


if __name__ == "__main__":
    main()
