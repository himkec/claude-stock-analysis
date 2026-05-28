# =============================================================================
# ai/claude_analyst.py — Claude-powered synthesis and narrative generation
# =============================================================================

import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config

import anthropic

_client = None

def _get_client():
    global _client
    if _client is None:
        _client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    return _client


def _fmt(val, suffix="", decimals=2, prefix=""):
    if val is None:
        return "N/A"
    try:
        return f"{prefix}{float(val):.{decimals}f}{suffix}"
    except (TypeError, ValueError):
        return str(val)


def _millions(val):
    if val is None:
        return "N/A"
    try:
        v = float(val)
        if abs(v) >= 1e12:
            return f"${v/1e12:.2f}T"
        if abs(v) >= 1e9:
            return f"${v/1e9:.2f}B"
        if abs(v) >= 1e6:
            return f"${v/1e6:.2f}M"
        return f"${v:,.0f}"
    except (TypeError, ValueError):
        return "N/A"


class ClaudeAnalyst:

    # ── Full Stock Analysis ───────────────────────────────────────────────────

    def generate_full_analysis(
        self,
        ticker: str,
        fundamental:    dict,
        technical:      dict,
        sentiment:      dict,
        news_headlines: list[str],
        reddit_summary: str,
        sec_filings:    dict,
        peer_comparison: list = None,
    ) -> dict:
        """
        Sends all structured data to Claude and returns:
          {
            "narrative":        str,   # Full markdown analysis
            "verdict":          str,   # Strong Buy / Accumulate / Hold / Reduce / Avoid
            "one_line":         str,   # One-sentence summary
            "key_risks":        list,  # Top 3 risk strings
            "sentiment_narrative": str # What the market is saying
          }
        """
        prompt = self._build_prompt(
            ticker, fundamental, technical, sentiment,
            news_headlines, reddit_summary, sec_filings,
            peer_comparison or []
        )

        try:
            response = _get_client().messages.create(
                model=config.CLAUDE_MODEL,
                max_tokens=config.CLAUDE_MAX_TOKENS,
                messages=[{"role": "user", "content": prompt}],
            )
            raw = response.content[0].text
        except Exception as exc:
            print(f"[Claude] API error for {ticker}: {exc}")
            return {
                "narrative": f"Analysis unavailable: {exc}",
                "verdict": "N/A",
                "one_line": "Analysis failed.",
                "key_risks": [],
                "sentiment_narrative": "",
            }

        return self._parse_response(raw)

    # ── Sentiment Narrative (separate lighter call) ───────────────────────────

    def generate_sentiment_narrative(
        self,
        ticker: str,
        sentiment: dict,
        headlines: list[str],
        reddit_summary: str,
    ) -> str:
        """Generate a focused 'what the market is saying' paragraph."""
        headlines_text = "\n".join(f"- {h}" for h in headlines[:8]) or "None available."
        prompt = f"""
You are a market sentiment analyst. Summarize what the market narrative is around {ticker}
based on the data below. Write 2–3 sentences. Be specific and direct.

Sentiment Score: {sentiment.get('composite_score', 0):+.3f} ({sentiment.get('composite_label', 'neutral').upper()})
Sample Size: {sentiment.get('total_samples', 0)} articles/posts

By Source:
- News RSS:  {sentiment.get('by_source', {}).get('news_rss', {}).get('label', 'N/A')} (score: {sentiment.get('by_source', {}).get('news_rss', {}).get('score', 0):+.3f})
- Reddit:    {sentiment.get('by_source', {}).get('reddit',  {}).get('label', 'N/A')} (score: {sentiment.get('by_source', {}).get('reddit',  {}).get('score', 0):+.3f})
- FMP News:  {sentiment.get('by_source', {}).get('fmp_news',{}).get('label', 'N/A')} (score: {sentiment.get('by_source', {}).get('fmp_news',{}).get('score', 0):+.3f})

Recent Headlines:
{headlines_text}

Top Reddit Pulse:
{reddit_summary[:600]}
"""
        try:
            response = _get_client().messages.create(
                model="claude-haiku-4-5-20251001",   # cheaper for this sub-task
                max_tokens=300,
                messages=[{"role": "user", "content": prompt}],
            )
            return response.content[0].text.strip()
        except Exception as exc:
            return f"Sentiment narrative unavailable: {exc}"

    # ── Prompt Builder ────────────────────────────────────────────────────────

    def _build_prompt(
        self,
        ticker, fundamental, technical, sentiment,
        news_headlines, reddit_summary, sec_filings,
        peer_comparison
    ) -> str:
        f = fundamental
        t = technical
        s = sentiment

        recent_8k    = sec_filings.get("8-K",  [])[:3]
        recent_10k   = sec_filings.get("10-K", [])[:1]
        insiders     = sec_filings.get("form4_insiders", [])[:3]
        earnings_pr  = sec_filings.get("latest_earnings_pr", "")

        def filing_lines(filings):
            if not filings:
                return "  None available."
            return "\n".join(f"  [{fl.get('date','?')}] {fl.get('document','?')} — {fl.get('url','')}"
                             for fl in filings)

        def _na(v, suffix="", prefix="", decimals=2):
            if v is None:
                return "N/A"
            try:
                return f"{prefix}{float(v):.{decimals}f}{suffix}"
            except (TypeError, ValueError):
                return str(v)

        headlines_text = "\n".join(f"  - {h}" for h in news_headlines[:10]) or "  None available."

        # Peer comparison table
        peer_lines = "  None available."
        if peer_comparison:
            header = f"  {'Ticker':<8} {'P/E':>6} {'P/S':>6} {'EV/EBITDA':>10} {'Gross Mgn':>10} {'Net Mgn':>9}"
            rows = []
            for p in peer_comparison:
                rows.append(
                    f"  {p['symbol']:<8} {_na(p.get('pe_ratio'), decimals=1):>6} "
                    f"{_na(p.get('ps_ratio'), decimals=1):>6} "
                    f"{_na(p.get('ev_ebitda'), decimals=1):>10} "
                    f"{_na(p.get('gross_margin'), suffix='%', decimals=1):>10} "
                    f"{_na(p.get('net_margin'), suffix='%', decimals=1):>9}"
                )
            peer_lines = header + "\n" + "\n".join(rows)

        # Graham / Altman / Magic Formula / Earnings Quality
        gn   = f.get('graham_number')
        gn_s = f"${_na(gn)} ({_na(f.get('graham_vs_price_pct'), suffix='%')} vs price)" if gn else "N/A (negative EPS or BV)"
        az   = f.get('altman_z_score')
        az_s = f"{_na(az)} — {f.get('altman_zone','N/A').upper()} zone" if az else "N/A"
        div_line = (f"Yield {_na(f.get('dividend_yield_pct'), suffix='%')}, "
                    f"Payout {_na(f.get('dividend_payout_pct'), suffix='%')}, "
                    f"{f.get('dividend_consecutive_growth',0)} yrs consecutive growth")

        prompt = f"""
You are a senior equity analyst. Analyse {ticker} ({f.get('company_name','')})
using the structured data below and write a professional investment analysis.

══════════════════════════════════════════════════════════════════
COMPANY OVERVIEW
══════════════════════════════════════════════════════════════════
Sector:      {f.get('sector','N/A')}
Industry:    {f.get('industry','N/A')}
Market Cap:  {_millions(f.get('market_cap'))}
Price:       ${_fmt(f.get('current_price'))}
DCF Value:   ${_fmt(f.get('dcf_value'))} ({_fmt(f.get('dcf_upside_pct'), suffix='%')} upside/downside)
Graham Number: {gn_s}
Altman Z-Score: {az_s}

══════════════════════════════════════════════════════════════════
FUNDAMENTAL DATA
══════════════════════════════════════════════════════════════════
Revenue Growth (YoY):   {_fmt(f.get('revenue_growth_pct'), suffix='%')}
EPS Growth (YoY):       {_fmt(f.get('eps_growth_pct'),     suffix='%')}
Gross Margin:           {_fmt(f.get('gross_margin_pct'),   suffix='%')}
Operating Margin:       {_fmt(f.get('operating_margin_pct'), suffix='%')} (trend: {f.get('margin_trend','N/A')})
Net Margin:             {_fmt(f.get('net_margin_pct'),     suffix='%')}
FCF Margin:             {_fmt(f.get('fcf_margin_pct'),     suffix='%')}
R&D % of Revenue:       {_fmt(f.get('rd_pct'), suffix='%')}

P/E Ratio (TTM):        {_fmt(f.get('pe_ratio'))}x  ← trailing 12-month actual earnings
Forward P/E (Run Rate): {_fmt(f.get('forward_pe'))}x  ← most recent quarter EPS × 4{' ⚠ seasonal quarter — treat with caution' if f.get('forward_pe_seasonal_flag') else ''}
P/B Ratio:              {_fmt(f.get('pb_ratio'))}
P/S Ratio:              {_fmt(f.get('ps_ratio'))}
EV/EBITDA:              {_fmt(f.get('ev_ebitda'))}
PEG Ratio:              {_fmt(f.get('peg_ratio'))}

ROE:                    {_fmt(f.get('roe_pct'),  suffix='%')}
ROA:                    {_fmt(f.get('roa_pct'),  suffix='%')}
ROIC:                   {_fmt(f.get('roic_pct'), suffix='%')}

Current Ratio:          {_fmt(f.get('current_ratio'))}
Debt/Equity:            {_fmt(f.get('debt_equity'))}
Interest Coverage:      {_fmt(f.get('interest_coverage'))}x
Net Debt:               {_millions(f.get('net_debt'))}

Piotroski F-Score:      {f.get('piotroski_score', 'N/A')}/9
Insider Activity:       {f.get('insider_activity','N/A')}
Next Earnings:          {f.get('next_earnings','N/A')}
Share Dilution Trend:   {f.get('dilution_trend','N/A')}

Magic Formula (Greenblatt):
  Earnings Yield:       {_na(f.get('magic_earnings_yield_pct'), suffix='%')}
  Return on Capital:    {_na(f.get('magic_roc_pct'), suffix='%')}

Earnings Quality:
  Accrual Ratio:        {_na(f.get('accrual_ratio_pct'), suffix='%')} (lower/negative = higher quality)
  Cash Conversion:      {_na(f.get('cash_conversion'))}x (>1.0 = strong; CFO > Net Income)

Dividends:              {div_line if f.get('pays_dividend') else 'Does not pay a dividend'}

══════════════════════════════════════════════════════════════════
PEER COMPARISON
══════════════════════════════════════════════════════════════════
{ticker} vs peers:
{peer_lines}

══════════════════════════════════════════════════════════════════
TECHNICAL ANALYSIS
══════════════════════════════════════════════════════════════════
Trend:                  {t.get('trend','N/A').replace('_',' ').title()}
RSI({config.RSI_PERIOD}):               {_fmt(t.get('rsi'))} ({t.get('rsi_signal','N/A')})
MACD:                   {'Bullish crossover' if t.get('macd_bullish') else 'Bearish crossover'}
  MACD Line:            {_fmt(t.get('macd_line'))}
  Signal Line:          {_fmt(t.get('macd_signal_line'))}
  Histogram:            {_fmt(t.get('macd_histogram'))}

SMA50:                  ${_fmt(t.get('sma50'))} ({_fmt(t.get('price_vs_sma50_pct'), suffix='%')} vs price)
SMA200:                 ${_fmt(t.get('sma200'))} ({_fmt(t.get('price_vs_sma200_pct'), suffix='%')} vs price)
{'GOLDEN CROSS active' if t.get('golden_cross') else 'DEATH CROSS active' if t.get('death_cross') else 'No cross signal'}

Bollinger Bands:        Position: {t.get('bb_position','N/A')} | Width: {_fmt(t.get('bb_width_pct'), suffix='%')}
ATR (volatility):       {_fmt(t.get('atr'))} ({_fmt(t.get('atr_pct'), suffix='%')} of price)
Volume:                 {t.get('volume_signal','N/A').replace('_',' ')} (ratio vs 20-day avg: {_fmt(t.get('volume_ratio'))}x)

52-Week High:           ${_fmt(t.get('week52_high'))} ({_fmt(t.get('pct_from_52w_high'), suffix='%')} from current)
52-Week Low:            ${_fmt(t.get('week52_low'))}  ({_fmt(t.get('pct_from_52w_low'),  suffix='%')} from current)

══════════════════════════════════════════════════════════════════
SENTIMENT ANALYSIS
══════════════════════════════════════════════════════════════════
Composite Sentiment:    {s.get('composite_label','N/A').upper()} (score: {s.get('composite_score', 0):+.3f})
Total Data Points:      {s.get('total_samples', 0)} articles/posts

By Source:
  News RSS:   {s.get('by_source',{}).get('news_rss',{}).get('label','N/A')} | score: {s.get('by_source',{}).get('news_rss',{}).get('score', 0):+.3f} | n={s.get('by_source',{}).get('news_rss',{}).get('sample_size', 0)}
  Reddit:     {s.get('by_source',{}).get('reddit',{}).get('label','N/A')}   | score: {s.get('by_source',{}).get('reddit',{}).get('score', 0):+.3f}   | n={s.get('by_source',{}).get('reddit',{}).get('sample_size', 0)}
  FMP News:   {s.get('by_source',{}).get('fmp_news',{}).get('label','N/A')} | score: {s.get('by_source',{}).get('fmp_news',{}).get('score', 0):+.3f} | n={s.get('by_source',{}).get('fmp_news',{}).get('sample_size', 0)}

Recent Headlines:
{headlines_text}

Reddit Pulse (top posts this week):
{reddit_summary[:800] if reddit_summary else '  None available.'}

══════════════════════════════════════════════════════════════════
SEC FILINGS (EDGAR)
══════════════════════════════════════════════════════════════════
Recent 8-K (material events):
{filing_lines(recent_8k)}

Most Recent 10-K (annual report):
{filing_lines(recent_10k)}

Recent Form 4 (insider transactions):
{filing_lines(insiders)}
{'%s' % ('''
══════════════════════════════════════════════════════════════════
LATEST EARNINGS PRESS RELEASE (most recent quarter)
══════════════════════════════════════════════════════════════════
''' + earnings_pr[:5000] if earnings_pr else '')}
══════════════════════════════════════════════════════════════════
YOUR ANALYSIS — REQUIRED OUTPUT FORMAT
══════════════════════════════════════════════════════════════════
Write your analysis using EXACTLY this structure (use the section headers as shown):

## Business & Financial Health
[2–3 sentences on business quality, financial strength, notable trends]

## Valuation
[Assessment vs peers and historical norms. Comment on DCF, Graham Number, and Magic Formula. Is it cheap, fair, or expensive?]

## Technical Setup
[Trend, momentum, key levels, what the chart is saying]

## Market Sentiment
[What news + social signals suggest. Note if sentiment diverges from fundamentals]

## Key Risks
1. [Risk 1]
2. [Risk 2]
3. [Risk 3]

## Fisher 15-Point Assessment
[Score each of Philip Fisher's 15 criteria as PASS (1) or FAIL (0) based on the data above.
Use this exact format for each line:
F01 Large market potential: PASS/FAIL — [one-line reason]
F02 R&D commitment ({_fmt(f.get('rd_pct'), suffix='%')} of revenue): PASS/FAIL — [one-line reason]
F03 R&D effectiveness: PASS/FAIL — [one-line reason]
F04 Sales organization quality: PASS/FAIL — [one-line reason]
F05 Worthwhile profit margins: PASS/FAIL — [one-line reason]
F06 Improving margins ({f.get('margin_trend','N/A')}): PASS/FAIL — [one-line reason]
F07 Labor relations: PASS/FAIL — [one-line reason]
F08 Executive relations: PASS/FAIL — [one-line reason]
F09 Management depth: PASS/FAIL — [one-line reason]
F10 Cost controls: PASS/FAIL — [one-line reason]
F11 Competitive moat: PASS/FAIL — [one-line reason]
F12 Long-range profit outlook: PASS/FAIL — [one-line reason]
F13 No dilution risk ({f.get('dilution_trend','N/A')}): PASS/FAIL — [one-line reason]
F14 Management transparency: PASS/FAIL — [one-line reason]
F15 Management integrity: PASS/FAIL — [one-line reason]
Fisher Score: X/15]

## Verdict
[ONE of: Strong Buy | Accumulate | Hold | Reduce | Avoid]
[One sentence rationale]

## One-Line Summary
[Single sentence a fund manager would say at morning meeting]

Be direct, specific, and use the data. No generic disclaimers.
"""
        return prompt.strip()

    # ── Response Parser ───────────────────────────────────────────────────────

    def _parse_response(self, raw: str) -> dict:
        """Extract structured fields from Claude's markdown response."""
        import re

        def extract_section(text, header):
            pattern = rf"##\s+{re.escape(header)}\s*\n(.*?)(?=\n##\s|\Z)"
            match = re.search(pattern, text, re.DOTALL | re.IGNORECASE)
            return match.group(1).strip() if match else ""

        risks_text = extract_section(raw, "Key Risks")
        risks = []
        for line in risks_text.split("\n"):
            line = line.strip()
            if line and (line[0].isdigit() or line.startswith("-")):
                cleaned = line.lstrip("0123456789.-) ").strip()
                if cleaned:
                    risks.append(cleaned)

        verdict_text = extract_section(raw, "Verdict")
        verdict_line = verdict_text.split("\n")[0].strip() if verdict_text else "N/A"
        for v in ["Strong Buy", "Accumulate", "Hold", "Reduce", "Avoid"]:
            if v.lower() in verdict_line.lower():
                verdict = v
                break
        else:
            verdict = verdict_line[:20]

        # Fisher 15-point parsing
        fisher_text = extract_section(raw, "Fisher 15-Point Assessment")
        fisher_points = []
        fisher_score = 0
        fisher_total = 15
        for line in fisher_text.split("\n"):
            m = re.match(r"F(\d{2})\s+(.+?):\s*(PASS|FAIL)\s*[—–-]\s*(.*)", line.strip(), re.IGNORECASE)
            if m:
                passed = m.group(3).upper() == "PASS"
                fisher_points.append({
                    "num":    int(m.group(1)),
                    "label":  m.group(2).strip(),
                    "passed": passed,
                    "reason": m.group(4).strip(),
                })
                if passed:
                    fisher_score += 1
        # Also try to read explicit "Fisher Score: X/15" line
        score_match = re.search(r"Fisher Score:\s*(\d+)\s*/\s*15", fisher_text, re.IGNORECASE)
        if score_match:
            fisher_score = int(score_match.group(1))

        return {
            "narrative":           raw,
            "verdict":             verdict,
            "one_line":            extract_section(raw, "One-Line Summary"),
            "key_risks":           risks[:3],
            "business_health":     extract_section(raw, "Business & Financial Health"),
            "valuation":           extract_section(raw, "Valuation"),
            "technical_narrative": extract_section(raw, "Technical Setup"),
            "sentiment_narrative": extract_section(raw, "Market Sentiment"),
            "fisher_score":        fisher_score,
            "fisher_total":        fisher_total,
            "fisher_points":       fisher_points,
            "fisher_narrative":    fisher_text,
        }
