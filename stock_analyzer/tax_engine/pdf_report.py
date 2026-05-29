"""Generate tax planning PDF report using WeasyPrint + Jinja2."""
from __future__ import annotations
import os
import sys
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config

try:
    import weasyprint
    WP = True
except ImportError:
    WP = False

from tax_engine.models import TaxProfile, TaxAnalysisResult

TEMPLATE_DIR = Path(__file__).parent / "templates"
REPORTS_DIR  = Path(config.REPORTS_DIR)


def _inr_fmt(v: float) -> str:
    if v >= 1e7:  return f"₹{v/1e7:.2f} Cr"
    if v >= 1e5:  return f"₹{v/1e5:.2f} L"
    return f"₹{v:,.0f}"

def _usd_fmt(v: float) -> str:
    if v >= 1e6: return f"${v/1e6:.2f}M"
    return f"${v:,.0f}"


def generate_tax_pdf(p: TaxProfile, results: TaxAnalysisResult, advisor_text: str = "") -> str:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    env      = Environment(loader=FileSystemLoader(str(TEMPLATE_DIR)))
    template = env.get_template("tax_report.html")

    html_str = template.render(
        profile=p,
        results=results,
        advisor_text=advisor_text,
        generated_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
        inr_fmt=_inr_fmt,
        usd_fmt=_usd_fmt,
        abs=abs,
        h1b_years=int(p.departure_date[:4]) - p.h1b_start_year,
    )

    ts   = datetime.now().strftime("%Y%m%d_%H%M")
    base = f"tax_plan_{p.departure_date[:7]}_{ts}"

    if WP:
        path = REPORTS_DIR / f"{base}.pdf"
        weasyprint.HTML(string=html_str).write_pdf(str(path))
    else:
        path = REPORTS_DIR / f"{base}.html"
        path.write_text(html_str, encoding="utf-8")

    return str(path)
