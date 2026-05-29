# =============================================================================
# ui/sector_page.py — Sector Deep Dive Streamlit page
# =============================================================================

from __future__ import annotations
import json
import os
import sys
from datetime import datetime, timedelta

import streamlit as st
import streamlit.components.v1 as components
import anthropic

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config
from data.fmp_client import FMPClient
from analysis.sector_research import run_sector_research

# ── SPDR sector ETF map ───────────────────────────────────────────────────────

_SECTOR_ETFS: list[dict] = [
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

# ── Return helpers ────────────────────────────────────────────────────────────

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

    return {"5y": _ret(5), "3y": _ret(3), "1y": _ret(1), "ytd": _ret(ytd=True)}


@st.cache_data(ttl=3600, show_spinner=False)
def _load_sector_returns() -> list[dict]:
    fmp = FMPClient()
    rows = []
    for item in _SECTOR_ETFS:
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


@st.cache_data(ttl=86400, show_spinner=False)
def _fetch_subsectors(sector: str) -> list[dict]:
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
    except Exception:
        return []


# ── Color helpers ─────────────────────────────────────────────────────────────

def _ret_color(v: float | None) -> str:
    if v is None:
        return "#8D99AE"
    return "#06D6A0" if v >= 0 else "#EF476F"


def _growth_badge(tag: str) -> str:
    colors = {
        "Explosive": ("#EF476F", "rgba(239,71,111,0.15)"),
        "High":      ("#FFD166", "rgba(255,209,102,0.15)"),
        "Moderate":  ("#06D6A0", "rgba(6,214,160,0.15)"),
    }
    col, bg = colors.get(tag, ("#8D99AE", "rgba(141,153,174,0.15)"))
    return (
        f"<span style='background:{bg};color:{col};border:1px solid {col};"
        f"border-radius:4px;padding:1px 7px;font-size:0.68rem;font-weight:700;"
        f"letter-spacing:.04em'>{tag}</span>"
    )


# ── Render functions ──────────────────────────────────────────────────────────

def _render_sector_ranking() -> str | None:
    st.markdown("### 🌐 Sector Performance — 5-Year Return Ranking")
    st.caption("Based on SPDR sector ETFs (XLK, XLV, …). Click a sector to see its top subsectors.")

    with st.spinner("Loading sector returns…"):
        rows = _load_sector_returns()

    if not rows:
        st.warning("Could not load sector data. Check FMP API key.")
        return None

    selected_sector: str | None = None

    _hcol, _ = st.columns([6, 1])
    with _hcol:
        st.markdown(
            """<div style='display:grid;grid-template-columns:2fr 1fr 1fr 1fr 1fr 1fr;
                gap:4px;padding:6px 12px;font-size:0.68rem;color:#8D99AE;
                text-transform:uppercase;letter-spacing:.06em;border-bottom:1px solid #2a2a3a'>
              <div>Sector</div><div style='text-align:right'>ETF</div>
              <div style='text-align:right'>5Y</div><div style='text-align:right'>3Y</div>
              <div style='text-align:right'>1Y</div><div style='text-align:right'>YTD</div>
            </div>""",
            unsafe_allow_html=True,
        )

    for i, row in enumerate(rows):
        def _fmt(v: float | None) -> str:
            if v is None:
                return "—"
            return f"{'+' if v >= 0 else ''}{v:.1f}%"

        medal = ["🥇", "🥈", "🥉"][i] if i < 3 else f"#{i+1}"
        col_left, col_btn = st.columns([6, 1])
        with col_left:
            bar_val = next((row[k] for k in ("5y", "3y", "1y") if row[k] is not None), 0)
            bar_pct = min(max(bar_val / 200 * 100, 0), 100)
            bar_col = _ret_color(row["5y"])
            st.markdown(
                f"""<div style='display:grid;grid-template-columns:2fr 1fr 1fr 1fr 1fr 1fr;
                    gap:4px;padding:8px 12px;align-items:center;border-bottom:1px solid #1a1a2a'>
                  <div>
                    <span style='font-size:0.75rem;margin-right:6px'>{medal}</span>
                    <span style='font-size:0.9rem;font-weight:600'>{row['sector']}</span>
                    <div style='background:rgba(255,255,255,0.06);border-radius:2px;
                        height:3px;margin-top:4px;width:80%'>
                      <div style='background:{bar_col};height:3px;
                          width:{bar_pct:.0f}%;border-radius:2px'></div>
                    </div>
                  </div>
                  <div style='text-align:right;font-size:0.78rem;color:#8D99AE'>{row['etf']}</div>
                  <div style='text-align:right;font-weight:700;color:{_ret_color(row["5y"])}'>{_fmt(row["5y"])}</div>
                  <div style='text-align:right;color:{_ret_color(row["3y"])}'>{_fmt(row["3y"])}</div>
                  <div style='text-align:right;color:{_ret_color(row["1y"])}'>{_fmt(row["1y"])}</div>
                  <div style='text-align:right;color:{_ret_color(row["ytd"])}'>{_fmt(row["ytd"])}</div>
                </div>""",
                unsafe_allow_html=True,
            )
        with col_btn:
            if st.button("Explore →", key=f"sec_pick_{row['etf']}", use_container_width=True):
                selected_sector = row["sector"]

    return selected_sector


def _render_subsector_picks(sector: str) -> str | None:
    st.markdown(f"### 🔍 Top Subsectors in **{sector}**")
    st.caption("AI-generated ranking based on growth momentum and near-term outlook.")

    with st.spinner(f"Finding top subsectors in {sector}…"):
        subsectors = _fetch_subsectors(sector)

    if not subsectors:
        st.warning("Could not load subsectors. Check Anthropic API key.")
        return None

    chosen: str | None = None
    cols = st.columns(2)
    for i, sub in enumerate(subsectors):
        with cols[i % 2]:
            badge  = _growth_badge(sub.get("growth", ""))
            name   = sub.get("name", "")
            why    = sub.get("why", "")
            clicked = st.button(f"**{name}**", key=f"sub_pick_{i}_{sector[:8]}", help=why, use_container_width=True)
            st.markdown(
                f"""<div style='background:rgba(255,255,255,0.03);border:1px solid #2a2a3a;
                    border-radius:8px;padding:10px 13px;margin-bottom:8px;margin-top:-8px'>
                  <div style='display:flex;align-items:center;gap:8px;margin-bottom:4px'>{badge}</div>
                  <div style='font-size:0.75rem;color:#A0A0A0;line-height:1.4'>{why}</div>
                </div>""",
                unsafe_allow_html=True,
            )
            if clicked:
                chosen = name

    return chosen


# ── DB helpers ────────────────────────────────────────────────────────────────

_CACHE_MAX_AGE_DAYS = 62

def _load_cached(sector: str):
    """Return (row_dict, age_days) if a fresh-enough record exists, else (None, None)."""
    try:
        from data import db
        if not db.is_available():
            return None, None
        row = db.get_latest_sector_research(sector)
        if not row:
            return None, None
        created_at = datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
        # Make timezone-naive for comparison
        if created_at.tzinfo is not None:
            from datetime import timezone
            created_at = created_at.astimezone(timezone.utc).replace(tzinfo=None)
        age = (datetime.utcnow() - created_at).days
        return (row, age) if age <= _CACHE_MAX_AGE_DAYS else (None, age)
    except Exception:
        return None, None


def _save_to_db(sector: str, html: str, text: str, stocks: list) -> None:
    if not html:
        return
    try:
        from data import db
        if db.is_available():
            db.insert_sector_research(sector, text or "", html, stocks or [])
    except Exception:
        pass


# ── Main page render ──────────────────────────────────────────────────────────

def render_sector_deep_dive() -> None:
    st.markdown("# 🔭 Sector Deep Dive")
    st.caption(
        "Explore sector returns, drill into subsectors, then get a full stack breakdown "
        "with investable stocks and an interactive HTML dashboard."
    )

    # ── Sector ranking ────────────────────────────────────────────────────────
    _selected_broad = _render_sector_ranking()
    if _selected_broad:
        st.session_state["sd_broad_sector"] = _selected_broad
        st.session_state.pop("sd_subsector_pick", None)

    _broad = st.session_state.get("sd_broad_sector")
    if _broad:
        st.divider()
        _sub_pick = _render_subsector_picks(_broad)
        if _sub_pick:
            st.session_state["sd_sector_pending"] = _sub_pick

    st.divider()
    st.markdown("### 🔬 Subsector Deep Dive")
    st.caption("Enter a specific subsector or click one above to research its full stack.")

    # Apply pending value before creating the text input
    if "sd_sector_pending" in st.session_state:
        st.session_state["sd_sector_input"] = st.session_state.pop("sd_sector_pending")

    _col_input, _col_btn, _col_fresh = st.columns([4, 1, 2])
    with _col_input:
        _sector = st.text_input(
            "Sector",
            placeholder="e.g. AI Infrastructure, Autonomous Vehicles, Quantum Computing…",
            label_visibility="collapsed",
            key="sd_sector_input",
        ).strip()
    with _col_btn:
        _run = st.button("Research →", type="primary", use_container_width=True, key="sd_run")
    with _col_fresh:
        _force_fresh = st.checkbox(
            "🔄 Force fresh research", key="sd_force_fresh",
            help="Ignore cached results and re-run the full AI analysis",
        )

    # Quick picks
    st.markdown("**Quick picks:**")
    _picks = [
        "AI Infrastructure", "Autonomous Vehicles", "Quantum Computing",
        "Genomics Platforms", "Cybersecurity Stack", "Space Infrastructure",
        "Nuclear Energy", "EV Supply Chain",
    ]
    _qcols = st.columns(len(_picks))
    for _i, _sp in enumerate(_picks):
        with _qcols[_i]:
            if st.button(_sp, key=f"sd_pick_{_i}", use_container_width=True):
                st.session_state["sd_sector_pending"] = _sp
                _sector = _sp
                _run = True

    st.divider()

    # ── Run research ──────────────────────────────────────────────────────────
    if _run and _sector:
        if not config.ANTHROPIC_API_KEY:
            st.error("Anthropic API key not configured. Set ANTHROPIC_API_KEY in config.py.")
            st.stop()

        _cached_row, _cache_age = _load_cached(_sector)
        if _cached_row and not _force_fresh:
            from analysis.sector_research import _extract_stocks_from_html
            _stocks = _cached_row.get("stocks_json") or _extract_stocks_from_html(_cached_row.get("dashboard_html") or "")
            st.session_state[f"sd_html_{_sector}"] = _cached_row["dashboard_html"]
            st.session_state[f"sd_text_{_sector}"] = _cached_row.get("notes_md") or ""
            st.session_state[f"sd_stocks_{_sector}"] = _stocks
            _cache_date = _cached_row["created_at"][:10]
            st.info(
                f"📦 Loaded from cache — researched **{_cache_date}** ({_cache_age} days ago). "
                "Check **Force fresh research** to re-run."
            )
        else:
            if _cached_row is None and _cache_age is not None:
                st.caption(f"⚠️ Cached result is {_cache_age} days old — running fresh analysis.")

            _result = {"html": None, "text": "", "stocks": [], "error": None}

            def _stream_gen():
                for _ev in run_sector_research(_sector):
                    if _ev["type"] == "text":
                        _result["text"] += _ev["content"]
                        yield _ev["content"]
                    elif _ev["type"] == "html":
                        _result["html"] = _ev["content"]
                    elif _ev["type"] == "stocks":
                        _result["stocks"] = _ev["content"]
                    elif _ev["type"] == "error":
                        _result["error"] = _ev["content"]
                        yield f"\n\n**Error:** {_ev['content']}"

            st.write_stream(_stream_gen())

            if _result["error"] and not _result["html"]:
                st.error(_result["error"])
            else:
                st.session_state[f"sd_html_{_sector}"] = _result["html"]
                st.session_state[f"sd_text_{_sector}"] = _result["text"]
                st.session_state[f"sd_stocks_{_sector}"] = _result["stocks"]
                _save_to_db(_sector, _result["html"], _result["text"], _result["stocks"])
                st.success(f"✅ Research complete — **{_sector}**")

    elif _run and not _sector:
        st.warning("Please enter a sector name.")

    # ── Display results ───────────────────────────────────────────────────────
    _sd_html   = st.session_state.get(f"sd_html_{_sector}"   if _sector else "")
    _sd_text   = st.session_state.get(f"sd_text_{_sector}"   if _sector else "")
    _sd_stocks = st.session_state.get(f"sd_stocks_{_sector}" if _sector else "", [])

    if _sd_html:
        st.markdown("### Interactive Dashboard")
        components.html(_sd_html, height=950, scrolling=True)
        st.divider()
        _dl1, _dl2 = st.columns(2)
        with _dl1:
            st.download_button(
                "⬇️ Download Dashboard (.html)",
                data=_sd_html,
                file_name=f"{_sector.replace(' ', '_').lower()}_dashboard.html",
                mime="text/html",
                use_container_width=True,
            )
        with _dl2:
            if _sd_text:
                st.download_button(
                    "⬇️ Download Research Notes (.md)",
                    data=_sd_text,
                    file_name=f"{_sector.replace(' ', '_').lower()}_notes.md",
                    mime="text/markdown",
                    use_container_width=True,
                )
        if _sd_text:
            with st.expander("📋 Research notes (phases 1–3)", expanded=False):
                st.markdown(_sd_text)

    # ── Stocks section ────────────────────────────────────────────────────────
    if _sd_stocks:
        st.divider()
        st.markdown("### 🔬 Stocks from this Sector")
        st.caption(f"{len(_sd_stocks)} stocks identified across the sector stack.")

        _layer_order: list[str] = []
        _seen_layers: set = set()
        for _s in _sd_stocks:
            _l = _s.get("layer", "Other")
            if _l not in _seen_layers:
                _layer_order.append(_l)
                _seen_layers.add(_l)

        _sector_key = (_sector or "").replace(" ", "_").replace("/", "_")[:30]
        _selected_tickers: list[str] = []

        with st.expander("Stocks by layer — check to select", expanded=True):
            for _layer in _layer_order:
                _ls = [s for s in _sd_stocks if s.get("layer", "Other") == _layer]
                st.markdown(
                    f"<div style='font-size:0.72rem;color:#8D99AE;text-transform:uppercase;"
                    f"letter-spacing:.05em;margin:14px 0 2px'>{_layer}</div>",
                    unsafe_allow_html=True,
                )
                for _s in _ls:
                    _chk_key = f"sd_chk_{_sector_key}_{_s['ticker']}"
                    if st.checkbox(f"**{_s['ticker']}** — {_s['name']}", key=_chk_key):
                        _selected_tickers.append(_s["ticker"])

        if _selected_tickers:
            st.info(
                f"Selected {len(_selected_tickers)} stock(s): "
                + ", ".join(f"**{t}**" for t in _selected_tickers)
            )
            st.caption(
                "To run full analysis on these, use the CLI:\n"
                f"`python main.py {' '.join(_selected_tickers)}`"
            )
