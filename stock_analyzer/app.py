import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

import streamlit as st

st.set_page_config(
    page_title="Stock Analyzer",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Navigation ────────────────────────────────────────────────────────────────

_PAGES = {
    "🔭 Sector Deep Dive": "sector",
}

with st.sidebar:
    st.markdown("## 📈 Stock Analyzer")
    st.divider()
    _page = st.radio("Navigation", list(_PAGES.keys()), label_visibility="collapsed")

# ── Route ─────────────────────────────────────────────────────────────────────

if _page == "🔭 Sector Deep Dive":
    from ui.sector_page import render_sector_deep_dive
    render_sector_deep_dive()
