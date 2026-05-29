"""Claude-powered tax advisor — streaming narrative generation."""
from __future__ import annotations
import json
import sys
import os
from typing import Generator

import anthropic

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config

from tax_engine.models import TaxProfile, TaxAnalysisResult


_SYSTEM = """You are an expert cross-border tax advisor specialising in US-India taxation for
H1B visa holders relocating from the USA to India. You have deep knowledge of:

- US federal and state income tax, capital gains, 401k/IRA rules, SEPP 72(t)
- India Income Tax Act: RNOR status, NRE/NRO accounts, DTAA Article provisions
- FEMA, RBI regulations, repatriation rules
- US-India Double Taxation Avoidance Agreement (1989)
- FBAR, FATCA, Schedule FA compliance
- Practical execution: account transfers, timing, documentation

Tone: Direct, specific, and actionable. Use rupee amounts (₹) and dollar amounts ($) where relevant.
Always flag critical compliance deadlines. Structure your response with clear headers.
End with a firm disclaimer that this is for planning purposes and they should engage a CPA + CA."""


def stream_tax_advice(p: TaxProfile, results: TaxAnalysisResult) -> Generator[str, None, None]:
    """Stream Claude tax advice narrative for the given profile and analysis results."""
    if not config.ANTHROPIC_API_KEY:
        yield "Anthropic API key not configured."
        return

    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)

    # Build compact context
    top_scenarios = sorted(
        [s for s in results.scenarios if s.net_inr_at_retirement > 0],
        key=lambda s: s.net_inr_at_retirement, reverse=True
    )[:3]

    scenario_text = "\n".join([
        f"- {s.name}: Net ₹{s.net_inr_at_retirement:,.0f} at retirement | US Tax ${s.total_us_tax_usd:,.0f} | Risk: {s.risk_level}"
        for s in top_scenarios
    ])

    acct_text = "\n".join([
        f"- {r.account}: ${r.balance_usd:,.0f} → {r.strategy} → Net ₹{r.net_inr:,.0f}"
        for r in results.account_recommendations
    ])

    prompt = f"""Provide personalised tax planning advice for this family:

PROFILE:
- Age: {p.age}, Spouse: {p.spouse_age}, Dependents: {p.dependents}
- H1B since: {p.h1b_start_year} ({int(p.departure_date[:4]) - p.h1b_start_year} years in USA)
- Planned departure: {p.departure_date}, from {p.us_state}
- Filing status: {p.filing_status.upper()}
- RNOR eligible: {results.rnor_eligible} ({results.rnor_years} years)
- Annual US income: ${p.annual_us_income:,.0f}
- Expected India income: ₹{p.india_annual_income_inr:,.0f}/year

TOTAL US ASSETS: ${results.total_us_assets_usd:,.0f} (₹{results.total_us_assets_inr:,.0f})
- 401k Traditional: ${p.k401_traditional:,.0f}
- 401k Roth: ${p.k401_roth:,.0f}
- IRA Traditional: ${p.ira_traditional:,.0f}
- Roth IRA: ${p.roth_ira:,.0f}
- Brokerage: ${p.brokerage_value:,.0f} (cost basis ${p.brokerage_cost_basis:,.0f})
- US Home: ${p.us_home_fmv:,.0f} (owned {p.us_home_years_primary} years as primary)
- Savings/Checking: ${p.savings_checking:,.0f}
- RSUs: ${p.rsu_vested_value:,.0f}, ESPP: ${p.espp_value:,.0f}

TOP SCENARIOS BY NET OUTCOME:
{scenario_text}

ACCOUNT STRATEGY SUMMARY:
{acct_text}

TOP 3 MOVES IDENTIFIED:
{chr(10).join(results.top_3_moves)}

Please provide:
1. **Executive Situation Summary** — What's the core challenge for this family?
2. **The RNOR Window Opportunity** — Exactly what should they do in each of the {results.rnor_years} RNOR years?
3. **Optimal Strategy Recommendation** — Which combination of scenarios maximises their after-tax wealth?
4. **Critical Compliance Actions** — Top 5 things that if missed would cause serious problems
5. **Common Mistakes to Avoid** — What H1B returners typically get wrong
6. **Estimated Total Tax Savings** — vs. doing nothing / worst-case approach

Be specific with numbers. Reference specific IRS forms, ITR schedules, and treaty articles where relevant."""

    try:
        with client.messages.stream(
            model="claude-opus-4-7",
            max_tokens=4000,
            system=_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
        ) as stream:
            for chunk in stream.text_stream:
                yield chunk
    except Exception as e:
        yield f"\n[Error generating advice: {e}]"
