# =============================================================================
# data/news_scraper.py — RSS + newspaper3k news scraper
# =============================================================================

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config
from data import cache

import feedparser

try:
    from newspaper import Article
    NEWSPAPER_AVAILABLE = True
except ImportError:
    NEWSPAPER_AVAILABLE = False
    print("[News] newspaper3k not installed — using headlines only.")


# ── RSS Feed Sources ──────────────────────────────────────────────────────────

RSS_FEEDS = {
    "Reuters":      "https://feeds.reuters.com/reuters/businessNews",
    "MarketWatch":  "https://feeds.marketwatch.com/marketwatch/topstories/",
    "Yahoo Finance":"https://finance.yahoo.com/news/rss/",
    "Benzinga":     "https://www.benzinga.com/feed",
    "Investopedia": "https://www.investopedia.com/feedbuilder/feed/getfeed/?feedName=rss_articles",
    "Seeking Alpha":"https://seekingalpha.com/market_currents.xml",
    "The Motley Fool": "https://www.fool.com/feeds/index.aspx",
    "CNBC":         "https://www.cnbc.com/id/100003114/device/rss/rss.html",
}


class NewsScraper:

    def fetch_articles(self, ticker: str) -> list[dict]:
        """
        Scan all RSS feeds for articles mentioning ticker.
        Returns list of dicts with keys:
          source, title, text, url, published
        """
        cache_key = f"news:{ticker}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        articles = []
        ticker_upper = ticker.upper()

        for source, feed_url in RSS_FEEDS.items():
            try:
                feed = feedparser.parse(feed_url)
            except Exception as exc:
                print(f"[News] Feed parse error {source}: {exc}")
                continue

            for entry in feed.entries:
                title = entry.get("title", "")
                # Match ticker in title or summary
                summary = entry.get("summary", "")
                if ticker_upper not in title.upper() and ticker_upper not in summary.upper():
                    continue

                article_text = summary[:config.NEWS_TEXT_TRUNCATE]

                # Try to fetch full article body
                if NEWSPAPER_AVAILABLE and entry.get("link"):
                    try:
                        art = Article(entry.link, fetch_images=False)
                        art.download()
                        art.parse()
                        if art.text:
                            article_text = art.text[:config.NEWS_TEXT_TRUNCATE]
                    except Exception:
                        pass  # Fall back to RSS summary
                    time.sleep(0.2)

                articles.append({
                    "source":    source,
                    "title":     title,
                    "text":      article_text,
                    "url":       entry.get("link", ""),
                    "published": entry.get("published", ""),
                })

                if len(articles) >= config.NEWS_ARTICLE_LIMIT:
                    cache.set(cache_key, articles, ttl_seconds=3600 * 2)
                    print(f"[News] {len(articles)} articles found for {ticker}")
                    return articles

        cache.set(cache_key, articles, ttl_seconds=3600 * 2)
        print(f"[News] {len(articles)} articles found for {ticker}")
        return articles

    def headlines(self, ticker: str) -> list[str]:
        """Return just the headline strings."""
        return [a["title"] for a in self.fetch_articles(ticker)]

    def texts_for_sentiment(self, ticker: str) -> list[str]:
        """Return title + body strings for FinBERT."""
        texts = []
        for a in self.fetch_articles(ticker):
            combined = f"{a['title']}. {a['text']}".strip()
            if combined:
                texts.append(combined[:config.SENTIMENT_FINBERT_MAX_TOKENS * 4])
        return texts
