# =============================================================================
# data/edgar_client.py — SEC EDGAR client (free, no API key)
# =============================================================================

import os
import sys
import re

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config
from data import cache


class EDGARClient:
    """
    Pulls filings directly from the SEC's free EDGAR API.
    Reference: https://www.sec.gov/developers
    """

    COMPANY_SEARCH = "https://efts.sec.gov/LATEST/search-index"
    SUBMISSIONS    = "https://data.sec.gov/submissions/CIK{cik}.json"
    FILING_BASE    = "https://www.sec.gov/Archives/edgar/full-index/"
    HEADERS        = config.SEC_HEADERS

    # ── CIK Lookup ────────────────────────────────────────────────────────────

    def get_cik(self, ticker: str) -> str | None:
        """Resolve ticker → zero-padded 10-digit CIK string."""
        cache_key = f"edgar:cik:{ticker}"
        cached = cache.get(cache_key)
        if cached:
            return cached

        try:
            # Use the SEC company tickers JSON (updated daily)
            r = requests.get(
                "https://www.sec.gov/files/company_tickers.json",
                headers=self.HEADERS,
                timeout=15,
            )
            r.raise_for_status()
            data = r.json()
            for entry in data.values():
                if entry["ticker"].upper() == ticker.upper():
                    cik = str(entry["cik_str"]).zfill(10)
                    cache.set(cache_key, cik, ttl_seconds=3600 * 48)
                    return cik
        except Exception as exc:
            print(f"[EDGAR] CIK lookup failed for {ticker}: {exc}")
        return None

    # ── Filings ───────────────────────────────────────────────────────────────

    def get_recent_filings(self, ticker: str, form_type: str = "8-K") -> list[dict]:
        """
        Return the N most recent filings of a given form type.
        form_type examples: "8-K", "10-K", "10-Q", "4" (insider trades)
        """
        cache_key = f"edgar:filings:{ticker}:{form_type}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        cik = self.get_cik(ticker)
        if not cik:
            return []

        try:
            url = self.SUBMISSIONS.format(cik=cik)
            r = requests.get(url, headers=self.HEADERS, timeout=15)
            r.raise_for_status()
            data = r.json()
        except Exception as exc:
            print(f"[EDGAR] Submissions fetch failed for {ticker}: {exc}")
            return []

        filings_data = data.get("filings", {}).get("recent", {})
        forms         = filings_data.get("form", [])
        dates         = filings_data.get("filingDate", [])
        descriptions  = filings_data.get("primaryDocument", [])
        accessions    = filings_data.get("accessionNumber", [])
        primary_docs  = filings_data.get("primaryDocument", [])

        results = []
        for i, form in enumerate(forms):
            if form == form_type:
                acc_clean = accessions[i].replace("-", "")
                doc_url = (
                    f"https://www.sec.gov/Archives/edgar/data/"
                    f"{int(cik)}/{acc_clean}/{primary_docs[i]}"
                )
                results.append({
                    "form":       form,
                    "date":       dates[i] if i < len(dates) else "",
                    "accession":  accessions[i] if i < len(accessions) else "",
                    "document":   descriptions[i] if i < len(descriptions) else "",
                    "url":        doc_url,
                })
            if len(results) >= config.SEC_FILING_LIMIT:
                break

        cache.set(cache_key, results, ttl_seconds=3600 * 12)
        print(f"[EDGAR] {len(results)} {form_type} filings found for {ticker}")
        return results

    def get_insider_trades(self, ticker: str) -> list[dict]:
        """Fetch Form 4 insider trade filings."""
        return self.get_recent_filings(ticker, form_type="4")

    def fetch_earnings_press_release(self, ticker: str) -> str:
        """
        Fetch the text of the most recent earnings press release (8-K Ex-99.01).
        Looks for htm files in the most recent 8-K accession that look like
        press releases (contain revenue/earnings keywords).
        Returns plain text (truncated), or empty string if not found.
        """
        cache_key = f"edgar:earnings_pr:{ticker}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        cik = self.get_cik(ticker)
        if not cik:
            return ""

        filings_8k = self.get_recent_filings(ticker, "8-K")
        if not filings_8k:
            return ""

        # Walk the most recent 8-Ks looking for an earnings release
        for filing in filings_8k[:3]:
            acc_clean = filing["accession"].replace("-", "")
            base_url  = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc_clean}/"
            try:
                # List all files in this accession
                r = requests.get(base_url, headers=self.HEADERS, timeout=10)
                r.raise_for_status()
                html = r.text
                # Find .htm files (excluding the primary 8-K document itself)
                candidates = re.findall(r'href="([^"]+\.htm)"', html, re.IGNORECASE)
                candidates = [
                    c.split("/")[-1] for c in candidates
                    if "ex99" in c.lower() or "press" in c.lower() or "earnings" in c.lower()
                ]
                for doc in candidates[:3]:
                    try:
                        doc_r = requests.get(base_url + doc, headers=self.HEADERS, timeout=15)
                        doc_r.raise_for_status()
                        text = re.sub(r"<[^>]+>", " ", doc_r.text)
                        text = re.sub(r"&[a-z#0-9]+;", " ", text)
                        text = re.sub(r"\s+", " ", text).strip()
                        # Only use if it looks like an earnings release
                        if any(kw in text.lower() for kw in ["revenue", "earnings per share", "diluted"]):
                            result = text[:6000]
                            cache.set(cache_key, result, ttl_seconds=3600 * 12)
                            return result
                    except Exception:
                        continue
            except Exception:
                continue

        cache.set(cache_key, "", ttl_seconds=3600 * 6)
        return ""

    def summary_for_report(self, ticker: str) -> dict:
        """Return a bundle of recent filings for the report."""
        filings = {
            "8-K":  self.get_recent_filings(ticker, "8-K"),
            "10-K": self.get_recent_filings(ticker, "10-K"),
            "10-Q": self.get_recent_filings(ticker, "10-Q"),
            "form4_insiders": self.get_insider_trades(ticker),
        }
        pr = self.fetch_earnings_press_release(ticker)
        if pr:
            filings["latest_earnings_pr"] = pr
        return filings
