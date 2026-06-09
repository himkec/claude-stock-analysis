# =============================================================================
# data/reddit_scraper.py — Reddit data via public JSON API (no credentials needed)
# =============================================================================
# Uses Reddit's public JSON API — no API key, no OAuth, no registration.
# Works for all public subreddit posts. Rate limit: ~60 req/min with User-Agent.
# =============================================================================

import os
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config
from data import cache

HEADERS = {"User-Agent": config.REDDIT_USER_AGENT}
BASE_URL = "https://www.reddit.com"


class RedditScraper:

    def fetch_posts(self, ticker: str) -> list[dict]:
        """
        Search all configured subreddits for ticker mentions
        using Reddit's public JSON API — no credentials required.

        Returns a list of post dicts with keys:
          source, title, text, score, url, created_utc, comments
        """
        cache_key = f"reddit:{ticker}:{config.REDDIT_TIME_FILTER}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        posts = []
        query = f"{ticker} stock"

        for sub_name in config.REDDIT_SUBREDDITS:
            try:
                url = f"{BASE_URL}/r/{sub_name}/search.json"
                params = {
                    "q":         query,
                    "sort":      "new",
                    "t":         config.REDDIT_TIME_FILTER,
                    "limit":     config.REDDIT_POST_LIMIT,
                    "restrict_sr": "true",   # search within subreddit only
                }
                response = requests.get(
                    url,
                    params=params,
                    headers=HEADERS,
                    timeout=15,
                )
                response.raise_for_status()
                data = response.json()

                children = data.get("data", {}).get("children", [])
                for child in children:
                    p = child.get("data", {})
                    posts.append({
                        "source":      f"r/{sub_name}",
                        "title":       p.get("title", ""),
                        "text":        (p.get("selftext") or "")[:config.NEWS_TEXT_TRUNCATE],
                        "score":       p.get("score", 0),
                        "url":         f"{BASE_URL}{p.get('permalink', '')}",
                        "created_utc": p.get("created_utc", 0),
                        "comments":    p.get("num_comments", 0),
                    })

            except requests.exceptions.HTTPError as exc:
                if exc.response.status_code == 429:
                    print(f"[Reddit] Rate limited on r/{sub_name} — waiting 10s...")
                    time.sleep(10)
                else:
                    print(f"[Reddit] HTTP error on r/{sub_name}: {exc}")
            except Exception as exc:
                print(f"[Reddit] r/{sub_name} failed: {exc}")

            time.sleep(1)   # polite delay between subreddit requests

        # Sort by score (upvotes) descending
        posts.sort(key=lambda p: p["score"], reverse=True)
        cache.set(cache_key, posts, ttl_seconds=3600 * 2)
        print(f"[Reddit] {len(posts)} posts found for {ticker}")
        return posts

    def top_posts_summary(self, ticker: str, limit: int = 10) -> str:
        """Return a plain-text summary of top posts for Claude."""
        posts = self.fetch_posts(ticker)[:limit]
        if not posts:
            return "No Reddit posts found."
        lines = []
        for p in posts:
            lines.append(
                f"[{p['source']} | score:{p['score']} | comments:{p['comments']}] "
                f"{p['title']}"
            )
            if p["text"].strip():
                lines.append(f"  {p['text'][:300]}")
        return "\n".join(lines)

    def texts_for_sentiment(self, ticker: str) -> list[str]:
        """Return a flat list of title+text strings for FinBERT scoring."""
        posts = self.fetch_posts(ticker)
        texts = []
        for p in posts:
            combined = f"{p['title']}. {p['text']}".strip()
            if combined:
                texts.append(combined[:config.SENTIMENT_FINBERT_MAX_TOKENS * 4])
        return texts
