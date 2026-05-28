# =============================================================================
# analysis/fundamental.py — Fundamental analysis from FMP data
# =============================================================================

import os
import sys
import math
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config


def _safe(val, default=None):
    try:
        f = float(val)
        return f if f == f else default
    except (TypeError, ValueError):
        return default


class FundamentalAnalyzer:

    def analyze(self, fmp_data: dict, price_override: float = None) -> dict:
        profile   = fmp_data.get("profile", {})
        income    = fmp_data.get("income", [{}])
        income_q  = fmp_data.get("income_quarterly", [])   # last 8 quarters
        balance   = fmp_data.get("balance", [{}])
        cashflow  = fmp_data.get("cashflow", [{}])
        ratios    = fmp_data.get("ratios", [{}])
        metrics   = fmp_data.get("key_metrics", [{}])
        earnings  = fmp_data.get("earnings_calendar", [{}])
        insiders  = fmp_data.get("insider_trading", [])
        dcf_data  = fmp_data.get("dcf", {})
        dividends = fmp_data.get("dividends", [])

        latest_income   = income[0]   if income   else {}
        latest_balance  = balance[0]  if balance  else {}
        latest_cashflow = cashflow[0] if cashflow  else {}
        latest_ratios   = ratios[0]   if ratios   else {}
        latest_metrics  = metrics[0]  if metrics  else {}

        # ── TTM EPS & Revenue (last 4 quarters summed) ───────────────────────
        def _ttm_sum(quarters, field, n=4):
            vals = [_safe(q.get(field), 0) for q in quarters[:n]]
            return sum(vals) if len(vals) == n else None

        ttm_eps = _ttm_sum(income_q, "eps") if len(income_q) >= 4 else None
        ttm_rev = _ttm_sum(income_q, "revenue") if len(income_q) >= 4 else None

        # Prior TTM (quarters 5-8) for growth calculation
        prior_ttm_eps = _ttm_sum(income_q[4:], "eps") if len(income_q) >= 8 else None
        prior_ttm_rev = _ttm_sum(income_q[4:], "revenue") if len(income_q) >= 8 else None

        # Fall back to annual if quarterly data unavailable
        eps_current = ttm_eps if ttm_eps else _safe(latest_income.get("eps"))
        rev_current = ttm_rev if ttm_rev else _safe(latest_income.get("revenue"))

        # ── Revenue & EPS Growth (YoY TTM vs prior TTM) ──────────────────────
        rev_prior  = prior_ttm_rev if prior_ttm_rev else (_safe(income[1].get("revenue")) if len(income) > 1 else None)
        eps_prior  = prior_ttm_eps if prior_ttm_eps else (_safe(income[1].get("eps")) if len(income) > 1 else None)

        rev_growth = ((rev_current - rev_prior) / abs(rev_prior) * 100
                      if rev_current and rev_prior else None)
        eps_growth = ((eps_current - eps_prior) / abs(eps_prior) * 100
                      if eps_current and eps_prior else None)

        # ── Margins — FMP returns decimals; convert to % ──────────────────────
        def _pct_margin(v):
            v = _safe(v)
            return round(v * 100, 2) if v is not None else None

        gross_margin = _pct_margin(latest_ratios.get("grossProfitMargin"))
        net_margin   = _pct_margin(latest_ratios.get("netProfitMargin"))
        op_margin    = _pct_margin(latest_ratios.get("operatingProfitMargin"))
        fcf_margin   = None
        ttm_fcf = _ttm_sum(fmp_data.get("cashflow_quarterly", []), "freeCashFlow") if fmp_data.get("cashflow_quarterly") else None
        fcf_val = ttm_fcf if ttm_fcf else _safe(latest_cashflow.get("freeCashFlow"))
        if rev_current and fcf_val is not None:
            fcf_margin = round(fcf_val / rev_current * 100, 2)

        # Margin trend: compare latest op margin vs 1-year-ago (both in %)
        op_margin_prior = _pct_margin(ratios[1].get("operatingProfitMargin")) if len(ratios) > 1 else None
        margin_trend = (
            "expanding" if op_margin and op_margin_prior and op_margin > op_margin_prior
            else "contracting" if op_margin and op_margin_prior and op_margin < op_margin_prior
            else "stable"
        )

        # ── Valuation — computed from live price, not historical ratios ──────
        current_price = float(price_override) if price_override else _safe(profile.get("price"))
        # Recompute market cap from override price if provided
        shares = _safe(latest_income.get("weightedAverageShsOut"))
        if price_override and shares:
            market_cap = current_price * shares
        else:
            market_cap = _safe(profile.get("marketCap"))
        dcf_value     = _safe(dcf_data.get("dcf"))
        dcf_upside    = ((dcf_value - current_price) / current_price * 100
                         if dcf_value and current_price else None)

        bvps          = _safe(latest_ratios.get("bookValuePerShare"))
        rev_per_share = _safe(latest_ratios.get("revenuePerShare"))

        # ── Forward EPS (annualized most-recent quarter × 4) ─────────────────
        latest_q_eps = _safe(income_q[0].get("eps")) if income_q else None
        forward_eps  = round(latest_q_eps * 4, 2) if latest_q_eps and latest_q_eps > 0 else None
        forward_pe   = round(current_price / forward_eps, 1) if current_price and forward_eps and forward_eps > 0 else None

        # Flag if the latest quarter is a seasonal outlier vs the TTM average
        # Compare latest Q to average of all 4 TTM quarters (not prior year)
        # Ratio >2.5 or <0.4 of the TTM per-quarter average = likely seasonal
        forward_pe_seasonal_flag = False
        ttm_per_q = (ttm_eps / 4) if ttm_eps else None
        if latest_q_eps and ttm_per_q and ttm_per_q > 0:
            ratio = latest_q_eps / ttm_per_q
            if ratio > 2.5 or ratio < 0.5:
                forward_pe_seasonal_flag = True

        # Use TTM EPS/revenue + live price → accurate current multiples
        pe_ratio  = round(current_price / eps_current, 1)  if current_price and eps_current and eps_current > 0 else None
        pb_ratio  = round(current_price / bvps, 1)         if current_price and bvps         and bvps > 0         else None

        # TTM P/S = market_cap / TTM revenue (more accurate than price / rev_per_share)
        ps_ratio  = round(market_cap / rev_current, 2) if market_cap and rev_current and rev_current > 0 else None

        # EV/EBITDA on TTM EBITDA
        total_debt_bs = _safe(latest_balance.get("totalDebt"), 0)
        cash_bs       = _safe(latest_balance.get("cashAndShortTermInvestments"), 0)
        ttm_ebitda    = _ttm_sum(income_q, "ebitda") if len(income_q) >= 4 else _safe(latest_income.get("ebitda"))
        current_ev    = (market_cap + total_debt_bs - cash_bs) if market_cap else None
        ev_ebitda     = round(current_ev / ttm_ebitda, 1) if current_ev and ttm_ebitda and ttm_ebitda > 0 else None

        # PEG: live TTM P/E divided by TTM EPS growth rate
        peg_ratio = round(pe_ratio / eps_growth, 2) if pe_ratio and eps_growth and eps_growth > 0 else None

        # ── Balance Sheet ─────────────────────────────────────────────────────
        current_ratio = _safe(latest_ratios.get("currentRatio"))
        debt_equity   = _safe(latest_ratios.get("debtToEquityRatio"))
        interest_cov  = _safe(latest_ratios.get("interestCoverageRatio"))
        total_debt    = _safe(latest_balance.get("totalDebt"))
        cash          = _safe(latest_balance.get("cashAndShortTermInvestments"))
        net_debt      = (total_debt - cash) if total_debt and cash else None

        # ── Profitability — stored as % (FMP returns decimals) ───────────────
        def _pct(v):
            v = _safe(v)
            return round(v * 100, 2) if v is not None else None

        roe  = _pct(latest_metrics.get("returnOnEquity"))
        roa  = _pct(latest_metrics.get("returnOnAssets"))
        roic = _pct(latest_metrics.get("returnOnInvestedCapital"))

        # ── R&D ───────────────────────────────────────────────────────────────
        rd_spend = _safe(latest_income.get("researchAndDevelopmentExpenses"))
        rd_pct   = (rd_spend / rev_current * 100) if rd_spend and rev_current else None

        # ── Piotroski F-Score ─────────────────────────────────────────────────
        piotroski, piotroski_points = self._piotroski(income, balance, cashflow)

        # ── Insider Activity ──────────────────────────────────────────────────
        insider_summary = self._insider_summary(insiders)

        # ── Next Earnings ─────────────────────────────────────────────────────
        next_earnings = earnings[0].get("date", "N/A") if earnings else "N/A"

        # ── Graham Number ─────────────────────────────────────────────────────
        bvps = _safe(latest_ratios.get("bookValuePerShare"))
        graham_number = None
        graham_vs_price_pct = None
        if eps_current and bvps and eps_current > 0 and bvps > 0:
            graham_number = round(math.sqrt(22.5 * eps_current * bvps), 2)
            if current_price:
                graham_vs_price_pct = round((graham_number - current_price) / current_price * 100, 1)

        # ── Altman Z-Score ────────────────────────────────────────────────────
        altman = self._altman_z(latest_income, latest_balance, latest_metrics, profile)

        # ── Magic Formula (Greenblatt) ────────────────────────────────────────
        magic = self._magic_formula(latest_income, latest_balance, latest_metrics)

        # ── Earnings Quality ──────────────────────────────────────────────────
        eq = self._earnings_quality(latest_income, latest_balance, latest_cashflow)

        # ── Dividend Analysis ─────────────────────────────────────────────────
        div = self._dividend_analysis(latest_ratios, dividends, current_price)

        # ── Dilution trend (for Fisher) ───────────────────────────────────────
        shares_now   = _safe(latest_income.get("weightedAverageShsOut"))
        shares_prior = _safe(income[1].get("weightedAverageShsOut")) if len(income) > 1 else None
        dilution = (
            "dilutive" if shares_now and shares_prior and shares_now > shares_prior * 1.01
            else "buyback" if shares_now and shares_prior and shares_now < shares_prior * 0.99
            else "stable"
        )

        return {
            "ticker":          profile.get("symbol", ""),
            "company_name":    profile.get("companyName", ""),
            "sector":          profile.get("sector", ""),
            "industry":        profile.get("industry", ""),
            "market_cap":      profile.get("marketCap"),
            "current_price":   current_price,
            # Growth
            "revenue_growth_pct":   rev_growth,
            "eps_growth_pct":       eps_growth,
            # Margins
            "gross_margin_pct":     gross_margin,
            "net_margin_pct":       net_margin,
            "operating_margin_pct": op_margin,
            "fcf_margin_pct":       fcf_margin,
            "margin_trend":         margin_trend,
            "rd_pct":               rd_pct,
            # Valuation
            "pe_ratio":        pe_ratio,          # Trailing P/E (TTM)
            "forward_pe":      forward_pe,        # Forward P/E (annualized run rate)
            "forward_eps":     forward_eps,        # Most recent quarter EPS × 4
            "forward_pe_seasonal_flag": forward_pe_seasonal_flag,
            "pb_ratio":        pb_ratio,
            "ps_ratio":        ps_ratio,
            "ev_ebitda":       ev_ebitda,
            "peg_ratio":       peg_ratio,
            "dcf_value":       dcf_value,
            "dcf_upside_pct":  dcf_upside,
            # Balance sheet
            "current_ratio":   current_ratio,
            "debt_equity":     debt_equity,
            "interest_coverage": interest_cov,
            "net_debt":        net_debt,
            # Profitability
            "roe_pct":         roe,
            "roa_pct":         roa,
            "roic_pct":        roic,
            # Scores
            "piotroski_score":  piotroski,
            "piotroski_points": piotroski_points,
            # Intrinsic value models
            "graham_number":         graham_number,
            "graham_vs_price_pct":   graham_vs_price_pct,
            "bvps":                  bvps,
            # Altman Z-Score
            "altman_z_score":  altman["score"],
            "altman_zone":     altman["zone"],
            # Magic Formula
            "magic_earnings_yield_pct": magic["earnings_yield_pct"],
            "magic_roc_pct":            magic["roc_pct"],
            # Earnings Quality
            "accrual_ratio_pct":    eq["accrual_ratio_pct"],
            "cash_conversion":      eq["cash_conversion"],
            # Dividends
            "dividend_yield_pct":          div["yield_pct"],
            "dividend_payout_pct":         div["payout_pct"],
            "dividend_per_share":          div["dps"],
            "dividend_consecutive_growth": div["consecutive_growth"],
            "pays_dividend":               div["pays_dividend"],
            # Fisher helpers
            "dilution_trend":      dilution,
            # Misc
            "insider_activity":    insider_summary,
            "next_earnings":       next_earnings,
            "description":         profile.get("description", ""),
        }

    # ── Piotroski F-Score ─────────────────────────────────────────────────────

    def _piotroski(self, income, balance, cashflow) -> tuple:
        """Returns (score: int, points: list[dict])."""
        pts = []

        def p(num, label, passed, detail=""):
            pts.append({"num": num, "label": label, "passed": passed, "detail": detail})
            return 1 if passed else 0

        if len(income) < 2 or len(balance) < 2:
            return 0, []

        i0, i1 = income[0], income[1]
        b0, b1 = balance[0], balance[1]
        c0     = cashflow[0] if cashflow else {}

        ta   = max(_safe(b0.get("totalAssets"), 1), 1)
        ta1  = max(_safe(b1.get("totalAssets"), 1), 1)
        roa0 = _safe(i0.get("netIncome"), 0) / ta
        roa1 = _safe(i1.get("netIncome"), 0) / ta1
        cfo  = _safe(c0.get("operatingCashFlow"), 0)

        # ── Profitability ──────────────────────────────────────────────────
        score  = p(1, "Positive ROA",          roa0 > 0,
                   f"ROA = {roa0*100:.2f}%")
        score += p(2, "Positive CFO",           cfo > 0,
                   f"CFO = ${cfo/1e9:.1f}B" if abs(cfo) >= 1e9 else f"CFO = ${cfo/1e6:.0f}M")
        score += p(3, "ROA Improving",          roa0 > roa1,
                   f"{roa0*100:.2f}% vs {roa1*100:.2f}% prior yr")
        score += p(4, "Accruals Low (CFO>ROA)", cfo / ta > roa0,
                   f"CFO/TA={cfo/ta*100:.2f}% vs ROA={roa0*100:.2f}%")

        # ── Leverage / Liquidity ───────────────────────────────────────────
        lev0 = _safe(b0.get("longTermDebt"), 0) / ta
        lev1 = _safe(b1.get("longTermDebt"), 0) / ta1
        cr0  = _safe(b0.get("totalCurrentAssets"), 0) / max(_safe(b0.get("totalCurrentLiabilities"), 1), 1)
        cr1  = _safe(b1.get("totalCurrentAssets"), 0) / max(_safe(b1.get("totalCurrentLiabilities"), 1), 1)
        sh0  = _safe(i0.get("weightedAverageShsOut"), 1)
        sh1  = _safe(i1.get("weightedAverageShsOut"), 1)

        score += p(5, "Leverage Falling",       lev0 < lev1,
                   f"LTD/TA {lev0*100:.1f}% vs {lev1*100:.1f}% prior yr")
        score += p(6, "Current Ratio Rising",   cr0 > cr1,
                   f"{cr0:.2f}x vs {cr1:.2f}x prior yr")
        score += p(7, "No Dilution",            sh0 <= sh1,
                   f"Shares {sh0/1e9:.2f}B vs {sh1/1e9:.2f}B prior yr" if sh0 >= 1e9 else f"Shares {sh0/1e6:.0f}M vs {sh1/1e6:.0f}M prior yr")

        # ── Operating Efficiency ───────────────────────────────────────────
        gm0 = _safe(i0.get("grossProfit"), 0) / max(_safe(i0.get("revenue"), 1), 1)
        gm1 = _safe(i1.get("grossProfit"), 0) / max(_safe(i1.get("revenue"), 1), 1)
        at0 = _safe(i0.get("revenue"), 0) / ta
        at1 = _safe(i1.get("revenue"), 0) / ta1

        score += p(8, "Gross Margin Rising",    gm0 > gm1,
                   f"{gm0*100:.1f}% vs {gm1*100:.1f}% prior yr")
        score += p(9, "Asset Turnover Rising",  at0 > at1,
                   f"{at0:.2f}x vs {at1:.2f}x prior yr")

        return score, pts

    # ── Altman Z-Score ────────────────────────────────────────────────────────

    def _altman_z(self, income, balance, metrics, profile) -> dict:
        ta = _safe(balance.get("totalAssets"))
        if not ta or ta == 0:
            return {"score": None, "zone": "N/A"}

        wc  = _safe(balance.get("totalCurrentAssets"), 0) - _safe(balance.get("totalCurrentLiabilities"), 0)
        re  = _safe(balance.get("retainedEarnings"), 0)
        eb  = _safe(income.get("ebit"), 0)
        mc  = _safe(profile.get("marketCap"), 0)
        tl  = max(_safe(balance.get("totalLiabilities"), 1), 1)
        rev = _safe(income.get("revenue"), 0)

        z = (1.2 * (wc / ta) + 1.4 * (re / ta) + 3.3 * (eb / ta)
             + 0.6 * (mc / tl) + 1.0 * (rev / ta))
        z = round(z, 2)

        zone = "safe" if z > 2.99 else "grey" if z > 1.81 else "distress"
        return {"score": z, "zone": zone}

    # ── Magic Formula (Greenblatt) ────────────────────────────────────────────

    def _magic_formula(self, income, balance, metrics) -> dict:
        ebit = _safe(income.get("ebit"))
        ev   = _safe(metrics.get("enterpriseValue"))

        ey = round(ebit / ev * 100, 2) if ebit and ev and ev > 0 else None

        nwc = max(0, _safe(balance.get("totalCurrentAssets"), 0) - _safe(balance.get("totalCurrentLiabilities"), 0))
        nfa = _safe(balance.get("propertyPlantEquipmentNet"), 0)
        ic  = nwc + nfa
        roc = round(ebit / ic * 100, 2) if ebit and ic and ic > 0 else None

        return {"earnings_yield_pct": ey, "roc_pct": roc}

    # ── Earnings Quality ──────────────────────────────────────────────────────

    def _earnings_quality(self, income, balance, cashflow) -> dict:
        ni  = _safe(income.get("netIncome"))
        cfo = _safe(cashflow.get("operatingCashFlow"))
        ta  = _safe(balance.get("totalAssets"))

        accrual = round((ni - cfo) / ta * 100, 2) if ni and cfo and ta and ta > 0 else None
        cc      = round(cfo / ni, 2) if cfo and ni and ni != 0 else None

        return {"accrual_ratio_pct": accrual, "cash_conversion": cc}

    # ── Dividend Analysis ─────────────────────────────────────────────────────

    def _dividend_analysis(self, ratios, dividends, current_price=None) -> dict:
        payout     = _safe(ratios.get("dividendPayoutRatio"))
        dps        = _safe(ratios.get("dividendPerShare"))
        payout_pct = round(payout * 100, 1) if payout else None
        # Compute yield from live price to avoid stale FY-end yield
        if dps and current_price and current_price > 0:
            yield_pct = round(dps / current_price * 100, 2)
        else:
            yield_pct = _safe(ratios.get("dividendYieldPercentage"))

        # Count consecutive years of dividend growth
        consecutive = 0
        if dividends and len(dividends) > 4:
            annual: dict = defaultdict(float)
            for d in dividends:
                yr = str(d.get("date", ""))[:4]
                if yr.isdigit():
                    annual[yr] += _safe(d.get("dividend"), 0)
            years = sorted(annual.keys(), reverse=True)
            for i in range(len(years) - 1):
                if annual[years[i]] > annual[years[i + 1]] * 1.001:
                    consecutive += 1
                else:
                    break

        return {
            "yield_pct":        yield_pct,
            "payout_pct":       payout_pct,
            "dps":              dps,
            "consecutive_growth": consecutive,
            "pays_dividend":    bool(dps and dps > 0),
        }

    # ── Insider Activity Summary ──────────────────────────────────────────────

    def _insider_summary(self, insiders: list) -> str:
        if not insiders:
            return "No recent insider trading data."
        buys  = sum(1 for t in insiders if t.get("transactionType") in ("P-Purchase", "Buy"))
        sells = sum(1 for t in insiders if t.get("transactionType") in ("S-Sale", "Sell"))
        return f"{buys} buys, {sells} sells in last {len(insiders)} insider transactions."
