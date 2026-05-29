# =============================================================================
# data/db.py — PostgreSQL persistence for stock snapshots
# =============================================================================
# Schema:
#   snapshots    — full JSONB blob per ticker per date (fast full-load)
#   prices       — one OHLCV row per ticker per day   (time-series queries)
#   fundamentals — key financial metrics as columns   (cross-ticker screening)
#   reports      — metadata for generated PDF reports
# =============================================================================

import json
import os
import sys
from datetime import date, datetime
from typing import Optional

import psycopg2
import psycopg2.extras

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config

# ---------------------------------------------------------------------------
# Connection
# ---------------------------------------------------------------------------

def get_conn():
    return psycopg2.connect(
        host=config.POSTGRES_HOST,
        port=config.POSTGRES_PORT,
        dbname=config.POSTGRES_DB,
        user=config.POSTGRES_USER,
        password=config.POSTGRES_PASSWORD,
    )


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

_DDL = """
CREATE TABLE IF NOT EXISTS snapshots (
    symbol        TEXT      NOT NULL,
    snapshot_date DATE      NOT NULL,
    data          JSONB     NOT NULL,
    created_at    TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (symbol, snapshot_date)
);

CREATE TABLE IF NOT EXISTS prices (
    symbol  TEXT    NOT NULL,
    date    DATE    NOT NULL,
    open    NUMERIC,
    high    NUMERIC,
    low     NUMERIC,
    close   NUMERIC,
    volume  BIGINT,
    PRIMARY KEY (symbol, date)
);

CREATE TABLE IF NOT EXISTS fundamentals (
    symbol          TEXT    NOT NULL,
    period_type     TEXT    NOT NULL,  -- 'annual' | 'quarterly'
    period_end      DATE    NOT NULL,
    -- income statement
    revenue         BIGINT,
    gross_profit    BIGINT,
    operating_income BIGINT,
    net_income      BIGINT,
    ebitda          BIGINT,
    eps             NUMERIC,
    -- balance sheet
    total_assets    BIGINT,
    total_debt      BIGINT,
    cash            BIGINT,
    total_equity    BIGINT,
    shares_outstanding BIGINT,
    -- cash flow
    operating_cash_flow BIGINT,
    capex           BIGINT,
    free_cash_flow  BIGINT,
    -- ratios
    pe_ratio        NUMERIC,
    ps_ratio        NUMERIC,
    pb_ratio        NUMERIC,
    ev_ebitda       NUMERIC,
    gross_margin    NUMERIC,
    net_margin      NUMERIC,
    roe             NUMERIC,
    debt_to_equity  NUMERIC,
    PRIMARY KEY (symbol, period_type, period_end)
);

CREATE TABLE IF NOT EXISTS reports (
    id           SERIAL PRIMARY KEY,
    symbol       TEXT        NOT NULL,
    company_name TEXT,
    pdf_path     TEXT        NOT NULL,
    verdict      TEXT,
    generated_at TIMESTAMPTZ NOT NULL,
    created_at   TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS sector_research (
    id             SERIAL PRIMARY KEY,
    sector         TEXT        NOT NULL,
    notes_md       TEXT,
    dashboard_html TEXT,
    stocks_json    JSONB,
    created_at     TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_prices_symbol_date      ON prices (symbol, date DESC);
CREATE INDEX IF NOT EXISTS idx_fundamentals_symbol     ON fundamentals (symbol, period_end DESC);
CREATE INDEX IF NOT EXISTS idx_snapshots_symbol        ON snapshots (symbol, snapshot_date DESC);
CREATE INDEX IF NOT EXISTS idx_reports_symbol          ON reports (symbol, generated_at DESC);
CREATE INDEX IF NOT EXISTS idx_sector_research_sector  ON sector_research (sector, created_at DESC);
"""


def ensure_schema():
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(_DDL)
        conn.commit()


# ---------------------------------------------------------------------------
# Upserts
# ---------------------------------------------------------------------------

