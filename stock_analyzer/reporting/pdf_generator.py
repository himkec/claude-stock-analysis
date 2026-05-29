# =============================================================================
# reporting/pdf_generator.py — WeasyPrint PDF generation from Jinja2 template
# =============================================================================

import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config

from jinja2 import Environment, FileSystemLoader

try:
    import weasyprint
    WEASYPRINT_AVAILABLE = True
except ImportError:
    WEASYPRINT_AVAILABLE = False
    print("[PDF] weasyprint not installed — saving HTML only.")


TEMPLATE_DIR = Path(__file__).parent / "templates"
REPORTS_DIR  = Path(config.REPORTS_DIR)


def _millions(val):
    if val is None:
        return "N/A"
    try:
        v = float(val)
        if abs(v) >= 1e12: return f"${v/1e12:.2f}T"
        if abs(v) >= 1e9:  return f"${v/1e9:.2f}B"
        if abs(v) >= 1e6:  return f"${v/1e6:.2f}M"
        return f"${v:,.0f}"
    except (TypeError, ValueError):
        return "N/A"


def _interpret(metric: str, value) -> dict:
    """
    Returns {"label": str, "cls": str, "context": str} for a given metric + value.
    cls is one of: interp-great / interp-good / interp-ok / interp-warn / interp-bad / interp-na
    """
    na = {"label": "No Data", "cls": "interp-na", "context": ""}
    if value is None:
        return na
    try:
        v = float(value)
    except (TypeError, ValueError):
        return na

    def r(label, cls, context):
        return {"label": label, "cls": cls, "context": context}

    if metric == "pe":
        if v <= 0:    return r("Negative EPS",   "interp-na",   "Company is currently unprofitable.")
        if v < 10:    return r("Very Cheap",      "interp-great","Unusually low — could signal a bargain or a problem worth investigating.")
        if v < 20:    return r("Cheap",           "interp-good", "Below the typical market average of ~20x — attractive pricing.")
        if v < 30:    return r("Fair Value",       "interp-ok",   "In line with market norms. 15–25x is considered fair for most companies.")
        if v < 40:    return r("Elevated",         "interp-warn", "Above average — the market expects above-average growth to justify this.")
        if v < 60:    return r("Expensive",        "interp-warn", "Priced for significant growth. Leaves little room for disappointment.")
        return             r("Very Expensive",  "interp-bad",  "Priced for perfection. Any miss on earnings can cause a sharp drop.")

    if metric == "pb":
        if v < 1:     return r("Below Book Value","interp-great","Trading below net asset value — potential deep value opportunity.")
        if v < 2:     return r("Modest Premium",  "interp-good", "Small premium to assets — conservative valuation.")
        if v < 5:     return r("Fair Premium",    "interp-ok",   "Normal for quality companies with strong earnings power.")
        if v < 10:    return r("High Premium",    "interp-warn", "Investors are paying a large premium for brand/moat. Needs high ROE.")
        return             r("Very High",       "interp-bad",  "Extremely high — only justified by exceptional and durable returns.")

    if metric == "ps":
        if v < 1:     return r("Very Cheap",      "interp-great","Trading below 1x revenue — rare for profitable businesses.")
        if v < 3:     return r("Fair Value",       "interp-good", "1–3x is a reasonable range for most companies.")
        if v < 6:     return r("Premium",          "interp-ok",   "Typical for high-growth or high-margin businesses like SaaS.")
        if v < 10:    return r("High",             "interp-warn", "Requires strong and sustained revenue growth to justify.")
        return             r("Very High",       "interp-bad",  "Priced for rapid expansion. High risk if growth slows.")

    if metric == "ev_ebitda":
        if v < 6:     return r("Very Cheap",      "interp-great","Well below the market average of ~12x. Could signal undervaluation.")
        if v < 10:    return r("Cheap",           "interp-good", "Below average — attractive relative to operating earnings.")
        if v < 16:    return r("Fair Value",       "interp-ok",   "8–15x is considered normal for most established companies.")
        if v < 25:    return r("Elevated",         "interp-warn", "Above average — priced for growth or scarcity.")
        return             r("Expensive",       "interp-bad",  "Very high — typical only for hypergrowth or monopoly-like businesses.")

    if metric == "forward_pe":
        if v <= 0:    return r("Negative EPS",   "interp-na",   "Company is currently unprofitable on a forward basis.")
        if v < 10:    return r("Very Cheap",      "interp-great","Under 10x forward earnings — pricing in little or no growth premium.")
        if v < 15:    return r("Cheap",           "interp-good", "Below 15x forward — attractive for a quality business with growth.")
        if v < 22:    return r("Fair Value",       "interp-ok",   "15–22x is a reasonable range for established profitable companies.")
        if v < 30:    return r("Elevated",         "interp-warn", "Above average — market expects strong earnings growth ahead.")
        if v < 45:    return r("Expensive",        "interp-warn", "Requires consistent delivery on growth expectations.")
        return             r("Very Expensive",  "interp-bad",  "Priced for exceptional growth; any earnings miss risks a sharp de-rating.")

    if metric == "peg":
        if v <= 0:    return r("N/A (neg. growth)","interp-na", "PEG is not meaningful when earnings are shrinking.")
        if v < 0.5:   return r("Deeply Undervalued","interp-great","PEG below 0.5 — growth is not priced in at all. Rare and attractive.")
        if v < 1.0:   return r("Undervalued",      "interp-good", "Under 1.0 = paying less than the growth rate. Historically a buy signal.")
        if v < 1.5:   return r("Fair Value",        "interp-ok",   "PEG of 1.0 means price matches growth. Around 1.0–1.5 is fair.")
        if v < 2.0:   return r("Slightly Expensive","interp-warn", "Paying a modest premium above the growth rate.")
        return              r("Expensive",        "interp-bad",  "Overpaying significantly relative to growth. High risk of re-rating.")

    if metric == "roe":
        if v < 5:     return r("Weak",             "interp-bad",  "Low returns on shareholders' money. Below the cost of equity.")
        if v < 10:    return r("Below Average",    "interp-warn", "Marginally profitable use of equity. Market average is ~12–15%.")
        if v < 15:    return r("Average",          "interp-ok",   "In line with the broad market average.")
        if v < 25:    return r("Strong",           "interp-good", "Efficient use of equity — management is creating real value.")
        return             r("Exceptional",     "interp-great","Top-tier efficiency. Companies sustaining >25% ROE are rare gems.")

    if metric == "roic":
        if v < 5:     return r("Weak",             "interp-bad",  "Returns don't cover the cost of capital. Value is being destroyed.")
        if v < 10:    return r("Average",          "interp-ok",   "Barely covers the cost of capital (~8–10% for most companies).")
        if v < 20:    return r("Strong",           "interp-good", "Comfortably above the cost of capital — value is being created.")
        return             r("Exceptional",     "interp-great","Rare. Companies with sustained high ROIC tend to compound wealth.")

    if metric == "roa":
        if v < 2:     return r("Weak",             "interp-bad",  "Very low returns on assets. Common in asset-heavy industries.")
        if v < 5:     return r("Average",          "interp-ok",   "Typical for capital-intensive businesses like manufacturing.")
        if v < 10:    return r("Good",             "interp-good", "Above average — assets are being used productively.")
        return             r("Excellent",       "interp-great","High asset efficiency. Common in software and capital-light businesses.")

    if metric == "gross_margin":
        if v < 20:    return r("Low",              "interp-warn", "Thin margins — typical for retail or commodity businesses.")
        if v < 40:    return r("Moderate",         "interp-ok",   "Normal for manufacturing. Limited pricing power.")
        if v < 60:    return r("Good",             "interp-good", "Solid margins — indicates some competitive advantage.")
        if v < 80:    return r("High",             "interp-great","Strong pricing power and competitive moat.")
        return             r("Exceptional",     "interp-great","Software/platform-level margins. Highly scalable business model.")

    if metric == "net_margin":
        if v < 0:     return r("Loss-Making",      "interp-bad",  "Company is spending more than it earns. Watch cash burn.")
        if v < 5:     return r("Thin",             "interp-warn", "Slim profitability. Vulnerable to cost increases or revenue dips.")
        if v < 10:    return r("Average",          "interp-ok",   "In line with broad market averages.")
        if v < 20:    return r("Good",             "interp-good", "Above-average profitability. Indicates operating efficiency.")
        return             r("Excellent",       "interp-great","Top-tier margins. Company converts most revenue into profit.")

    if metric == "op_margin":
        if v < 0:     return r("Operating Loss",   "interp-bad",  "Core operations are losing money — a serious concern.")
        if v < 8:     return r("Low",              "interp-warn", "Thin operating margins leave little buffer for surprises.")
        if v < 15:    return r("Decent",           "interp-ok",   "Reasonable operating efficiency.")
        if v < 25:    return r("Strong",           "interp-good", "Strong operating leverage — growing revenue flows to profit.")
        return             r("Excellent",       "interp-great","Exceptional operating efficiency. Best-in-class cost control.")

    if metric == "fcf_margin":
        if v < 0:     return r("Negative FCF",     "interp-bad",  "Burning cash. Fine for early-stage growth; concern for mature companies.")
        if v < 5:     return r("Weak",             "interp-warn", "Limited free cash generation relative to revenue.")
        if v < 10:    return r("Decent",           "interp-ok",   "Generating meaningful free cash. Can fund growth or buybacks.")
        if v < 20:    return r("Strong",           "interp-good", "Healthy cash generation — the fuel for dividends and buybacks.")
        return             r("Excellent",       "interp-great","Cash machine. Very high FCF margin is a hallmark of great businesses.")

    if metric == "current_ratio":
        if v < 0.8:   return r("Concerning",       "interp-bad",  "Current liabilities exceed current assets — liquidity risk.")
        if v < 1.2:   return r("Tight",            "interp-warn", "Barely covering short-term obligations. Watch closely.")
        if v < 2.0:   return r("Healthy",          "interp-good", "Comfortable liquidity. Can meet short-term obligations.")
        return             r("Very Strong",     "interp-great","Ample short-term liquidity. No near-term cash flow concerns.")

    if metric == "debt_equity":
        if v < 0.3:   return r("Conservative",     "interp-great","Minimal debt. Very low financial risk.")
        if v < 0.7:   return r("Modest",           "interp-good", "Low leverage — manageable and healthy.")
        if v < 1.5:   return r("Moderate",         "interp-ok",   "Standard leverage for most established companies.")
        if v < 3.0:   return r("High",             "interp-warn", "Significant leverage. Watch earnings stability and interest coverage.")
        return             r("Very High",       "interp-bad",  "Heavy debt load. Vulnerable to rising rates or an earnings drop.")

    if metric == "interest_cov":
        if v < 1.5:   return r("Dangerous",        "interp-bad",  "Barely covers interest. High risk of distress if earnings dip.")
        if v < 3:     return r("Tight",            "interp-warn", "Covering interest, but limited margin of safety.")
        if v < 6:     return r("Adequate",         "interp-ok",   "Comfortably covering interest payments.")
        if v < 12:    return r("Strong",           "interp-good", "Well-covered. Debt is not a concern at current earnings.")
        return             r("Very Strong",     "interp-great","Exceptional coverage — debt payments are trivial relative to earnings.")

    if metric == "dcf_upside":
        if v < -30:   return r("Significantly Overvalued","interp-bad",  "Trading >30% above estimated intrinsic value.")
        if v < -10:   return r("Overvalued",        "interp-warn", "Trading above estimated fair value. Limited margin of safety.")
        if v < 10:    return r("Near Fair Value",   "interp-ok",   "Price is close to estimated intrinsic value.")
        if v < 30:    return r("Undervalued",       "interp-good", "Trading below estimated fair value — provides a margin of safety.")
        return             r("Significantly Undervalued","interp-great","Large discount to intrinsic value — attractive risk/reward.")

    if metric == "graham_upside":
        if v < -30:   return r("Well Above Graham", "interp-bad",  "Price significantly exceeds Graham's conservative fair value.")
        if v < -10:   return r("Above Graham",      "interp-warn", "Trading above Ben Graham's estimated fair value.")
        if v < 10:    return r("Near Graham Value", "interp-ok",   "Price is close to Graham's intrinsic value estimate.")
        if v < 30:    return r("Below Graham",      "interp-good", "Trading below Graham's fair value — a classic value signal.")
        return             r("Well Below Graham","interp-great","Deep discount to Graham Number — very attractive to value investors.")

    if metric == "altman":
        if v < 1.81:  return r("Distress Zone",    "interp-bad",  "Score below 1.81 — elevated risk of financial distress.")
        if v < 2.99:  return r("Grey Zone",        "interp-warn", "Score 1.81–2.99 — uncertain. Monitor financial health closely.")
        return             r("Safe Zone",        "interp-great","Score above 2.99 — financially healthy, low bankruptcy risk.")

    if metric == "piotroski":
        if v <= 3:    return r("Weak (0–3)",        "interp-bad",  "Multiple financial red flags. Avoid or sell short candidates.")
        if v <= 6:    return r("Average (4–6)",     "interp-ok",   "Mixed signals. Neither clearly strong nor weak.")
        return             r("Strong (7–9)",     "interp-great","Passes most financial health checks. Fundamentally solid.")

    if metric == "fisher":
        if v <= 7:    return r("Low Quality",       "interp-bad",  "Fails many of Fisher's 15 quality criteria.")
        if v <= 11:   return r("Good Quality",      "interp-ok",   "Meets most key quality criteria. Solid but not exceptional.")
        return             r("Exceptional",     "interp-great","Passes nearly all 15 criteria. Rare, high-quality compounder.")

    if metric == "rsi":
        if v < 30:    return r("Oversold",          "interp-good", "RSI below 30 — potential buying opportunity as selling may be overdone.")
        if v < 50:    return r("Neutral-Weak",      "interp-ok",   "Momentum is below midpoint — mild bearish lean.")
        if v < 70:    return r("Neutral-Strong",    "interp-ok",   "Healthy momentum range. No extreme signals.")
        return             r("Overbought",       "interp-warn", "RSI above 70 — stock may be due for a pullback. Risk of profit-taking.")

    if metric == "div_yield":
        if v <= 0:    return r("No Dividend",       "interp-na",   "Company reinvests all profits. Common for high-growth companies.")
        if v < 1:     return r("Token Yield",       "interp-ok",   "Minimal income. Mainly signals commitment to returning capital.")
        if v < 2.5:   return r("Modest Yield",      "interp-ok",   "Below-average but growing. Prioritises capital appreciation.")
        if v < 4.5:   return r("Attractive Yield",  "interp-good", "Above-average income return — appealing for income investors.")
        return             r("High Yield",       "interp-warn", "Unusually high — verify it is sustainable and not a yield trap.")

    if metric == "payout":
        if v < 0:     return r("No Dividend",       "interp-na",   "")
        if v < 30:    return r("Very Safe",         "interp-great","Low payout — dividend is very well covered by earnings.")
        if v < 55:    return r("Safe",              "interp-good", "Moderate payout — well covered. Room to grow the dividend.")
        if v < 75:    return r("Adequate",          "interp-ok",   "Getting higher but still sustainable if earnings are stable.")
        return             r("Stretched",        "interp-warn", "High payout — little room for earnings shortfalls. Monitor carefully.")

    if metric == "cash_conv":
        if v is None or v == 0: return na
        if v < 0.5:   return r("Poor Quality",      "interp-bad",  "CFO well below net income — earnings may be inflated by accruals.")
        if v < 0.8:   return r("Below Average",     "interp-warn", "Cash generation lagging reported earnings. Worth investigating.")
        if v < 1.2:   return r("Good Quality",      "interp-good", "Cash flow closely tracks reported earnings — healthy signal.")
        return             r("Excellent Quality","interp-great","CFO exceeds net income — earnings are conservative and high quality.")

    if metric == "accrual":
        if v is None: return na
        if v > 10:    return r("Poor Quality",      "interp-bad",  "Large accruals gap — reported earnings may overstate cash reality.")
        if v > 3:     return r("Below Average",     "interp-warn", "Moderate accruals. Keep an eye on cash conversion trends.")
        if v > -3:    return r("Good Quality",      "interp-good", "Accruals are low — earnings are well supported by cash flow.")
        return             r("Excellent Quality","interp-great","Negative accruals mean cash earnings exceed reported earnings.")

    return na


