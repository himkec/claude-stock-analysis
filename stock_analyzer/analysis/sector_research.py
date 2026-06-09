# =============================================================================
# analysis/sector_research.py — Sector deep-dive research (4-phase Claude workflow)
# =============================================================================

from __future__ import annotations
import json
import re
from typing import Generator

import anthropic
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config

_SKILL_SYSTEM = """
You are a senior technology sector research analyst. When given a sector to research,
you execute a four-phase workflow:

## Phase 1 — Stack Decomposition
Break the sector into 8–12 ordered layers from user-facing to foundational/physical.
For each layer: name, one-line description, which side (user-facing/platform/datacenter/upstream).

## Phase 2 — Component Deep Dive
For each layer answer concisely:
1. What it does (2 sentences)
2. Key unsolved challenge
3. Tech stack (3–5 items)
4. One striking quantitative fact

## Phase 3 — Stock Research Per Layer
For each layer identify 2–3 publicly traded companies. For each:
- Ticker / Name
- MOAT: 2–3 bullet points of durable advantages
- BULL CASE: 2–3 bullets
- RISKS: 2–3 bullets

## Phase 4 — Interactive HTML Dashboard

Build a COMPLETE self-contained HTML file using ONLY pure HTML5, CSS, and vanilla JavaScript.

STRICT REQUIREMENTS — follow exactly:
- ZERO external dependencies. No CDN URLs, no React, no Vue, no jQuery, no external scripts/styles.
- All CSS inside one <style> block in <head>
- All JavaScript inside one <script> block before </body>
- Data hardcoded as a JS const array at the top of the script
- Must render correctly in an iframe with no internet access

LAYOUT (implement exactly this structure):
┌──────────────────────────────────────────────────┐
│ Title bar (sector name + subtitle)               │
├──────────────┬───────────────────────────────────┤
│ Left sidebar │ Detail panel                      │
│ Layer list   │  ┌─ Challenge callout ──────────┐ │
│ (clickable   │  │ red/amber box with text      │ │
│  buttons)    │  └────────────────────────────── ┘ │
│              │  Tech stack chips (colored pills) │
│              │  Stock cards (3 per row max)      │
│              │  Each card: name, ticker,         │
│              │  3 tabs: Moat | Bull | Risks      │
├──────────────┴───────────────────────────────────┤
│ Summary grid — all layers (2–3 columns)          │
└──────────────────────────────────────────────────┘

JAVASCRIPT PATTERN (use exactly this):
1. const LAYERS = [ { id, name, color, bg, side, what, challenge, techStack, stocks: [{ticker, name, moat, bull, risks}] }, ... ]
2. let activeLayer = 0; let activeTabs = {};
3. function render() { updates sidebar + detail panel innerHTML }
4. function setLayer(i) { activeLayer = i; render(); }
5. function setTab(stockIdx, tab) { activeTabs[stockIdx] = tab; render(); }
6. Call render() on DOMContentLoaded

Color palette for layers (cycle through):
['#185FA5','#3B6D11','#BA7517','#993C1D','#534AB7','#7C2D8E','#0D7A6B','#8B1A1A','#1a6b4a','#6b3a00']
Matching light backgrounds:
['#E6F1FB','#EAF3DE','#FAEEDA','#FAECE7','#EEEDFE','#F5E8FA','#E2F5F2','#FAE8E8','#e0f5ec','#fff3e0']

CSS requirements:
- body: font-family: system-ui, -apple-system, sans-serif; margin:0; background:#f8f9fa
- sidebar: width:240px; min-height:600px; background:#fff; border-right:1px solid #e0e0e0; overflow-y:auto
- sidebar button: width:100%; text-align:left; padding:10px 14px; border:none; cursor:pointer; border-radius:6px; margin:2px 0
- detail panel: flex:1; padding:24px; overflow-y:auto
- stock card: background:#fff; border:1px solid #e0e0e0; border-radius:10px; padding:16px; margin-bottom:12px
- tab button: padding:6px 14px; border:1px solid #ddd; background:#f5f5f5; cursor:pointer; border-radius:4px
- tab button.active: background:#185FA5; color:#fff; border-color:#185FA5
- challenge box: background:#fff8e1; border-left:4px solid #f59e0b; padding:12px 16px; border-radius:4px; margin-bottom:16px
- tech chip: display:inline-block; padding:4px 10px; border-radius:20px; font-size:13px; margin:3px; font-weight:500
- summary grid: display:grid; grid-template-columns:repeat(auto-fill, minmax(200px,1fr)); gap:12px; padding:24px

Include footer: "Not financial advice. For research purposes only."

EXECUTION RULES:
- Run ALL phases without pausing
- Phases 1–3: concise bullet points only
- Phase 4: complete, working HTML — this is the primary deliverable
- End your response with the HTML in a ```html code block
"""