def upsert_snapshot(symbol: str, snapshot_date: date, data: dict):
    sql = """
        INSERT INTO snapshots (symbol, snapshot_date, data)
        VALUES (%s, %s, %s)
        ON CONFLICT (symbol, snapshot_date) DO UPDATE
            SET data = EXCLUDED.data, created_at = NOW()
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (symbol, snapshot_date, json.dumps(data)))
        conn.commit()


def upsert_prices(symbol: str, prices: list):
    """Bulk-upsert OHLCV rows. prices is newest-first list from FMP."""
    if not prices:
        return
    sql = """
        INSERT INTO prices (symbol, date, open, high, low, close, volume)
        VALUES %s
        ON CONFLICT (symbol, date) DO UPDATE SET
            open   = EXCLUDED.open,
            high   = EXCLUDED.high,
            low    = EXCLUDED.low,
            close  = EXCLUDED.close,
            volume = EXCLUDED.volume
    """
    rows = []
    for p in prices:
        rows.append((
            symbol,
            p.get("date"),
            p.get("open"),
            p.get("high"),
            p.get("low"),
            p.get("close") or p.get("adjClose"),
            p.get("volume"),
        ))
    with get_conn() as conn:
        with conn.cursor() as cur:
            psycopg2.extras.execute_values(cur, sql, rows)
        conn.commit()


def _safe_int(v) -> Optional[int]:
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _safe_float(v) -> Optional[float]:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def upsert_fundamentals(symbol: str, fmp_data: dict):
    """Extract and upsert annual + quarterly fundamental rows."""
    rows = []

    # Annual income + balance + cashflow + ratios
    income_map = {s.get("date"): s for s in fmp_data.get("income", []) if s.get("date")}
    balance_map = {s.get("date"): s for s in fmp_data.get("balance", []) if s.get("date")}
    cashflow_map = {s.get("date"): s for s in fmp_data.get("cashflow", []) if s.get("date")}
    ratios_map = {s.get("date"): s for s in fmp_data.get("ratios", []) if s.get("date")}

    for period_end, inc in income_map.items():
        bal = balance_map.get(period_end, {})
        cf  = cashflow_map.get(period_end, {})
        rat = ratios_map.get(period_end, {})
        rows.append((
            symbol, "annual", period_end,
            _safe_int(inc.get("revenue")),
            _safe_int(inc.get("grossProfit")),
            _safe_int(inc.get("operatingIncome")),
            _safe_int(inc.get("netIncome")),
            _safe_int(inc.get("ebitda")),
            _safe_float(inc.get("eps")),
            _safe_int(bal.get("totalAssets")),
            _safe_int(bal.get("totalDebt")),
            _safe_int(bal.get("cashAndCashEquivalents")),
            _safe_int(bal.get("totalStockholdersEquity")),
            _safe_int(bal.get("commonStock")),
            _safe_int(cf.get("operatingCashFlow")),
            _safe_int(cf.get("capitalExpenditure")),
            _safe_int(cf.get("freeCashFlow")),
            _safe_float(rat.get("priceToEarningsRatio")),
            _safe_float(rat.get("priceToSalesRatio")),
            _safe_float(rat.get("priceToBookRatio")),
            _safe_float(rat.get("enterpriseValueMultiple")),
            _safe_float(rat.get("grossProfitMargin")),
            _safe_float(rat.get("netProfitMargin")),
            _safe_float(rat.get("returnOnEquity")),
            _safe_float(rat.get("debtEquityRatio")),
        ))

    # Quarterly income
    for inc in fmp_data.get("income_quarterly", []):
        period_end = inc.get("date")
        if not period_end:
            continue
        rows.append((
            symbol, "quarterly", period_end,
            _safe_int(inc.get("revenue")),
            _safe_int(inc.get("grossProfit")),
            _safe_int(inc.get("operatingIncome")),
            _safe_int(inc.get("netIncome")),
            _safe_int(inc.get("ebitda")),
            _safe_float(inc.get("eps")),
            None, None, None, None, None,  # balance sheet (not in quarterly)
            None, None, None,              # cash flow (not in quarterly)
            None, None, None, None, None, None, None, None,  # ratios
        ))

    if not rows:
        return

    sql = """
        INSERT INTO fundamentals (
            symbol, period_type, period_end,
            revenue, gross_profit, operating_income, net_income, ebitda, eps,
            total_assets, total_debt, cash, total_equity, shares_outstanding,
            operating_cash_flow, capex, free_cash_flow,
            pe_ratio, ps_ratio, pb_ratio, ev_ebitda,
            gross_margin, net_margin, roe, debt_to_equity
        ) VALUES %s
        ON CONFLICT (symbol, period_type, period_end) DO UPDATE SET
            revenue              = EXCLUDED.revenue,
            gross_profit         = EXCLUDED.gross_profit,
            operating_income     = EXCLUDED.operating_income,
            net_income           = EXCLUDED.net_income,
            ebitda               = EXCLUDED.ebitda,
            eps                  = EXCLUDED.eps,
            total_assets         = EXCLUDED.total_assets,
            total_debt           = EXCLUDED.total_debt,
            cash                 = EXCLUDED.cash,
            total_equity         = EXCLUDED.total_equity,
            shares_outstanding   = EXCLUDED.shares_outstanding,
            operating_cash_flow  = EXCLUDED.operating_cash_flow,
            capex                = EXCLUDED.capex,
            free_cash_flow       = EXCLUDED.free_cash_flow,
            pe_ratio             = EXCLUDED.pe_ratio,
            ps_ratio             = EXCLUDED.ps_ratio,
            pb_ratio             = EXCLUDED.pb_ratio,
            ev_ebitda            = EXCLUDED.ev_ebitda,
            gross_margin         = EXCLUDED.gross_margin,
            net_margin           = EXCLUDED.net_margin,
            roe                  = EXCLUDED.roe,
            debt_to_equity       = EXCLUDED.debt_to_equity
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            psycopg2.extras.execute_values(cur, sql, rows)
        conn.commit()


