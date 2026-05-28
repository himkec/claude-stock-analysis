# =============================================================================
# data/fmp_client.py — Financial Modeling Prep API client (stable endpoints)
# =============================================================================

import glob
import json
import os
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config
from data import cache
from data import db as _db

SNAPSHOTS_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "snapshots")


class FMPClient:
    """Wrapper around the FMP stable REST API with caching.

    Pass offline=True to skip all API calls and serve entirely from the most
    recent JSON snapshot for each ticker (see download.py).  When offline=False
    (default), the snapshot is still used as a last-resort fallback if the API
    call fails (e.g. after the Starter plan expires).
    """

    def __init__(self, offline: bool = False):
        self.key     = config.FMP_API_KEY
        self.base    = config.FMP_BASE_URL
        self.offline = offline
        self._snapshots: dict = {}   # ticker -> loaded snapshot dict
        self._db_ok: bool | None = None  # None = not yet checked

    # ── Snapshot helpers ──────────────────────────────────────────────────────

    def _db_available(self) -> bool:
        if self._db_ok is None:
            self._db_ok = _db.is_available()
            if self._db_ok:
                print("[FMP] Postgres available — will use as fallback")
        return self._db_ok

    def _load_from_db(self, ticker: str) -> dict:
        """Try to load the latest snapshot from Postgres."""
        try:
            data = _db.get_latest_snapshot(ticker)
            if data:
                print(f"[FMP] Postgres snapshot loaded: {ticker}")
                return data
        except Exception:
            pass
        return {}

    def _load_from_json(self, ticker: str) -> dict:
        """Load and cache the most recent JSON snapshot for ticker."""
        if ticker in self._snapshots:
            return self._snapshots[ticker]
        pattern = os.path.join(SNAPSHOTS_DIR, f"{ticker}_*.json")
        files = sorted(glob.glob(pattern), reverse=True)
        if not files:
            self._snapshots[ticker] = {}
            return {}
        with open(files[0]) as f:
            data = json.load(f)
        self._snapshots[ticker] = data
        date_tag = os.path.basename(files[0]).split("_")[-1].replace(".json", "")
        print(f"[FMP] JSON snapshot loaded: {ticker} ({date_tag})")
        return data

    def _load_snapshot(self, ticker: str) -> dict:
        """Postgres first, JSON file as fallback."""
        if self._db_available():
            data = self._load_from_db(ticker)
            if data:
                return data
        return self._load_from_json(ticker)

    def _snap(self, ticker: str, key: str, default=None):
        """Return snapshot[key] for ticker, or default if not found."""
        return self._load_snapshot(ticker).get(key, default)

    # ── Internal ──────────────────────────────────────────────────────────────

    def _get(self, endpoint: str, params: dict = None, ttl: int = 3600 * 6):
        """Fetch from cache → API.  Returns None if offline (caller must use snapshot)."""
        if self.offline:
            return None

        params = params or {}
        cache_key = f"fmp:{endpoint}:{sorted(params.items())}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        params["apikey"] = self.key
        data = None
        try:
            r = requests.get(f"{self.base}/{endpoint}", params=params, timeout=15)
            r.raise_for_status()
            data = r.json()
        except Exception as exc:
            print(f"[FMP] ERROR {endpoint}: {exc}")
        finally:
            time.sleep(config.FMP_RATE_LIMIT_DELAY)

        if data is not None:
            cache.set(cache_key, data, ttl_seconds=ttl)
        return data   # None signals caller to fall back to snapshot

    def _warn_fallback(self, ticker: str, key: str):
        print(f"[FMP] API unavailable for {ticker}/{key} — using snapshot")

    # ── Public methods ────────────────────────────────────────────────────────

    def profile(self, ticker: str) -> dict:
        data = self._get("profile", {"symbol": ticker}, ttl=3600 * 24)
        if data:
            return data[0] if isinstance(data, list) and data else {}
        self._warn_fallback(ticker, "profile")
        return self._snap(ticker, "profile", {})

    def income_statement(self, ticker: str) -> list:
        data = self._get(
            "income-statement",
            {"symbol": ticker, "limit": config.FMP_STATEMENTS_LIMIT},
            ttl=3600 * 12,
        )
        if data is not None:
            return data
        self._warn_fallback(ticker, "income")
        return self._snap(ticker, "income", [])

    def balance_sheet(self, ticker: str) -> list:
        data = self._get(
            "balance-sheet-statement",
            {"symbol": ticker, "limit": config.FMP_STATEMENTS_LIMIT},
            ttl=3600 * 12,
        )
        if data is not None:
            return data
        self._warn_fallback(ticker, "balance")
        return self._snap(ticker, "balance", [])

    def cash_flow(self, ticker: str) -> list:
        data = self._get(
            "cash-flow-statement",
            {"symbol": ticker, "limit": config.FMP_STATEMENTS_LIMIT},
            ttl=3600 * 12,
        )
        if data is not None:
            return data
        self._warn_fallback(ticker, "cashflow")
        return self._snap(ticker, "cashflow", [])

    def ratios(self, ticker: str) -> list:
        data = self._get("ratios", {"symbol": ticker, "limit": 4}, ttl=3600 * 12)
        if data is not None:
            return data
        self._warn_fallback(ticker, "ratios")
        return self._snap(ticker, "ratios", [])

    def key_metrics(self, ticker: str) -> list:
        data = self._get("key-metrics", {"symbol": ticker, "limit": 4}, ttl=3600 * 12)
        if data is not None:
            return data
        self._warn_fallback(ticker, "key_metrics")
        return self._snap(ticker, "key_metrics", [])

    def historical_prices(self, ticker: str) -> list:
        """Returns list of daily OHLCV dicts, newest first."""
        data = self._get(
            "historical-price-eod/full",
            {"symbol": ticker, "timeseries": config.FMP_PRICE_DAYS},
            ttl=3600 * 4,
        )
        if data is not None:
            return data if isinstance(data, list) else []
        self._warn_fallback(ticker, "prices")
        return self._snap(ticker, "prices", [])

    def news(self, ticker: str) -> list:
        data = self._get(
            "news/stock",
            {"symbols": ticker, "limit": config.FMP_NEWS_LIMIT},
            ttl=3600 * 2,
        )
        if data is not None:
            return data
        self._warn_fallback(ticker, "news")
        return self._snap(ticker, "news", [])

    def peers(self, ticker: str) -> list:
        data = self._get("stock-peers", {"symbol": ticker}, ttl=3600 * 24)
        if data is not None:
            if isinstance(data, list):
                return [p["symbol"] for p in data if p.get("symbol")]
            return []
        self._warn_fallback(ticker, "peers")
        snap = self._snap(ticker, "peers", [])
        # snapshot already stores the processed list of symbols
        return snap if isinstance(snap, list) else []

    def analyst_estimates(self, ticker: str) -> list:
        # Not available on Starter plan in stable API
        return []

    def dividends(self, ticker: str) -> list:
        """Historical dividend payments, newest first."""
        data = self._get("dividends", {"symbol": ticker, "limit": 16}, ttl=3600 * 24)
        if data is not None:
            return data
        self._warn_fallback(ticker, "dividends")
        return self._snap(ticker, "dividends", [])

    def insider_trading(self, ticker: str) -> list:
        data = self._get(
            "insider-trading", {"symbol": ticker, "limit": 10}, ttl=3600 * 12
        )
        if data is not None:
            return data
        self._warn_fallback(ticker, "insider_trading")
        return self._snap(ticker, "insider_trading", [])

    def earnings_calendar(self, ticker: str) -> list:
        data = self._get(
            "earnings-calendar", {"symbol": ticker, "limit": 4}, ttl=3600 * 12
        )
        if data is not None:
            return data
        self._warn_fallback(ticker, "earnings_calendar")
        return self._snap(ticker, "earnings_calendar", [])

    def dcf(self, ticker: str) -> dict:
        """Live DCF value from FMP."""
        data = self._get("discounted-cash-flow", {"symbol": ticker}, ttl=3600 * 12)
        if data is not None:
            if isinstance(data, list) and data:
                return data[0]
            if isinstance(data, dict) and data.get("dcf"):
                return data
            return {}
        self._warn_fallback(ticker, "dcf")
        return self._snap(ticker, "dcf", {})

    def quarterly_income_statement(self, ticker: str) -> list:
        """Last 8 quarters — used for TTM EPS/revenue calculation."""
        data = self._get(
            "income-statement",
            {"symbol": ticker, "period": "quarter", "limit": 8},
            ttl=3600 * 12,
        )
        if data is not None:
            return data
        self._warn_fallback(ticker, "income_quarterly")
        return self._snap(ticker, "income_quarterly", [])

    def peer_comparison(self, peers: list, limit: int = 5) -> list:
        """Fetch ratios + profile for top N peers for a comparison table."""
        results = []
        for symbol in peers[:limit]:
            try:
                profile     = self.profile(symbol)
                ratios_data = self.ratios(symbol)
                r = ratios_data[0] if ratios_data else {}
                results.append({
                    "symbol":       symbol,
                    "company_name": profile.get("companyName", symbol),
                    "price":        profile.get("price"),
                    "market_cap":   profile.get("marketCap"),
                    "pe_ratio":     r.get("priceToEarningsRatio"),
                    "ps_ratio":     r.get("priceToSalesRatio"),
                    "pb_ratio":     r.get("priceToBookRatio"),
                    "gross_margin": r.get("grossProfitMargin"),
                    "net_margin":   r.get("netProfitMargin"),
                    "ev_ebitda":    r.get("enterpriseValueMultiple"),
                })
            except Exception as e:
                print(f"[FMP] Peer {symbol} data failed: {e}")
        return results

    def fetch_all(self, ticker: str) -> dict:
        """Fetch everything needed for a full analysis in one call."""
        source = "snapshot" if self.offline else "API"
        print(f"[FMP] Fetching data for {ticker} ({source})...")
        return {
            "profile":           self.profile(ticker),
            "income":            self.income_statement(ticker),
            "income_quarterly":  self.quarterly_income_statement(ticker),
            "balance":           self.balance_sheet(ticker),
            "cashflow":          self.cash_flow(ticker),
            "ratios":            self.ratios(ticker),
            "key_metrics":       self.key_metrics(ticker),
            "prices":            self.historical_prices(ticker),
            "news":              self.news(ticker),
            "peers":             self.peers(ticker),
            "analyst_estimates": self.analyst_estimates(ticker),
            "insider_trading":   self.insider_trading(ticker),
            "earnings_calendar": self.earnings_calendar(ticker),
            "dcf":               self.dcf(ticker),
            "dividends":         self.dividends(ticker),
        }
