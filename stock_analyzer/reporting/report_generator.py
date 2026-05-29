# =============================================================================
# reporting/report_generator.py — Orchestrator: runs full pipeline for a ticker
# =============================================================================

import os
import sys
import json
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config

from data.fmp_client      import FMPClient
from data                 import db
from data.reddit_scraper  import RedditScraper
from data.news_scraper    import NewsScraper
from data.edgar_client    import EDGARClient
from analysis.fundamental import FundamentalAnalyzer
from analysis.technical   import TechnicalAnalyzer
from analysis.sentiment_engine import SentimentEngine
from analysis.entry_signal import compute_entry_signal
from ai.claude_analyst    import ClaudeAnalyst
from reporting.pdf_generator import PDFGenerator


class ReportGenerator:
    """
    Full analysis pipeline for a single ticker.
    Returns a rich result dict and optionally writes a PDF.
    """

    def __init__(self, offline: bool = False):
        self.fmp        = FMPClient(offline=offline)
        self.reddit     = RedditScraper()
        self.news       = NewsScraper()
        self.edgar      = EDGARClient()
        self.fund_engine = FundamentalAnalyzer()
        self.tech_engine = TechnicalAnalyzer()
        self.sent_engine = SentimentEngine()
        self.claude      = ClaudeAnalyst()
        self.pdf_gen     = PDFGenerator()

    def run(self, ticker: str, save_pdf: bool = True, price_override: float = None) -> dict:
        """
        Run the full pipeline for a ticker.
        Returns a result dict with all analysis data + Claude narrative.
        """
        ticker = ticker.upper().strip()
        print(f"\n{'='*60}")
        print(f" Analysing {ticker}")
        print(f"{'='*60}")

        # ── 1. Fetch all data ─────────────────────────────────────────────────
        print(f"[1/6] Fetching FMP data...")
        fmp_data = self.fmp.fetch_all(ticker)

        print(f"[2/6] Fetching Reddit posts...")
        reddit_texts   = self.reddit.texts_for_sentiment(ticker)
        reddit_summary = self.reddit.top_posts_summary(ticker, limit=8)

        print(f"[3/6] Scraping news articles...")
        news_texts     = self.news.texts_for_sentiment(ticker)
        news_headlines = self.news.headlines(ticker)

        print(f"[4/6] Fetching SEC EDGAR filings...")
        sec_filings = self.edgar.summary_for_report(ticker)

        # FMP news texts for sentiment
        fmp_news_texts = [
            f"{item.get('title','')}. {item.get('text', item.get('image',''))}"
            for item in fmp_data.get("news", [])
            if item.get("title")
        ]

        # ── 2. Analyse ────────────────────────────────────────────────────────
        print(f"[5/6] Running analysis engines...")
        fundamental = self.fund_engine.analyze(fmp_data, price_override=price_override)
        technical   = self.tech_engine.analyze(fmp_data.get("prices", []))
        sentiment   = self.sent_engine.analyze_all_sources(
            news_texts, reddit_texts, fmp_news_texts
        )

        # ── 2b. Peer comparison ───────────────────────────────────────────────
        peers = fmp_data.get("peers", [])
        peer_comparison = []
        if peers:
            print(f"[5b] Fetching peer comparison data ({len(peers[:5])} peers)...")
            peer_comparison = self.fmp.peer_comparison(peers)

        # ── 3. Claude synthesis ───────────────────────────────────────────────
        print(f"[6/6] Generating Claude narrative...")
        analysis = self.claude.generate_full_analysis(
            ticker         = ticker,
            fundamental    = fundamental,
            technical      = technical,
            sentiment      = sentiment,
            news_headlines = news_headlines,
            reddit_summary = reddit_summary,
            sec_filings    = sec_filings,
            peer_comparison = peer_comparison,
        )

        # ── 3b. Entry signal (only for green verdicts) ────────────────────────
        verdict = analysis.get("verdict", "")
        entry_signal = None
        if verdict in ("Strong Buy", "Accumulate", "Hold"):
            entry_signal = compute_entry_signal(fundamental, technical)

        # ── 4. Bundle result ──────────────────────────────────────────────────
        result = {
            "ticker":          ticker,
            "generated_at":    datetime.now().isoformat(),
            "fundamental":     fundamental,
            "technical":       technical,
            "sentiment":       sentiment,
            "sec_filings":     sec_filings,
            "news_headlines":  news_headlines,
            "reddit_summary":  reddit_summary,
            "peer_comparison": peer_comparison,
            "analysis":        analysis,
            "entry_signal":    entry_signal,
        }

        # ── 5. Save PDF ───────────────────────────────────────────────────────
        if save_pdf:
            pdf_path = self.pdf_gen.generate(result)
            result["pdf_path"] = pdf_path
            print(f"\n Report saved: {pdf_path}")
            if db.is_available():
                try:
                    db.insert_report(
                        symbol=ticker,
                        company_name=fundamental.get("company_name", ""),
                        pdf_path=os.path.abspath(pdf_path),
                        verdict=analysis.get("verdict", ""),
                        generated_at=datetime.fromisoformat(result["generated_at"]),
                    )
                except Exception as exc:
                    print(f"[DB] Failed to save report metadata: {exc}")

        self._print_summary(result)
        return result

    def run_watchlist(self, tickers: list[str] = None, save_pdf: bool = True,
                      consolidated: bool = False) -> list[dict]:
        """Run the full pipeline for all tickers in the watchlist."""
        tickers = tickers or config.WATCHLIST
        results = []
        for ticker in tickers:
            try:
                results.append(self.run(ticker, save_pdf=save_pdf))
            except Exception as exc:
                print(f"[ERROR] {ticker} failed: {exc}")
            # Free MPS/GPU memory between tickers to prevent OOM crashes
            try:
                import torch, gc
                gc.collect()
                if hasattr(torch, "mps") and torch.backends.mps.is_available():
                    torch.mps.empty_cache()
            except Exception:
                pass

        if consolidated and results:
            print("\n[Consolidated] Building combined PDF...")
            path = self.pdf_gen.generate_consolidated(results)
            print(f"[Consolidated] Saved: {path}")
            for r in results:
                r["consolidated_pdf"] = path

        return results

    # ── Console Summary ───────────────────────────────────────────────────────

    def _print_summary(self, result: dict):
        f = result["fundamental"]
        t = result["technical"]
        s = result["sentiment"]
        a = result["analysis"]
        print(f"\n{'─'*50}")
        print(f"  {result['ticker']} — {f.get('company_name','')}")
        print(f"  Price:     ${f.get('current_price','N/A')}")
        print(f"  Verdict:   {a.get('verdict','N/A')}")
        print(f"  Trend:     {t.get('trend','N/A')}")
        print(f"  Sentiment: {s.get('composite_label','N/A')} ({s.get('composite_score',0):+.3f})")
        print(f"  Piotroski: {f.get('piotroski_score','N/A')}/9")
        if a.get("one_line"):
            print(f"  Summary:   {a['one_line']}")
        print(f"{'─'*50}\n")
