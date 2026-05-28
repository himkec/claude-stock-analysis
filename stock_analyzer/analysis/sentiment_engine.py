# =============================================================================
# analysis/sentiment_engine.py — FinBERT sentiment scoring
# =============================================================================
# FinBERT is a BERT model fine-tuned on financial text by Prosus AI.
# HuggingFace model card: https://huggingface.co/ProsusAI/finbert
#
# First run downloads ~440 MB model weights (cached locally after that).
# =============================================================================

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config

try:
    from transformers import pipeline
    TRANSFORMERS_AVAILABLE = True
except ImportError:
    TRANSFORMERS_AVAILABLE = False
    print("[Sentiment] transformers not installed — sentiment scoring disabled.")

_model_cache = None   # Lazy-load to avoid startup delay


def _get_model():
    global _model_cache
    if _model_cache is None:
        if not TRANSFORMERS_AVAILABLE:
            return None
        print("[Sentiment] Loading FinBERT model (first run may take a minute)...")
        _model_cache = pipeline(
            "text-classification",
            model=config.FINBERT_MODEL,
            return_all_scores=True,
            truncation=True,
            max_length=config.SENTIMENT_FINBERT_MAX_TOKENS,
        )
        print("[Sentiment] FinBERT ready.")
    return _model_cache


class SentimentEngine:

    def score_text(self, text: str) -> dict | None:
        """
        Score a single text snippet.
        Returns {"positive": float, "negative": float, "neutral": float} or None.
        """
        model = _get_model()
        if not model or not text.strip():
            return None
        try:
            result = model(text[:config.SENTIMENT_FINBERT_MAX_TOKENS * 4])[0]
            return {r["label"]: round(r["score"], 4) for r in result}
        except Exception as exc:
            print(f"[Sentiment] score_text error: {exc}")
            return None

    def aggregate(self, texts: list[str], source_label: str = "") -> dict:
        """
        Score a list of texts and return a composite sentiment signal.

        Returns:
          {
            "score":       float,   # Net score: positive - negative (-1 to +1)
            "label":       str,     # "bullish" | "bearish" | "neutral"
            "confidence":  float,   # Max of avg_pos / avg_neg
            "sample_size": int,
            "breakdown":   {"positive": float, "negative": float, "neutral": float}
          }
        """
        scores = []
        for text in texts:
            s = self.score_text(text)
            if s:
                scores.append(s)

        if not scores:
            return {
                "score": 0.0,
                "label": "neutral",
                "confidence": 0.0,
                "sample_size": 0,
                "breakdown": {"positive": 0.0, "negative": 0.0, "neutral": 1.0},
            }

        n = len(scores)
        avg_pos = sum(s.get("positive", 0) for s in scores) / n
        avg_neg = sum(s.get("negative", 0) for s in scores) / n
        avg_neu = sum(s.get("neutral",  0) for s in scores) / n
        net     = round(avg_pos - avg_neg, 4)

        label = (
            "bullish" if net >  config.SENTIMENT_BULLISH_THRESHOLD else
            "bearish" if net <  config.SENTIMENT_BEARISH_THRESHOLD else
            "neutral"
        )

        if source_label:
            print(f"[Sentiment] {source_label}: {label} (score={net:+.3f}, n={n})")

        return {
            "score":       net,
            "label":       label,
            "confidence":  round(max(avg_pos, avg_neg), 4),
            "sample_size": n,
            "breakdown":   {
                "positive": round(avg_pos, 4),
                "negative": round(avg_neg, 4),
                "neutral":  round(avg_neu, 4),
            },
        }

    def analyze_all_sources(
        self,
        news_texts:   list[str],
        reddit_texts: list[str],
        fmp_news_texts: list[str],
    ) -> dict:
        """
        Aggregate sentiment across all three text sources and combine
        into a single weighted composite signal.
        """
        news_sentiment   = self.aggregate(news_texts,     "News RSS")
        reddit_sentiment = self.aggregate(reddit_texts,   "Reddit")
        fmp_sentiment    = self.aggregate(fmp_news_texts, "FMP News")

        # Weighted average: news 40%, reddit 35%, fmp news 25%
        weights = {"news": 0.40, "reddit": 0.35, "fmp": 0.25}
        composite_score = (
            news_sentiment["score"]   * weights["news"] +
            reddit_sentiment["score"] * weights["reddit"] +
            fmp_sentiment["score"]    * weights["fmp"]
        )
        composite_score = round(composite_score, 4)

        composite_label = (
            "bullish" if composite_score >  config.SENTIMENT_BULLISH_THRESHOLD else
            "bearish" if composite_score <  config.SENTIMENT_BEARISH_THRESHOLD else
            "neutral"
        )

        total_samples = (
            news_sentiment["sample_size"] +
            reddit_sentiment["sample_size"] +
            fmp_sentiment["sample_size"]
        )

        return {
            "composite_score":  composite_score,
            "composite_label":  composite_label,
            "total_samples":    total_samples,
            "by_source": {
                "news_rss": news_sentiment,
                "reddit":   reddit_sentiment,
                "fmp_news": fmp_sentiment,
            },
        }