def _verdict_css_class(verdict: str) -> str:
    mapping = {
        "Strong Buy": "strong-buy",
        "Accumulate": "accumulate",
        "Hold":       "hold",
        "Reduce":     "reduce",
        "Avoid":      "avoid",
    }
    return mapping.get(verdict, "hold")


class PDFGenerator:

    def __init__(self):
        self.env = Environment(loader=FileSystemLoader(str(TEMPLATE_DIR)))
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    def generate(self, result: dict) -> str:
        """
        Render report to PDF (or HTML fallback).
        Returns the file path of the saved report.
        """
        ticker      = result["ticker"]
        fundamental = result["fundamental"]
        technical   = result["technical"]
        sentiment   = result["sentiment"]
        sec_filings = result["sec_filings"]
        analysis    = result["analysis"]
        generated   = datetime.now().strftime("%Y-%m-%d %H:%M")

        peer_comparison = result.get("peer_comparison", [])

        def _fmt_pct(v, decimals=1):
            if v is None:
                return "N/A"
            try:
                return f"{float(v):.{decimals}f}%"
            except (TypeError, ValueError):
                return "N/A"

        def _fmt_x(v, decimals=1):
            if v is None:
                return "N/A"
            try:
                return f"{float(v):.{decimals}f}x"
            except (TypeError, ValueError):
                return "N/A"

        template_vars = {
            "ticker":           ticker,
            "fundamental":      fundamental,
            "technical":        technical,
            "sentiment":        sentiment,
            "sec_filings":      sec_filings,
            "analysis":         analysis,
            "peer_comparison":  peer_comparison,
            "generated_at":     generated,
            "market_cap_fmt":   _millions(fundamental.get("market_cap")),
            "net_debt_fmt":     _millions(fundamental.get("net_debt")),
            "graham_fmt":       f"${fundamental.get('graham_number'):.2f}" if fundamental.get("graham_number") else "N/A",
            "dcf_fmt":          f"${fundamental.get('dcf_value'):.2f}" if fundamental.get("dcf_value") else "N/A",
            "verdict_class":    _verdict_css_class(analysis.get("verdict", "Hold")),
            "rsi_period":       config.RSI_PERIOD,
            "fmt_pct":          _fmt_pct,
            "fmt_x":            _fmt_x,
            "millions":         _millions,
            "interpret":        _interpret,
            "entry_signal":     result.get("entry_signal"),
        }

        template = self.env.get_template("report.html")
        html_str = template.render(**template_vars)

        date_str  = datetime.now().strftime("%Y%m%d_%H%M")
        base_name = f"{ticker}_{date_str}"

        if WEASYPRINT_AVAILABLE:
            pdf_path = REPORTS_DIR / f"{base_name}.pdf"
            weasyprint.HTML(string=html_str).write_pdf(str(pdf_path))
            return str(pdf_path)
        else:
            html_path = REPORTS_DIR / f"{base_name}.html"
            html_path.write_text(html_str, encoding="utf-8")
            print(f"[PDF] Saved as HTML (install weasyprint for PDF): {html_path}")
            return str(html_path)

    def _build_html(self, result: dict) -> str:
        """Return the rendered HTML string for a single result (used by consolidated)."""
        ticker      = result["ticker"]
        fundamental = result["fundamental"]
        technical   = result["technical"]
        sentiment   = result["sentiment"]
        sec_filings = result["sec_filings"]
        analysis    = result["analysis"]
        generated   = datetime.now().strftime("%Y-%m-%d %H:%M")

        def _fmt_pct(v, decimals=1):
            if v is None: return "N/A"
            try: return f"{float(v):.{decimals}f}%"
            except: return "N/A"

        def _fmt_x(v, decimals=1):
            if v is None: return "N/A"
            try: return f"{float(v):.{decimals}f}x"
            except: return "N/A"

        template_vars = {
            "ticker":           ticker,
            "fundamental":      fundamental,
            "technical":        technical,
            "sentiment":        sentiment,
            "sec_filings":      sec_filings,
            "analysis":         analysis,
            "peer_comparison":  result.get("peer_comparison", []),
            "generated_at":     generated,
            "market_cap_fmt":   _millions(fundamental.get("market_cap")),
            "net_debt_fmt":     _millions(fundamental.get("net_debt")),
            "graham_fmt":       f"${fundamental.get('graham_number'):.2f}" if fundamental.get("graham_number") else "N/A",
            "dcf_fmt":          f"${fundamental.get('dcf_value'):.2f}" if fundamental.get("dcf_value") else "N/A",
            "verdict_class":    _verdict_css_class(analysis.get("verdict", "Hold")),
            "rsi_period":       config.RSI_PERIOD,
            "fmt_pct":          _fmt_pct,
            "fmt_x":            _fmt_x,
            "millions":         _millions,
            "interpret":        _interpret,
            "entry_signal":     result.get("entry_signal"),
        }
        return self.env.get_template("report.html").render(**template_vars)

    def generate_consolidated(self, results: list[dict]) -> str:
        """
        Combine all results into a single PDF:
          page 1 = watchlist summary table
          then each stock's full report, each starting on a new page.
        """
        date_str = datetime.now().strftime("%Y%m%d_%H%M")
        path = REPORTS_DIR / f"watchlist_{date_str}.pdf"

        summary_html = self._build_summary_html(results)
        stock_htmls  = [self._build_html(r) for r in results if r.get("fundamental")]

        # Wrap each stock report body in a page-break div, strip its <html>/<body> wrapper
        import re
        def _body(html):
            m = re.search(r"<body>(.*?)</body>", html, re.DOTALL)
            return m.group(1) if m else html

        combined = summary_html
        for html in stock_htmls:
            combined += f'<div style="page-break-before:always;">{_body(html)}</div>'

        if WEASYPRINT_AVAILABLE:
            weasyprint.HTML(string=combined).write_pdf(str(path))
        else:
            html_path = path.with_suffix(".html")
            html_path.write_text(combined, encoding="utf-8")
            return str(html_path)

        return str(path)

    def _build_summary_html(self, results: list[dict]) -> str:
        """Cover page: watchlist summary table."""
        VERDICT_COLOR = {
            "Strong Buy": "#00d4aa", "Accumulate": "#7be495",
            "Hold": "#f9c846", "Reduce": "#ff8c42", "Avoid": "#ff4d6d",
        }
        rows = ""
        for r in results:
            if not r.get("fundamental"):
                continue
            f   = r["fundamental"]
            t   = r.get("technical", {})
            s   = r.get("sentiment", {})
            a   = r.get("analysis", {})
            v   = a.get("verdict", "N/A")
            vc  = VERDICT_COLOR.get(v, "#888")
            dcf = f.get("dcf_upside_pct")
            rows += f"""
            <tr>
              <td style="font-weight:800;font-size:13pt;">{f.get('ticker','')}</td>
              <td>{f.get('company_name','')[:28]}</td>
              <td style="font-weight:700;color:{vc};">{v}</td>
              <td>${f.get('current_price', 0):.2f}</td>
              <td>{_millions(f.get('market_cap'))}</td>
              <td>{f.get('pe_ratio', 0):.1f}x</td>
              <td>{f.get('peg_ratio', 0):.2f}</td>
              <td>{f.get('gross_margin_pct', 0):.1f}%</td>
              <td style="color:{'#0a9e6e' if (dcf or 0)>0 else '#d9363e'};">{(dcf or 0):.1f}%</td>
              <td>{f.get('piotroski_score','N/A')}/9</td>
              <td>{a.get('fisher_score','N/A')}/15</td>
              <td style="color:{'#0a9e6e' if s.get('composite_label')=='bullish' else '#d9363e' if s.get('composite_label')=='bearish' else '#888'};">
                {s.get('composite_label','N/A').upper()}
              </td>
            </tr>"""

        generated = datetime.now().strftime("%Y-%m-%d %H:%M")
        return f"""<!DOCTYPE html><html><head><meta charset="UTF-8">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: 'Helvetica Neue', Arial, sans-serif; font-size: 10pt; color: #1a1a2e; }}
  .cover {{ background: linear-gradient(135deg, #0f3460 0%, #16213e 100%); color: #fff;
            padding: 48px 48px 36px; min-height: 220px; }}
  .cover h1 {{ font-size: 28pt; font-weight: 800; letter-spacing:-1px; }}
  .cover h2 {{ font-size: 13pt; font-weight: 400; opacity: 0.75; margin-top:8px; }}
  .cover .meta {{ margin-top:24px; font-size:9pt; opacity:0.6; }}
  .body {{ padding: 36px 48px; }}
  h3 {{ font-size:10pt; text-transform:uppercase; letter-spacing:1.5px; color:#0f3460;
        border-bottom:2px solid #0f3460; padding-bottom:5px; margin-bottom:14px; }}
  table {{ width:100%; border-collapse:collapse; font-size:9pt; }}
  th {{ background:#0f3460; color:#fff; padding:8px 10px; text-align:right;
        font-size:7.5pt; text-transform:uppercase; letter-spacing:0.8px; }}
  th:first-child, th:nth-child(2) {{ text-align:left; }}
  td {{ padding:8px 10px; border-bottom:1px solid #eee; text-align:right; vertical-align:middle; }}
  td:first-child, td:nth-child(2) {{ text-align:left; }}
  tr:last-child td {{ border-bottom:none; }}
  tr:nth-child(even) td {{ background:#f8f9fc; }}
  .legend {{ display:flex; gap:20px; margin-top:20px; font-size:8.5pt; color:#555; flex-wrap:wrap; }}
  .leg {{ display:flex; align-items:center; gap:5px; }}
  .dot {{ width:10px; height:10px; border-radius:2px; }}
  .footer {{ background:#f0f2f8; padding:12px 48px; font-size:8pt; color:#999;
             border-top:1px solid #dce3f0; margin-top:24px; }}
</style></head><body>
<div class="cover">
  <h1>Watchlist Analysis Report</h1>
  <h2>{len(results)} stocks · {generated}</h2>
  <div class="meta">Data: FMP · SEC EDGAR · Reddit · RSS News &nbsp;|&nbsp; AI: Claude (Anthropic) + FinBERT &nbsp;|&nbsp; Models: DCF · Graham · Altman Z · Piotroski · Fisher</div>
</div>
<div class="body">
  <h3>Watchlist Summary</h3>
  <table>
    <thead>
      <tr>
        <th>Ticker</th><th>Company</th><th>Verdict</th><th>Price</th>
        <th>Mkt Cap</th><th>P/E</th><th>PEG</th><th>Gross Mgn</th>
        <th>DCF Upside</th><th>Piotroski</th><th>Fisher</th><th>Sentiment</th>
      </tr>
    </thead>
    <tbody>{rows}</tbody>
  </table>
  <div class="legend">
    <div class="leg"><div class="dot" style="background:#00d4aa;"></div> Strong Buy</div>
    <div class="leg"><div class="dot" style="background:#7be495;"></div> Accumulate</div>
    <div class="leg"><div class="dot" style="background:#f9c846;"></div> Hold</div>
    <div class="leg"><div class="dot" style="background:#ff8c42;"></div> Reduce</div>
    <div class="leg"><div class="dot" style="background:#ff4d6d;"></div> Avoid</div>
    <div style="margin-left:auto;color:#aaa;font-size:8pt;">Turn the page for each stock's full report →</div>
  </div>
</div>
<div class="footer">For informational and educational purposes only. Not financial advice. Always consult a licensed financial professional before investing.</div>
</body></html>"""
