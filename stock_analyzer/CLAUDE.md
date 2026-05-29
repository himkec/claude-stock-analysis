# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the analyzer

```bash
# Analyse full watchlist (from config.WATCHLIST)
python main.py

# Analyse one or more specific tickers
python main.py AAPL
python main.py AAPL NVDA MSFT

# Skip PDF generation, print to console only
python main.py --no-pdf AAPL

# Start the daily pre-market scheduler (Mon–Fri 06:30 ET)
python main.py --schedule
```

Run from inside `stock_analyzer/` — all relative paths (`reports/`, `cache/`) resolve from there.

## Setup

```bash
pip install -r requirements.txt
```

Then fill in API keys in `config.py` before first run:
- `FMP_API_KEY` — Financial Modeling Prep (free Starter plan works)
- `ANTHROPIC_API_KEY` — Claude API
- `REDDIT_CLIENT_ID` / `REDDIT_CLIENT_SECRET` — Reddit app credentials

CPU-only PyTorch (smaller install): `pip install torch --index-url https://download.pytorch.org/whl/cpu`

## Architecture

The pipeline for a single ticker runs in `ReportGenerator.run()` (`reporting/report_generator.py`):

1. **Data collection** — four parallel sources:
   - `data/fmp_client.py` — Financial Modeling Prep REST API (prices, financials, ratios, news, insiders). All calls are SQLite-cached in `cache/stock_cache.db` with per-endpoint TTLs.
   - `data/reddit_scraper.py` — Reddit public JSON API (no PRAW needed).
   - `data/news_scraper.py` — RSS feeds + `newspaper3k` article scraping.
   - `data/edgar_client.py` — SEC EDGAR REST API for 8-K, 10-K, and Form 4 filings.

2. **Analysis engines** — each takes the collected data and returns a structured dict:
   - `analysis/fundamental.py` — margins, growth rates, valuation multiples, Piotroski F-Score, DCF value from FMP's pre-computed DCF endpoint, insider activity summary.
   - `analysis/technical.py` — SMA50/200, RSI, MACD, Bollinger Bands, ATR, volume signals, golden/death cross detection. Uses `pandas-ta`.
   - `analysis/sentiment_engine.py` — FinBERT (`ProsusAI/finbert`) scores news, Reddit, and FMP news texts, then aggregates per-source and composite labels/scores.

3. **AI synthesis** — `ai/claude_analyst.py` builds a structured prompt from all three analysis dicts and sends it to Claude (`config.CLAUDE_MODEL`). The response is parsed into `narrative`, `verdict` (Strong Buy/Accumulate/Hold/Reduce/Avoid), `key_risks`, `one_line`, and per-section strings.

4. **Output** — `reporting/pdf_generator.py` renders `reporting/templates/report.html` (Jinja2) via WeasyPrint into a PDF saved under `reports/`.

## Key configuration knobs (config.py)

- `WATCHLIST` — tickers analysed on every scheduled run
- `CLAUDE_MODEL` — swap to `claude-sonnet-4-6` for lower cost
- `FMP_RATE_LIMIT_DELAY` — seconds between FMP calls (respect Starter plan rate limits)
- `SCHEDULE_DAY_OF_WEEK / SCHEDULE_HOUR / SCHEDULE_MINUTE` — scheduler timing
- `REPORTS_DIR` / `CACHE_DIR` / `CACHE_DB` — output paths

## Cache

All FMP API responses are cached in SQLite (`cache/stock_cache.db`). TTLs range from 2 h (news) to 24 h (company profile). Delete the DB or call `cache.invalidate(key)` to force a fresh fetch.
