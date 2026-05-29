# =============================================================================
# analysis/sector_runner.py — CLI entry point for sector deep-dive research
# =============================================================================
# Usage (via main.py):
#   python main.py --sector                  # show ranking, interactive picker
#   python main.py --sector "Semiconductors" # research named sector directly
# =============================================================================

from __future__ import annotations
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config
from analysis.sector_research import run_sector_research
from analysis.sector_overview import (
    load_sector_returns,
    print_sector_ranking,
    fetch_subsectors,
    print_subsectors,
)


def run_sector_deep_dive(sector_query: str = "") -> None:
    """
    Full CLI sector deep-dive flow.

    sector_query: pre-specified sector/subsector name, or "" to show
                  the interactive ranking + subsector picker first.
    """
    sector = sector_query.strip() if sector_query else ""

    # ── Step 1: sector picker (only when no name given) ───────────────────────
    if not sector:
        try:
            rows = load_sector_returns()
        except Exception as e:
            print(f"[Sector] Could not load sector returns: {e}")
            rows = []

        if rows:
            chosen = print_sector_ranking(rows)
            if chosen:
                sector = chosen
        else:
            try:
                sector = input("  Enter sector name to research: ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\n[Sector] Aborted.")
                return

    if not sector:
        print("[Sector] No sector selected — exiting.")
        return

    # ── Step 2: subsector drill-down ──────────────────────────────────────────
    print(f"\n[Sector] Fetching subsectors for '{sector}'...")
    subsectors = fetch_subsectors(sector)
    if subsectors:
        picked_subsector = print_subsectors(sector, subsectors)
        if picked_subsector:
            print(f"[Sector] Drilling into subsector: {picked_subsector}")
            research_target = picked_subsector
        else:
            research_target = sector
    else:
        research_target = sector

    # ── Step 3: stream research ───────────────────────────────────────────────
    print(f"\n[Sector] Researching: {research_target}")
    print("=" * 70)

    notes_parts: list[str] = []
    html_content: str | None = None
    stocks: list[dict] = []
    error: str | None = None

    for event in run_sector_research(research_target):
        etype = event.get("type")

        if etype == "text":
            chunk = event["content"]
            print(chunk, end="", flush=True)
            notes_parts.append(chunk)

        elif etype == "html":
            html_content = event["content"]

        elif etype == "stocks":
            stocks = event["content"]

        elif etype == "error":
            error = event["content"]
            print(f"\n[Sector] Error: {error}")

    print("\n" + "=" * 70)

    # ── Step 4: save HTML dashboard ───────────────────────────────────────────
    html_path: str | None = None
    if html_content:
        reports_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), config.REPORTS_DIR)
        os.makedirs(reports_dir, exist_ok=True)
        safe_name = research_target.lower().replace(" ", "_").replace("/", "-")
        timestamp  = datetime.now().strftime("%Y%m%d_%H%M%S")
        html_path  = os.path.join(reports_dir, f"sector_{safe_name}_{timestamp}.html")
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html_content)
        print(f"\n  Dashboard → {html_path}")
    else:
        print("\n  [!] No HTML dashboard was generated.")

    # ── Step 5: print extracted stocks ───────────────────────────────────────
    if stocks:
        print(f"\n  Stocks found across {len(set(s['layer'] for s in stocks))} layers:")
        print(f"  {'Ticker':<8} {'Name':<35} {'Layer'}")
        print(f"  {'-'*7} {'-'*34} {'-'*25}")
        for s in stocks:
            print(f"  {s['ticker']:<8} {s['name']:<35} {s.get('layer', '')}")
        print()

    # ── Step 6: cache to DB (best-effort) ────────────────────────────────────
    notes_md = "".join(notes_parts)
    _try_save_to_db(research_target, notes_md, html_content, stocks)

    # ── Step 7: offer follow-up stock analysis ────────────────────────────────
    if stocks:
        tickers = [s["ticker"] for s in stocks]
        print(f"  Tip: run full analysis on these stocks with:")
        print(f"    python main.py {' '.join(tickers[:6])}")
        if len(tickers) > 6:
            print(f"    (showing first 6 of {len(tickers)} tickers)")
    print()


def _try_save_to_db(
    sector: str,
    notes_md: str,
    html_content: str | None,
    stocks: list[dict],
) -> None:
    """Persist research to the sector_research table if Postgres is available."""
    try:
        from data import db
        if not db.is_available():
            return
        db.insert_sector_research(
            sector=sector,
            notes_md=notes_md,
            dashboard_html=html_content or "",
            stocks=stocks,
        )
        print("  [DB] Research cached to sector_research table.")
    except Exception as e:
        print(f"  [DB] Could not save sector research: {e}")
