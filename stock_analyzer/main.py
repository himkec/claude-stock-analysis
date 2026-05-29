#!/usr/bin/env python3
# =============================================================================
# main.py — CLI entry point for Stock Analyzer
# =============================================================================
# Usage:
#   python main.py                        # Analyse full watchlist
#   python main.py AAPL                   # Analyse single ticker
#   python main.py AAPL NVDA MSFT         # Analyse multiple tickers
#   python main.py --no-pdf AAPL          # Skip PDF, print to console only
#   python main.py --price 330 INTU       # Override current price (e.g. after-hours)
#   python main.py --clear-cache          # Delete SQLite cache before running
#   python main.py --consolidated         # Also produce a single combined PDF
#   python main.py --schedule             # Start the daily scheduler
# =============================================================================

import sys
import os
import argparse

# Ensure project root is on path
sys.path.insert(0, os.path.dirname(__file__))

import config
from reporting.report_generator import ReportGenerator


def parse_args():
    parser = argparse.ArgumentParser(
        description="Stock Analyzer — Fundamental + Technical + Sentiment + AI"
    )
    parser.add_argument(
        "tickers",
        nargs="*",
        help="Ticker symbols to analyse (e.g. AAPL NVDA). Defaults to WATCHLIST in config.py",
    )
    parser.add_argument(
        "--no-pdf",
        action="store_true",
        help="Skip PDF generation, print summary to console only",
    )
    parser.add_argument(
        "--price",
        type=float,
        default=None,
        help="Override the current price (e.g. after-hours price not yet in FMP)",
    )
    parser.add_argument(
        "--clear-cache",
        action="store_true",
        help="Delete the SQLite cache before running to force fresh data",
    )
    parser.add_argument(
        "--consolidated",
        action="store_true",
        help="Also produce a single combined PDF for all tickers",
    )
    parser.add_argument(
        "--schedule",
        action="store_true",
        help="Start the automated daily scheduler instead of a one-off run",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Skip FMP API entirely and use downloaded snapshots (see download.py)",
    )
    parser.add_argument(
        "--sector",
        nargs="?",
        const="",
        default=None,
        metavar="SECTOR",
        help="Run sector deep-dive. Omit value for interactive picker, or pass a name e.g. 'Semiconductors'",
    )
    return parser.parse_args()


def run_analysis(tickers, save_pdf=True, price_override=None, consolidated=False, offline=False):
    generator = ReportGenerator(offline=offline)

    if len(tickers) == 1:
        result = generator.run(tickers[0], save_pdf=save_pdf, price_override=price_override)
        if save_pdf and result.get("pdf_path"):
            print(f"\n PDF: {result['pdf_path']}")
    else:
        results = generator.run_watchlist(tickers, save_pdf=save_pdf, consolidated=consolidated)
        print(f"\n Completed {len(results)} analyses.")
        if save_pdf:
            for r in results:
                if r.get("pdf_path"):
                    print(f"  {r['ticker']}: {r['pdf_path']}")
        if consolidated and results and results[0].get("consolidated_pdf"):
            print(f"\n Consolidated PDF: {results[0]['consolidated_pdf']}")


def start_scheduler():
    from scheduler import start
    print("[Scheduler] Starting automated daily analysis scheduler...")
    print(f"[Scheduler] Watchlist: {config.WATCHLIST}")
    print(f"[Scheduler] Schedule: {config.SCHEDULE_DAY_OF_WEEK} at {config.SCHEDULE_HOUR:02d}:{config.SCHEDULE_MINUTE:02d}")
    print("[Scheduler] Press Ctrl+C to stop.\n")
    start()


def main():
    args = parse_args()

    if args.schedule:
        start_scheduler()
        return

    if args.sector is not None:
        from analysis.sector_runner import run_sector_deep_dive
        run_sector_deep_dive(args.sector)
        return

    tickers  = [t.upper() for t in args.tickers] if args.tickers else config.WATCHLIST
    save_pdf = not args.no_pdf

    if args.clear_cache:
        import sqlite3
        db = config.CACHE_DB
        if os.path.exists(db):
            os.remove(db)
            print(f" Cache cleared: {db}")

    print(f"\n Stock Analyzer")
    print(f" Tickers:  {', '.join(tickers)}")
    print(f" PDF:      {'Yes' if save_pdf else 'No'}")
    print(f" Consolidated: {'Yes' if args.consolidated else 'No'}")
    print(f" Mode:     {'OFFLINE (snapshot)' if args.offline else 'ONLINE (FMP API)'}")
    print(f" Model:    {config.CLAUDE_MODEL}")
    print(f" Reports → {os.path.abspath(config.REPORTS_DIR)}")
    if args.price:
        print(f" Price Override: ${args.price:.2f} (overrides FMP feed)\n")
    else:
        print()

    run_analysis(tickers, save_pdf=save_pdf, price_override=args.price,
                 consolidated=args.consolidated, offline=args.offline)


if __name__ == "__main__":
    main()