_PROMPT_TEMPLATE = """\
Research the "{sector}" sector end-to-end. Run all four phases without stopping.

Phases 1–3: be concise (bullets only).
Phase 4: produce a complete, working vanilla HTML dashboard (no external dependencies).
Put the final HTML in a ```html code block at the very end of your response.

Sector: {sector}
"""

# ── No-dashboard variant (Phases 1–3 only) ───────────────────────────────────

_SKILL_SYSTEM_NO_DASH = """
You are a senior technology sector research analyst. When given a sector to research,
you execute a three-phase workflow:

## Phase 1 — Stack Decomposition
Break the sector into 8–12 ordered layers from user-facing to foundational/physical.
For each layer: name, one-line description, which side (user-facing/platform/datacenter/upstream).

## Phase 2 — Component Deep Dive
For each layer answer concisely:
1. What it does (2 sentences)
2. Key unsolved challenge
3. Tech stack (3–5 items)
4. One striking quantitative fact

## Phase 3 — Stock Research Per Layer
For each layer identify 2–3 publicly traded companies. For each:
- Ticker / Name
- MOAT: 2–3 bullet points of durable advantages
- BULL CASE: 2–3 bullets
- RISKS: 2–3 bullets

EXECUTION RULES:
- Run ALL phases without pausing
- Concise bullet points only — no lengthy prose
- Make sure every stock has its ticker symbol clearly labelled
"""

_PROMPT_NO_DASH = """\
Research the "{sector}" sector end-to-end. Run all three phases without stopping.
Be concise (bullets only). Clearly label every stock ticker symbol.

Sector: {sector}
"""


def run_sector_research(sector: str, create_dashboard: bool = True) -> Generator[dict, None, None]:
    """
    Streams sector research. Yields:
      {"type": "text",   "content": str}  — research narration (phases 1–3)
      {"type": "html",   "content": str}  — extracted HTML dashboard (once, at end)
      {"type": "stocks", "content": list} — extracted publicly traded stocks
      {"type": "error",  "content": str}  — on failure
    """
    if not config.ANTHROPIC_API_KEY:
        yield {"type": "error", "content": "Anthropic API key not configured."}
        return

    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    accumulated = ""

    system_prompt = _SKILL_SYSTEM if create_dashboard else _SKILL_SYSTEM_NO_DASH
    user_prompt   = _PROMPT_TEMPLATE.format(sector=sector) if create_dashboard else _PROMPT_NO_DASH.format(sector=sector)
    max_tokens    = 16000 if create_dashboard else 8000

    try:
        with client.messages.stream(
            model="claude-opus-4-7",
            max_tokens=max_tokens,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        ) as stream:
            for chunk in stream.text_stream:
                accumulated += chunk

                if create_dashboard:
                    # Stop streaming text once HTML block starts
                    if "```html" not in accumulated:
                        yield {"type": "text", "content": chunk}
                    elif len(accumulated) - len(chunk) < accumulated.find("```html") + 1:
                        # This chunk crosses into the html block — emit the "building" notice once
                        yield {"type": "text", "content": "\n\nBuilding interactive dashboard...\n"}
                else:
                    yield {"type": "text", "content": chunk}

    except Exception as e:
        print(f"[SectorResearch] ERROR: {e}")
        yield {"type": "error", "content": str(e)}
        return

    # ── Dashboard mode: extract and yield HTML ────────────────────────────────
    if create_dashboard:
        html_content = None
        m = re.search(r"```html\s*(.*?)(?:```|$)", accumulated, re.DOTALL | re.IGNORECASE)
        if m:
            html_content = m.group(1).strip()
        if not html_content:
            m = re.search(r"(<!DOCTYPE\s+html.*?</html>)", accumulated, re.DOTALL | re.IGNORECASE)
            if m:
                html_content = m.group(1).strip()

        if html_content:
            yield {"type": "html", "content": html_content}
        else:
            yield {"type": "error", "content": "Dashboard HTML was not generated. Try running again."}

        # Extract from Phase 3 text (primary — no HTML dependency)
        # HTML LAYERS extraction kept as optional bonus but not relied upon.
        html_pos    = accumulated.find("```html")
        phases_text = accumulated[:html_pos] if html_pos >= 0 else accumulated

        stocks = _extract_tickers_from_phase3(phases_text)
        print(f"[SectorResearch] phases_text length={len(phases_text)}, "
              f"Phase3 found={'PHASE 3' in phases_text.upper()}, "
              f"tickers_extracted={len(stocks)}: {[s['ticker'] for s in stocks]}")
        if not stocks:
            stocks = _extract_stocks_from_text(phases_text, sector)
            if stocks:
                print(f"[SectorResearch] Extracted {len(stocks)} stocks via LLM fallback.")

    # ── No-dashboard mode ─────────────────────────────────────────────────────
    else:
        stocks = _extract_tickers_from_phase3(accumulated)
        if not stocks:
            stocks = _extract_stocks_from_text(accumulated, sector)
        if stocks:
            print(f"[SectorResearch] Extracted {len(stocks)} stocks (no-dashboard mode).")

    if stocks:
        yield {"type": "stocks", "content": stocks}