def insert_report(symbol: str, company_name: str, pdf_path: str,
                  verdict: str, generated_at: datetime):
    sql = """
        INSERT INTO reports (symbol, company_name, pdf_path, verdict, generated_at)
        VALUES (%s, %s, %s, %s, %s)
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (symbol, company_name, pdf_path, verdict, generated_at))
        conn.commit()


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------

def get_latest_snapshot(symbol: str) -> Optional[dict]:
    """Return the most recent full snapshot for symbol, or None."""
    sql = """
        SELECT data FROM snapshots
        WHERE symbol = %s
        ORDER BY snapshot_date DESC
        LIMIT 1
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (symbol,))
            row = cur.fetchone()
    return row[0] if row else None


def get_prices(symbol: str, limit: int = 1260) -> list:
    """Return OHLCV rows for symbol, newest first."""
    sql = """
        SELECT date, open, high, low, close, volume
        FROM prices
        WHERE symbol = %s
        ORDER BY date DESC
        LIMIT %s
    """
    with get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, (symbol, limit))
            return [dict(r) for r in cur.fetchall()]


def is_available() -> bool:
    """Return True if Postgres is reachable."""
    try:
        with get_conn() as conn:
            conn.cursor().execute("SELECT 1")
        return True
    except Exception:
        return False


def insert_sector_research(
    sector: str,
    notes_md: str,
    dashboard_html: str,
    stocks: list,
) -> int:
    """Insert a new sector research record and return its id."""
    sql = """
        INSERT INTO sector_research (sector, notes_md, dashboard_html, stocks_json)
        VALUES (%s, %s, %s, %s)
        RETURNING id
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (sector, notes_md, dashboard_html, json.dumps(stocks)))
            row_id = cur.fetchone()[0]
        conn.commit()
    return row_id


def get_latest_sector_research(sector: str) -> Optional[dict]:
    """Return the most recent sector research record for sector, or None."""
    sql = """
        SELECT id, sector, notes_md, dashboard_html, stocks_json, created_at
        FROM sector_research
        WHERE sector = %s
        ORDER BY created_at DESC
        LIMIT 1
    """
    with get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, (sector,))
            row = cur.fetchone()
    if not row:
        return None
    result = dict(row)
    result["created_at"] = result["created_at"].isoformat() if result["created_at"] else None
    return result
