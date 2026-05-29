# =============================================================================
# analysis/sector_overview.py — CLI sector ranking + subsector picker
# =============================================================================

from __future__ import annotations
import json
import sys
import os
from datetime import datetime, timedelta

import anthropic

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config
from data.fmp_client import FMPClient

SECTOR_ETFS: list[dict] = [
    {"sector": "Technology",              "etf": "XLK"},
    {"sector": "Health Care",             "etf": "XLV"},
    {"sector": "Financials",              "etf": "XLF"},
    {"sector": "Consumer Discretionary",  "etf": "XLY"},
    {"sector": "Industrials",             "etf": "XLI"},
    {"sector": "Communication Services",  "etf": "XLC"},
    {"sector": "Consumer Staples",        "etf": "XLP"},
    {"sector": "Energy",                  "etf": "XLE"},
    {"sector": "Utilities",               "etf": "XLU"},
    {"sector": "Real Estate",             "etf": "XLRE"},
    {"sector": "Materials",               "etf": "XLB"},
]


def _price_near(prices: list[dict], target: datetime, tolerance_days: int = 45) -> float | None:
    target_str = target.strftime("%Y-%m-%d")
    for row in prices:
        if row.get("date", "") <= target_str:
            return float(row["close"])
    if prices:
        oldest_str = prices[-1].get("date", "")
        if oldest_str:
            oldest_dt = datetime.strptime(oldest_str, "%Y-%m-%d")
            if abs((oldest_dt - target).days) <= tolerance_days:
                return float(prices[-1]["close"])
    return None


def _compute_returns(prices: list[dict]) -> dict[str, float | None]:
    if not prices:
        return {"5y": None, "3y": None, "1y": None, "ytd": None}
    now = datetime.today()
    latest = float(prices[0]["close"])

    def _ret(years: float | None = None, ytd: bool = False) -> float | None:
        anchor = datetime(now.year, 1, 1) if ytd else now - timedelta(days=int(years * 365.25))
        old = _price_near(prices, anchor)
        if old is None or old == 0:
            return None
        return (latest / old - 1) * 100

    return {
        "5y":  _ret(5),
        "3y":  _ret(3),
        "1y":  _ret(1),
        "ytd": _ret(ytd=True),
    }


def load_sector_returns() -> list[dict]:
    """Fetch SPDR ETF returns from FMP and rank sectors by 5Y return."""
    fmp = FMPClient()
    rows = []
    print("[Sectors] Loading sector returns from FMP...")
    for item in SECTOR_ETFS:
        prices = fmp.historical_prices(item["etf"])
        rets = _compute_returns(prices)
        rows.append({**item, **rets})

    def _sort_key(r: dict) -> tuple:
        for k in ("5y", "3y", "1y"):
            if r[k] is not None:
                return (0, -r[k])
        return (1, 0)

    rows.sort(key=_sort_key)
    return rows


def print_sector_ranking(rows: list[dict]) -> str | None:
    """
    Print a ranked sector table to the console.
    Prompts the user to pick a sector by number.
    Returns the sector name, or None if the user skips.
    """
    def _fmt(v: float | None) -> str:
        if v is None:
            return "   —  "
        sign = "+" if v >= 0 else ""
        return f"{sign}{v:6.1f}%"

    medals = ["1st", "2nd", "3rd"]
    print()
    print("=" * 70)
    print("  SECTOR PERFORMANCE — 5-Year Return Ranking (SPDR ETFs)")
    print("=" * 70)
    print(f"  {'#':<4} {'Sector':<26} {'ETF':<6} {'5Y':>8} {'3Y':>8} {'1Y':>8} {'YTD':>8}")
    print("-" * 70)
    for i, row in enumerate(rows):
        rank = medals[i] if i < 3 else f"#{i+1} "
        print(
            f"  {rank:<4} {row['sector']:<26} {row['etf']:<6}"
            f" {_fmt(row['5y'])} {_fmt(row['3y'])} {_fmt(row['1y'])} {_fmt(row['ytd'])}"
        )
    print("-" * 70)
    print()

    try:
        raw = input("  Pick a sector number to explore (or press Enter to skip): ").strip()
    except (EOFError, KeyboardInterrupt):
        return None

    if not raw:
        return None

    try:
        idx = int(raw) - 1
        if 0 <= idx < len(rows):
            return rows[idx]["sector"]
    except ValueError:
        # Allow typing a sector name directly
        for row in rows:
            if raw.lower() in row["sector"].lower():
                return row["sector"]

    print(f"  [!] '{raw}' not recognized — skipping sector picker.")
    return None


def fetch_subsectors(sector: str) -> list[dict]:
    """Ask Claude Haiku for the top 8 highest-growth subsectors within sector."""
    if not config.ANTHROPIC_API_KEY:
        return []

    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    prompt = (
        f"List the 8 highest-growth subsectors or investment themes within the '{sector}' "
        f"GICS sector as of {datetime.today().strftime('%B %Y')}.\n\n"
        "Rank them by recent growth momentum and near-term outlook.\n"
        "For each subsector provide:\n"
        "  - name: short readable name (3–5 words max)\n"
        "  - why: one sentence — why it's growing fast right now\n"
        "  - growth: qualitative tag — one of: 'Explosive', 'High', 'Moderate'\n\n"
        "Respond with ONLY valid JSON — an array of 8 objects with keys: name, why, growth.\n"
        "No markdown fences, no extra text."
    )

    try:
        resp = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=600,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = resp.content[0].text.strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        return json.loads(raw.strip())
    except Exception as e:
        print(f"[Sectors] Subsector fetch failed: {e}")
        return []


def print_subsectors(sector: str, subsectors: list[dict]) -> str | None:
    """
    Print top subsectors and prompt user to pick one.
    Returns subsector name, or None to research the full broad sector.
    """
    if not subsectors:
        return None

    print()
    print(f"  TOP SUBSECTORS IN {sector.upper()}")
    print("-" * 60)
    for i, sub in enumerate(subsectors, 1):
        growth_tag = sub.get("growth", "")
        name = sub.get("name", "")
        why = sub.get("why", "")
        tag_str = f"[{growth_tag}]" if growth_tag else ""
        print(f"  {i:>2}. {name:<30} {tag_str}")
        print(f"        {why}")
    print("-" * 60)
    print(f"  0.  Research the full '{sector}' sector (no subsector drill-down)")
    print()

    try:
        raw = input("  Pick a subsector number (or press Enter for full sector): ").strip()
    except (EOFError, KeyboardInterrupt):
        return None

    if not raw or raw == "0":
        return None

    try:
        idx = int(raw) - 1
        if 0 <= idx < len(subsectors):
            return subsectors[idx]["name"]
    except ValueError:
        for sub in subsectors:
            if raw.lower() in sub.get("name", "").lower():
                return sub["name"]

    return None