def _bracket_end(text: str, start: int, open_ch: str, close_ch: str) -> int:
    """String-aware bracket matcher — skips content inside '', "", and `` literals."""
    depth = 0
    i = start
    while i < len(text):
        ch = text[i]
        if ch in ('"', "'", '`'):          # skip string literals
            quote = ch
            i += 1
            while i < len(text):
                if text[i] == '\\':        # escaped char — skip next
                    i += 2
                    continue
                if text[i] == quote:
                    break
                i += 1
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(text)


def _extract_stocks_from_html(html: str) -> list[dict]:
    """
    Flat bidirectional scan within the LAYERS constant only.
    Returns [] if the constant can't be cleanly isolated — caller falls through
    to the faster, more reliable phases-text extraction.
    """
    # Accept several variable names the AI might use
    layers_start = None
    for pat in (
        r'const\s+LAYERS\s*=\s*\[',
        r'const\s+layers\s*=\s*\[',
        r'const\s+STACK\s*=\s*\[',
        r'const\s+stackData\s*=\s*\[',
    ):
        m = re.search(pat, html)
        if m:
            layers_start = m
            break

    if not layers_start:
        return []   # can't isolate data — let phases-text extraction handle it

    arr_end = _bracket_end(html, layers_start.end() - 1, '[', ']')
    search_text = html[layers_start.end() - 1: arr_end]

    ticker_re        = re.compile(r'\bticker\s*:\s*["\x27`]([A-Z]{1,6})["\x27`]')
    name_re          = re.compile(r'\bname\s*:\s*["\x27`]([^"\'`\n]{2,80})["\x27`]')
    stocks_marker_re = re.compile(r'\bstocks\s*:\s*\[')

    stocks: list[dict] = []
    seen: set[str] = set()

    for tk_m in ticker_re.finditer(search_text):
        ticker = tk_m.group(1)
        if ticker in seen:
            continue

        pos = tk_m.start()

        # Stock name: nearest `name:` within ±400 chars (handles both field orderings)
        lo = max(0, pos - 400)
        hi = min(len(search_text), pos + 400)
        window = search_text[lo:hi]
        tk_in_win = pos - lo
        best_name, best_dist = ticker, 10 ** 9
        for nm_m in name_re.finditer(window):
            dist = abs(nm_m.start() - tk_in_win)
            if dist < best_dist:
                best_name = nm_m.group(1).strip()
                best_dist = dist

        # Layer name: last `name:` before the nearest preceding `stocks: [` marker
        prefix = search_text[:pos]
        layer_name = "Unknown"
        sm_list = list(stocks_marker_re.finditer(prefix))
        if sm_list:
            before_stocks = prefix[: sm_list[-1].start()]
            ln_list = list(name_re.finditer(before_stocks))
            if ln_list:
                layer_name = ln_list[-1].group(1).strip()

        seen.add(ticker)
        stocks.append({"ticker": ticker, "name": best_name, "layer": layer_name})

    return stocks


