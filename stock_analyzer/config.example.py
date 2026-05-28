# =============================================================================
# config.example.py — Copy this to config.py and fill in your values
# cp stock_analyzer/config.example.py stock_analyzer/config.py
# =============================================================================

# ── API Keys ─────────────────────────────────────────────────────────────────
FMP_API_KEY       = "YOUR_FMP_API_KEY"
ANTHROPIC_API_KEY = "YOUR_ANTHROPIC_API_KEY"

# Reddit app credentials — register free at https://www.reddit.com/prefs/apps
REDDIT_CLIENT_ID     = "YOUR_REDDIT_CLIENT_ID"
REDDIT_CLIENT_SECRET = "YOUR_REDDIT_CLIENT_SECRET"
REDDIT_USER_AGENT    = "StockAnalyzer/1.0 by your@email.com"

# ── Watchlist ─────────────────────────────────────────────────────────────────
WATCHLIST = ["AAPL", "NVDA", "MSFT", "TSLA", "META", "GOOGL", "INTU", "AVGO", "MU"]

# ── Model Settings ────────────────────────────────────────────────────────────
CLAUDE_MODEL      = "claude-opus-4-6"
CLAUDE_MAX_TOKENS = 4000
FINBERT_MODEL     = "ProsusAI/finbert"

# ── Data Collection ───────────────────────────────────────────────────────────
FMP_BASE_URL          = "https://financialmodelingprep.com/stable"
FMP_RATE_LIMIT_DELAY  = 0.35
FMP_STATEMENTS_LIMIT  = 8
FMP_NEWS_LIMIT        = 20
FMP_PRICE_DAYS        = 1260          # ~5 years

REDDIT_SUBREDDITS     = ["stocks", "wallstreetbets", "investing", "SecurityAnalysis"]
REDDIT_POST_LIMIT     = 25
REDDIT_TIME_FILTER    = "week"

NEWS_ARTICLE_LIMIT    = 15
NEWS_TEXT_TRUNCATE    = 1200

SEC_HEADERS           = {"User-Agent": "StockAnalyzer your@email.com"}
SEC_FILING_LIMIT      = 5

# ── Sentiment ─────────────────────────────────────────────────────────────────
SENTIMENT_FINBERT_MAX_TOKENS = 512
SENTIMENT_BULLISH_THRESHOLD  =  0.10
SENTIMENT_BEARISH_THRESHOLD  = -0.10

# ── Technical Analysis ────────────────────────────────────────────────────────
SMA_SHORT    = 50
SMA_LONG     = 200
RSI_PERIOD   = 14
RSI_OB       = 70
RSI_OS       = 30
MACD_FAST    = 12
MACD_SLOW    = 26
MACD_SIGNAL  = 9
BB_PERIOD    = 20
BB_STD       = 2

# ── Scheduler ────────────────────────────────────────────────────────────────
SCHEDULE_DAY_OF_WEEK = "mon-fri"
SCHEDULE_HOUR        = 6
SCHEDULE_MINUTE      = 30

# ── Output ───────────────────────────────────────────────────────────────────
REPORTS_DIR = "reports"
CACHE_DIR   = "cache"
CACHE_DB    = "cache/stock_cache.db"

# ── PostgreSQL ────────────────────────────────────────────────────────────────
POSTGRES_HOST     = "localhost"
POSTGRES_PORT     = 5433
POSTGRES_DB       = "agent_hub"
POSTGRES_USER     = "agent_user"
POSTGRES_PASSWORD = "agent_pass"
