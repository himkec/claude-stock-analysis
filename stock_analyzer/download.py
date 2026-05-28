#!/usr/bin/env python3
# download.py — Snapshot all FMP data for given tickers to JSON + Postgres.
# Usage: python download.py AAPL NVDA MSFT

import sys
import os
import json
from datetime import date

sys.path.insert(0, os.path.dirname(__file__))

import config
from data.fmp_client import FMPClient
from data import db

SNAPSHOTS_DIR = os.path.join(os.path.dirname(__file__), "snapshots")

_STEPS = [
    ("profile",           lambda fmp, t: fmp.profile(t)),
    ("income",            lambda fmp, t: fmp.income_statement(t)),
    ("income_quarterly",  lambda fmp, t: fmp.quarterly_income_statement(t)),
    ("balance",           lambda fmp, t: fmp.balance_sheet(t)),
    ("cashflow",          lambda fmp, t: fmp.cash_flow(t)),
    ("ratios",            lambda fmp, t: fmp.ratios(t)),
    ("key_metrics",       lambda fmp, t: fmp.key_metrics(t)),
    ("prices",            lambda fmp, t: fmp.historical_prices(t)),
    ("news",              lambda fmp, t: fmp.news(t)),
    ("peers",             lambda fmp, t: fmp.peers(t)),
    ("insider_trading",   lambda fmp, t: fmp.insider_trading(t)),
    ("earnings_calendar", lambda fmp, t: fmp.earnings_calendar(t)),
    ("dcf",               lambda fmp, t: fmp.dcf(t)),
    ("dividends",         lambda fmp, t: fmp.dividends(t)),
]


def download_ticker(ticker: str, fmp: FMPClient, use_db: bool = True) -> str:
    print(f"[download] {ticker}: starting ({len(_STEPS)} endpoints)...")
    sys.stdout.flush()

    data = {}
    for i, (name, fn) in enumerate(_STEPS, 1):
        print(f"[download] {ticker}: [{i}/{len(_STEPS)}] {name}...")
        sys.stdout.flush()
        try:
            data[name] = fn(fmp, ticker)
        except Exception as exc:
            print(f"[download] {ticker}: {name} failed — {exc}")
            sys.stdout.flush()
            data[name] = None

    today = date.today()

    # ── Save JSON snapshot ────────────────────────────────────────────────────
    os.makedirs(SNAPSHOTS_DIR, exist_ok=True)
    path = os.path.join(SNAPSHOTS_DIR, f"{ticker}_{today.strftime('%Y%m%d')}.json")
    with open(path, "w") as fh:
        json.dump(data, fh)
    size_kb = round(os.path.getsize(path) / 1024, 1)
    print(f"[download] {ticker}: JSON saved {size_kb} KB → {path}")
    sys.stdout.flush()

    # ── Write to Postgres ─────────────────────────────────────────────────────
    if use_db:
        try:
            print(f"[download] {ticker}: writing to Postgres...")
            sys.stdout.flush()
            db.upsert_snapshot(ticker, today, data)
            db.upsert_prices(ticker, data.get("prices") or [])
            db.upsert_fundamentals(ticker, data)
            print(f"[download] {ticker}: Postgres write complete")
            sys.stdout.flush()
        except Exception as exc:
            print(f"[download] {ticker}: Postgres write failed — {exc}")
            sys.stdout.flush()

    return path


def main():
    tickers = [t.upper() for t in sys.argv[1:] if t.strip()]
    if not tickers:
        print("[download] No tickers provided. Usage: python download.py AAPL NVDA")
        sys.exit(1)

    # Set up schema once before downloading
    use_db = False
    if db.is_available():
        print("[download] Postgres is available — will write to DB")
        sys.stdout.flush()
        db.ensure_schema()
        use_db = True
    else:
        print("[download] Postgres not reachable — saving JSON only")
        sys.stdout.flush()

    fmp = FMPClient()
    for ticker in tickers:
        download_ticker(ticker, fmp, use_db=use_db)

    print(f"[download] Done — {len(tickers)} ticker(s) saved")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