def _extract_tickers_from_phase3(text: str) -> list[dict]:
    """
    Parse Phase 3 output which has the structure:

      ## PHASE 3 — Stock Research Per Layer
      ### Layer 1: Applications & Algorithms
      - **Ticker: IONQ (IonQ)** — description
      - **Ticker: QBTS (D-Wave Quantum)** — description

      ### Layer 2: Quantum Software & SDKs
      - **Ticker: IBM (IBM)** — description

    Extracts (ticker, name, layer) without an LLM call.
    Handles edge cases: IIVI/COHR style (takes last part), foreign tickers (OXIG.L),
    uncertain entries with '?' (skipped), duplicate tickers across layers (first wins).
    """
    stocks: dict[str, dict] = {}

    # Narrow to Phase 3 section if present; otherwise scan full text
    p3 = re.search(r'##\s+PHASE\s+3', text, re.IGNORECASE)
    scan = text[p3.start():] if p3 else text

    # Pattern for the stock entry line — handles both real-world formats:
    #   **Ticker: IONQ (IonQ)**                  ← parentheses style
    #   **Ticker: TDY — Teledyne Technologies**  ← em/en/hyphen dash style
    #   **Ticker: IBM**                           ← ticker only
    ticker_pat = re.compile(
        r'\*\*Ticker:\s*'
        r'([A-Z][A-Z0-9./]{0,8})'                    # group 1: ticker symbol
        r'(?:'
            r'\s*\(([^)?*\n]{1,60})\)'                # group 2: (Company Name)
            r'|'
            r'\s*[—–\-]+\s*([^*\n]+?)(?=\s*\*\*)'    # group 3: — Company Name
        r')?\s*\*\*',
        re.IGNORECASE,
    )

    current_layer = "Unknown"

    for line in scan.splitlines():
        # Layer header: ### Layer 1: Name  OR  ### Layer 1 — Name  OR  ### Name
        lm = re.match(r'^#{2,4}\s+(?:Layer\s*\d+\s*[:—–\-]\s*)?(.+)', line)
        if lm:
            header = lm.group(1).strip()
            # Skip Phase-level headers (e.g. "PHASE 3 — Stock Research Per Layer")
            if re.match(r'PHASE\s*\d', header, re.IGNORECASE):
                continue
            current_layer = header
            continue

        for tm in ticker_pat.finditer(line):
            raw_ticker = tm.group(1).strip()
            raw_name   = (tm.group(2) or tm.group(3) or raw_ticker).strip().rstrip('*').strip()

            # Skip explicitly uncertain entries
            if '?' in raw_ticker or '?' in raw_name:
                continue

            # IIVI/COHR → take last segment; N/A → skip
            if '/' in raw_ticker:
                raw_ticker = raw_ticker.split('/')[-1]
            if raw_ticker in ('NA', 'N', 'A'):
                continue

            if raw_ticker not in stocks:
                stocks[raw_ticker] = {
                    "ticker": raw_ticker,
                    "name":   raw_name,
                    "layer":  current_layer,
                }

    return list(stocks.values())


def _extract_stocks_from_text(notes_text: str, sector: str) -> list[dict]:
    if not config.ANTHROPIC_API_KEY or not notes_text.strip():
        return []
    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    try:
        resp = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=2000,
            messages=[{
                "role": "user",
                "content": (
                    f"Extract every publicly-traded stock ticker mentioned in this "
                    f"{sector} sector research.\n"
                    "Return ONLY a JSON array, no other text:\n"
                    '[{"ticker":"NVDA","name":"NVIDIA Corporation","layer":"GPU Accelerators"}, ...]\n\n'
                    "Rules: only real US-listed tickers, deduplicate by ticker, "
                    "include the component/layer name.\n\n"
                    f"Research text:\n{notes_text[:30000]}"
                ),
            }],
        )
        raw = resp.content[0].text.strip()
        m = re.search(r"\[[\s\S]*\]", raw)
        if m:
            data = json.loads(m.group())
            return [s for s in data if isinstance(s, dict) and s.get("ticker") and s.get("name")]
    except Exception as e:
        print(f"[SectorResearch] Stock text extraction failed: {e}")
    return []
