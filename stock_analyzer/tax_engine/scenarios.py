"""Scenario runners and account strategy builder for US→India tax planning."""
from __future__ import annotations
import math
from datetime import datetime

from tax_engine.models import (
    TaxProfile, ScenarioResult, AccountRecommendation,
    RNORYear, ComplianceItem, CashflowYear, TaxAnalysisResult
)
from tax_engine.calculations import (
    us_federal_tax, us_ltcg_tax, state_tax,
    sepp_annual_distribution, india_tax_new_regime,
    compute_rnor_years, future_value, us_marginal_rate,
    STANDARD_DEDUCTION, STATE_TAX_RATE,
)

EARLY_WITHDRAWAL_PENALTY = 0.10
IRS_NONRESIDENT_WITHHOLDING = 0.30   # default for non-resident 401k distributions
TREATY_RATE_PENSION = 0.25           # US-India treaty Article 20 reduced rate


# ── Helper ────────────────────────────────────────────────────────────────────

def _inr(usd: float, rate: float) -> float:
    return round(usd * rate, 0)

def _years_to_retirement(age: int, retirement_age: int) -> int:
    return max(0, retirement_age - age)


# ── Individual scenario runners ───────────────────────────────────────────────

def scenario_roth_ladder(p: TaxProfile, rnor_years: int) -> ScenarioResult:
    """Convert Traditional 401k/IRA to Roth during RNOR window. Includes both spouses."""
    balance = (p.k401_traditional + p.ira_traditional +
               getattr(p, "spouse_k401_traditional", 0) + getattr(p, "spouse_ira_traditional", 0))
    if balance <= 0:
        return _empty("roth_ladder", "Roth Conversion Ladder", "No Traditional 401k/IRA balance.")

    # Conversions happen in RNOR years AFTER leaving the US job — income = $0
    # (departure-year salary is irrelevant; conversions start Year 1 post-departure)
    post_departure_income = 0.0
    bracket_22_top = 94_300  # MFJ, 2024 — full bracket available when no salary
    room_per_year  = bracket_22_top  # convert up to 22% ceiling each RNOR year
    years_to_convert = math.ceil(balance / room_per_year)

    # Tax: only US federal at low rate (India = 0 during RNOR on foreign income)
    total_us_tax = 0.0
    remaining    = balance
    for _ in range(min(rnor_years, years_to_convert)):
        chunk    = min(remaining, room_per_year)
        total_us_tax += us_federal_tax(post_departure_income + chunk, p.filing_status)
        remaining -= chunk

    # Existing Roth balance (contributions + old conversions past 5-yr rule)
    # SHOULD be withdrawn during RNOR — India-exempt then. After RNOR, India
    # taxes Roth payouts at ~30% slab (DTAA 1989 has no Roth exemption).
    existing_roth      = p.k401_roth + p.roth_ira
    roth_rnor_withdraw = min(existing_roth, existing_roth)  # withdraw all during RNOR if qualified
    roth_india_saved   = roth_rnor_withdraw * p.usd_inr_rate * 0.30  # India tax avoided

    # New conversions during RNOR are locked 5 years → likely ROR by then → India will tax
    converted          = balance - remaining
    conv_5yr_ror_tax   = converted * p.usd_inr_rate * 0.30  # India tax on new conversions at retirement

    net_usd = converted - total_us_tax + remaining * 0.70 + roth_rnor_withdraw
    years_to_ret = _years_to_retirement(p.age, p.retirement_age)
    net_inr_at_ret = _inr(future_value(net_usd, p.annual_return_pct, years_to_ret), p.usd_inr_rate) - conv_5yr_ror_tax

    return ScenarioResult(
        id="roth_ladder",
        name="Roth Conversion Ladder + RNOR Withdrawal",
        description=(
            f"Convert ${room_per_year:,.0f}/yr from 401k during {rnor_years}-yr RNOR (pay US tax, no India tax on conversion). "
            f"ALSO withdraw existing Roth ${existing_roth:,.0f} during RNOR — India-exempt now, "
            f"taxable at 30% after RNOR (India does not honour Roth exemption)."
        ),
        actions=[
            f"RNOR Y1–{rnor_years}: Convert ${room_per_year:,.0f}/yr from Traditional 401k → Roth (US tax only, ~$7k/yr)",
            f"RNOR Y1–{rnor_years}: Withdraw existing Roth ${existing_roth:,.0f} if past 5-year rule — India-exempt during RNOR",
            "⚠ New RNOR conversions locked 5 years → likely ROR by then → India will tax at 30% slab",
            "Plan to withdraw Roth in full BEFORE becoming ROR to avoid India tax",
        ],
        timeline=f"Start Year 1 of RNOR; withdraw existing Roth ASAP during RNOR window",
        total_us_tax_usd=round(total_us_tax, 0),
        total_us_penalty_usd=0.0,
        total_india_tax_inr=round(conv_5yr_ror_tax, 0),
        net_inr_immediate=_inr(roth_rnor_withdraw, p.usd_inr_rate),
        net_inr_at_retirement=net_inr_at_ret,
        annual_cashflow_inr=0,
        risk_level="Low",
        complexity="Medium",
        best_for="Maximising after-tax wealth by exploiting RNOR window for both conversion and withdrawal",
        key_assumptions=[
            f"RNOR {rnor_years} years — foreign income not taxable in India",
            "Existing Roth assumed qualified (5-year rule already met)",
            "⚠ India DTAA 1989 has NO Roth exemption — India taxes Roth payouts as ordinary income for ROR residents",
            "New conversions done during RNOR will face India tax when withdrawn post-RNOR",
        ],
        warnings=[
            "⚠ CRITICAL: India does NOT honour Roth IRA exemption. Withdraw existing Roth during RNOR, not at retirement.",
            f"Existing Roth ${existing_roth:,.0f} withdrawn during RNOR saves ~₹{roth_india_saved/1e5:.0f}L in India tax",
            "New Roth conversions during RNOR will be taxable in India once you become ROR (5-yr rule means withdrawal ~Year 6+)",
        ],
    )


def scenario_sepp_72t(p: TaxProfile, rnor_years: int) -> ScenarioResult:
    """72(t) SEPP — each spouse's 401k runs its own independent SEPP."""
    p1_bal  = p.k401_traditional + p.ira_traditional
    p2_bal  = getattr(p, "spouse_k401_traditional", 0) + getattr(p, "spouse_ira_traditional", 0)
    balance = p1_bal + p2_bal
    if balance <= 0:
        return _empty("sepp_72t", "SEPP 72(t) — Penalty-Free Early Withdrawals", "No Traditional 401k/IRA balance.")

    # Each person's SEPP is calculated independently against their own account
    p1_sepp = sepp_annual_distribution(p1_bal, p.age) if p1_bal > 0 else 0
    p2_sepp = sepp_annual_distribution(p2_bal, p.spouse_age) if p2_bal > 0 else 0
    annual_dist = p1_sepp + p2_sepp
    years_must_continue = max(5, p.retirement_age - p.age)
    total_dist  = annual_dist * years_must_continue
    us_tax_annual = (us_federal_tax(annual_dist, p.filing_status) +
                     state_tax(annual_dist, p.us_state) * 0.5)  # reduced (non-resident year 2+)
    total_us_tax  = us_tax_annual * years_must_continue

    # India tax: 0 during RNOR, then at slabs
    india_tax_annual_rnor = 0.0
    india_tax_annual_ror  = india_tax_new_regime(
        int(annual_dist * p.usd_inr_rate) + int(p.india_annual_income_inr)
    ) - india_tax_new_regime(int(p.india_annual_income_inr))
    ror_years = max(0, years_must_continue - rnor_years)
    total_india_tax_inr   = india_tax_annual_ror * ror_years

    net_usd = total_dist - total_us_tax
    net_inr_at_ret = _inr(net_usd, p.usd_inr_rate) - total_india_tax_inr

    return ScenarioResult(
        id="sepp_72t",
        name="SEPP 72(t) — Penalty-Free Periodic Withdrawals",
        description=f"Withdraw ${annual_dist:,.0f}/year from 401k with NO 10% penalty by using IRS SEPP rules. Must continue for {years_must_continue} years.",
        actions=[
            f"You: SEPP ${p1_sepp:,.0f}/yr from your 401k  |  Spouse: SEPP ${p2_sepp:,.0f}/yr from spouse 401k" if p2_bal > 0 else f"Set up SEPP — withdraw ${annual_dist:,.0f}/year",
            "Each spouse's SEPP is independent — set up separately with each plan administrator",
            "Must continue for 5 years OR until age 59½ — modifying either triggers back-penalties",
            f"India tax = 0 during {rnor_years}-year RNOR; India slab applies after RNOR",
        ],
        timeline=f"Start immediately; must continue for {years_must_continue} years",
        total_us_tax_usd=round(total_us_tax, 0),
        total_us_penalty_usd=0.0,
        total_india_tax_inr=round(total_india_tax_inr, 0),
        net_inr_immediate=_inr(annual_dist - us_tax_annual, p.usd_inr_rate),
        net_inr_at_retirement=net_inr_at_ret,
        annual_cashflow_inr=_inr(annual_dist - us_tax_annual, p.usd_inr_rate),
        risk_level="Medium",
        complexity="Medium",
        best_for="Families needing regular income from 401k before age 59½",
        key_assumptions=[
            f"RMD method: ${annual_dist:,.0f}/year based on age {p.age}",
            f"RNOR {rnor_years} years: no India tax on US distributions",
            "SEPP modification triggers 10% penalty on ALL prior distributions",
        ],
        warnings=[
            "Any financial hardship that forces modifying SEPP triggers massive back-penalties",
            "Once started, very inflexible — have emergency fund before beginning",
        ],
    )


def scenario_early_withdrawal(p: TaxProfile) -> ScenarioResult:
    """Lump-sum early withdrawal — pay 10% penalty + full income tax."""
    balance = p.k401_traditional + p.ira_traditional
    if balance <= 0:
        return _empty("early_withdrawal", "Early Lump-Sum Withdrawal", "No Traditional 401k/IRA balance.")

    penalty    = balance * EARLY_WITHDRAWAL_PENALTY
    us_tax     = us_federal_tax(p.annual_us_income + balance, p.filing_status) - \
                 us_federal_tax(p.annual_us_income, p.filing_status)
    st_tax     = state_tax(balance, p.us_state)
    total_cost = penalty + us_tax + st_tax
    net_usd    = balance - total_cost
    net_inr    = _inr(net_usd, p.usd_inr_rate)

    return ScenarioResult(
        id="early_withdrawal",
        name="Early Lump-Sum Withdrawal (High Cost)",
        description=f"Withdraw entire ${balance:,.0f} before departure. Pay 10% penalty + full income tax. Net: ${net_usd:,.0f} ({net_usd/balance*100:.0f}% of balance).",
        actions=[
            "Request full distribution from plan administrator",
            "Withholding will be automatic (20% mandatory federal)",
            "File final US tax return; pay balance of tax + 10% penalty",
            "Transfer net proceeds to India NRE account",
        ],
        timeline="Before departure date",
        total_us_tax_usd=round(us_tax + st_tax, 0),
        total_us_penalty_usd=round(penalty, 0),
        total_india_tax_inr=0.0,
        net_inr_immediate=net_inr,
        net_inr_at_retirement=net_inr,
        annual_cashflow_inr=0,
        risk_level="Low",
        complexity="Low",
        best_for="Families needing immediate cash; don't mind paying the penalty for simplicity",
        key_assumptions=[
            f"Effective tax rate ~{(us_tax/balance)*100:.0f}% federal + {STATE_TAX_RATE_FOR_CALC(p.us_state)*100:.1f}% state",
            "10% penalty unless exception applies (Rule of 55, disability, etc.)",
        ],
        warnings=[
            f"⚠ WORST STRATEGY: you lose ~${total_cost:,.0f} ({total_cost/balance*100:.0f}% of balance) to taxes and penalties",
            "Only do this if you urgently need the cash and no alternatives are viable",
        ],
    )


def scenario_leave_until_retirement(p: TaxProfile, rnor_years: int) -> ScenarioResult:
    """Leave 401k in USA; withdraw at retirement. May qualify for treaty rate."""
    balance     = p.k401_traditional + p.ira_traditional
    roth_bal    = p.k401_roth + p.roth_ira
    if balance + roth_bal <= 0:
        return _empty("leave_until_retirement", "Leave in USA Until Retirement", "No 401k/IRA balance.")

    years = _years_to_retirement(p.age, p.retirement_age)
    fv_trad  = future_value(balance,  p.annual_return_pct, years)
    fv_roth  = future_value(roth_bal, p.annual_return_pct, years)

    # Traditional: US treaty withholding 25%; DTAA credit offsets India tax
    us_tax_trad    = fv_trad * TREATY_RATE_PENSION
    india_tax_trad = 0.0   # DTAA credit fully offsets

    # Roth: US tax-free BUT India does NOT honour Roth's exempt status.
    # India-US DTAA (1989) has no Article protecting Roth distributions from
    # Indian tax. As an ROR resident, India taxes Roth payouts as "income from
    # other sources" at slab rates. Effective rate ~30% for higher incomes.
    ROTH_INDIA_TAX_RATE = 0.30
    india_tax_roth_inr  = fv_roth * p.usd_inr_rate * ROTH_INDIA_TAX_RATE

    net_usd = (fv_trad - us_tax_trad) + fv_roth   # gross USD
    net_inr = _inr(net_usd, p.usd_inr_rate) - india_tax_roth_inr

    return ScenarioResult(
        id="leave_until_retirement",
        name="Leave in USA — Withdraw at Retirement",
        description=f"Let ${balance+roth_bal:,.0f} grow for {years} years. Traditional ~${fv_trad:,.0f} (25% treaty tax); Roth ~${fv_roth:,.0f} (US tax-free but India taxes at 30% — DTAA does not protect Roth).",
        actions=[
            "Leave 401k/IRA invested in USA",
            "File W-8BEN with custodian after becoming non-resident",
            "Traditional 401k: claim Article 20 reduced 25% US withholding; DTAA credit offsets India tax",
            "Roth: no US withholding, but DECLARE in India ITR as 'income from other sources' — pay ~30% slab",
            "RMDs start at age 73 — mandatory minimum withdrawals each year",
        ],
        timeline=f"No action for {years} years; withdrawals begin at age {p.retirement_age}",
        total_us_tax_usd=round(us_tax_trad, 0),
        total_us_penalty_usd=0.0,
        total_india_tax_inr=round(india_tax_roth_inr, 0),
        net_inr_immediate=0.0,
        net_inr_at_retirement=net_inr,
        annual_cashflow_inr=0,
        risk_level="Low",
        complexity="Medium",
        best_for="Families who won't need money before retirement; accept India taxation of Roth",
        key_assumptions=[
            f"{p.annual_return_pct}% annual growth for {years} years",
            "Traditional 401k: Article 20 treaty — 25% US withholding, DTAA credit in India",
            "Roth IRA: India taxes as ordinary income (30% slab) — DTAA 1989 has no Roth exemption",
            "RMDs mandatory at 73",
        ],
        warnings=[
            f"⚠ India taxes Roth withdrawals at ~30% slab — DTAA 1989 has no Roth exemption. Roth India tax on ₹{india_tax_roth_inr/1e7:.2f}Cr.",
            "Withdraw existing Roth balance DURING RNOR window instead (India-exempt then)",
            "USD/INR exchange rate risk over decades",
            "RMDs mandatory at 73 — cannot defer forever",
        ],
    )


def scenario_ltcg_harvest(p: TaxProfile) -> ScenarioResult:
    """Harvest LTCG at 0% bracket before or in departure year."""
    gains = p.brokerage_value - p.brokerage_cost_basis
    if gains <= 0:
        return _empty("ltcg_harvest", "LTCG Harvest at 0% Rate", "No unrealised gains in brokerage.")

    ltcg = gains * p.brokerage_ltcg_pct
    stcg = gains * (1 - p.brokerage_ltcg_pct)

    # Tax if harvested in low-income year (post-departure, income = 0)
    ltcg_tax_harvested = us_ltcg_tax(ltcg, 0.0, p.filing_status)
    stcg_tax = (stcg * us_marginal_rate(stcg, p.filing_status))

    # Tax if NOT harvested and sold as non-resident later
    ltcg_tax_later = ltcg * 0.15  # non-resident rate typically 15%
    savings = max(0.0, ltcg_tax_later - ltcg_tax_harvested)

    net_inr = _inr(p.brokerage_value - ltcg_tax_harvested - stcg_tax, p.usd_inr_rate)

    return ScenarioResult(
        id="ltcg_harvest",
        name="LTCG Harvest at 0% Federal Rate",
        description=f"Realise ${ltcg:,.0f} of long-term gains in low-income year. Potential 0% federal LTCG rate saves ~${savings:,.0f} vs selling as non-resident.",
        actions=[
            "In final US tax year (low income after leaving job): sell brokerage positions",
            f"If MFJ income < $94,050: LTCG at 0% federal rate",
            "Immediately repurchase same securities to reset cost basis (wash-sale OK for gains)",
            "Transfer proceeds to India NRE account",
        ],
        timeline="In departure calendar year — ideally January to April departure",
        total_us_tax_usd=round(ltcg_tax_harvested + stcg_tax, 0),
        total_us_penalty_usd=0.0,
        total_india_tax_inr=0.0,
        net_inr_immediate=net_inr,
        net_inr_at_retirement=net_inr,
        annual_cashflow_inr=0,
        risk_level="Low",
        complexity="Low",
        best_for="Families with large unrealised gains in brokerage; departing early in year",
        key_assumptions=[
            f"Filing status: {p.filing_status.upper()} — 0% LTCG threshold: $94,050",
            f"{p.brokerage_ltcg_pct*100:.0f}% of gains are long-term (held > 1 year)",
            "Annual US income is low in departure year (left job before departure)",
        ],
        warnings=[
            "LTCG pushed into higher bracket loses the 0% benefit — model your full income carefully",
            "State capital gains tax still applies in most states",
        ],
    )


def scenario_home_sale(p: TaxProfile) -> ScenarioResult:
    """Sell US home before departure; claim Section 121 exclusion."""
    if p.us_home_fmv <= 0:
        return _empty("home_sale", "US Home Sale (Section 121)", "No US home entered.")

    gain         = p.us_home_fmv - p.us_home_cost_basis
    exclusion    = 500_000 if p.filing_status == "mfj" else 250_000
    exclusion    = exclusion if p.us_home_years_primary >= 2 else 0
    taxable_gain = max(0.0, gain - exclusion)
    ltcg_tax     = us_ltcg_tax(taxable_gain, p.annual_us_income, p.filing_status)
    st_tax       = state_tax(taxable_gain, p.us_state)
    mortgage     = p.us_home_mortgage_balance
    net_usd      = p.us_home_fmv - ltcg_tax - st_tax - mortgage
    net_inr      = _inr(net_usd, p.usd_inr_rate)
    mortgage_note = f" Mortgage payoff: ${mortgage:,.0f}." if mortgage > 0 else ""

    return ScenarioResult(
        id="home_sale",
        name="US Home Sale — Section 121 Exclusion",
        description=f"Sell home at ${p.us_home_fmv:,.0f} before departure. Gain: ${gain:,.0f}. Excluded: ${min(gain,exclusion):,.0f}. Taxable: ${taxable_gain:,.0f}.{mortgage_note}",
        actions=[
            "List home for sale 2–4 months before planned departure",
            f"Claim Section 121 exclusion (${exclusion:,.0f} MFJ — lived 2 of 5 years as primary)",
            "Close sale while still US resident to avoid non-resident complications",
            "Wire net proceeds to US account; transfer to India NRE over time",
        ],
        timeline="Sell and close 1–3 months before departure date",
        total_us_tax_usd=round(ltcg_tax + st_tax, 0),
        total_us_penalty_usd=0.0,
        total_india_tax_inr=0.0,
        net_inr_immediate=net_inr,
        net_inr_at_retirement=net_inr,
        annual_cashflow_inr=0,
        risk_level="Low",
        complexity="Low",
        best_for="Homeowners with ≥ 2 years primary residence; want to capture exclusion",
        key_assumptions=[
            f"Lived in home {p.us_home_years_primary} years as primary residence",
            f"Section 121 exclusion: ${exclusion:,.0f}",
            "Must sell while resident alien (before abandoning US residency)",
        ],
        warnings=[] if p.us_home_years_primary >= 2 else
            ["⚠ Less than 2 years primary residence — Section 121 exclusion may NOT apply"],
    )


def scenario_brokerage_transfer(p: TaxProfile) -> ScenarioResult:
    """Sell brokerage, transfer to India NRE account."""
    if p.brokerage_value <= 0:
        return _empty("brokerage_transfer", "Brokerage → India NRE Transfer", "No brokerage balance.")

    gains  = max(0.0, p.brokerage_value - p.brokerage_cost_basis)
    ltcg   = gains * p.brokerage_ltcg_pct
    stcg   = gains * (1 - p.brokerage_ltcg_pct)
    tax    = us_ltcg_tax(ltcg, p.annual_us_income, p.filing_status) + stcg * 0.22
    net_usd = p.brokerage_value - tax
    net_inr = _inr(net_usd, p.usd_inr_rate)

    return ScenarioResult(
        id="brokerage_transfer",
        name="Brokerage → India NRE Account",
        description=f"Liquidate ${p.brokerage_value:,.0f} brokerage; transfer net ${net_usd:,.0f} to NRE account. NRE interest is tax-free in India while NRI/RNOR.",
        actions=[
            "Sell all positions (stagger over a few days for large amounts)",
            "Wire USD to your US bank account (checking/savings)",
            "Wire to India NRE account — no limit on inbound remittances",
            "Invest in India: FD (NRE), mutual funds, or keep in NRE for tax-free interest",
        ],
        timeline="Can be done before or after departure",
        total_us_tax_usd=round(tax, 0),
        total_us_penalty_usd=0.0,
        total_india_tax_inr=0.0,
        net_inr_immediate=net_inr,
        net_inr_at_retirement=net_inr,
        annual_cashflow_inr=0,
        risk_level="Low",
        complexity="Low",
        best_for="Families wanting to consolidate investments in India",
        key_assumptions=["NRE account interest is tax-free in India while NRI"],
        warnings=["USD/INR exchange rate — consider transferring in tranches to average rate"],
    )


def scenario_optimal_departure_date(p: TaxProfile) -> ScenarioResult:
    """Compare January vs December departure — January departure enables 0% LTCG and low-bracket conversions."""
    savings_jan_vs_dec = 0.0
    notes = []

    # January departure: full year as non-resident; can harvest LTCG at 0% with near-zero income
    gains = max(0.0, p.brokerage_value - p.brokerage_cost_basis) * p.brokerage_ltcg_pct
    tax_jan = us_ltcg_tax(gains, 0.0, p.filing_status)
    tax_dec = us_ltcg_tax(gains, p.annual_us_income, p.filing_status)
    ltcg_savings = tax_dec - tax_jan
    if ltcg_savings > 0:
        savings_jan_vs_dec += ltcg_savings
        notes.append(f"LTCG savings vs Dec departure: ${ltcg_savings:,.0f}")

    # Roth conversion: January departure leaves full year low-income for conversion
    conv_savings = (p.k401_traditional + p.ira_traditional) * 0.05  # ~5% more tax if December
    savings_jan_vs_dec += conv_savings
    notes.append(f"Roth conversion bracket savings: ~${conv_savings:,.0f}")

    return ScenarioResult(
        id="optimal_departure_date",
        name="Optimal Departure Date — January vs December",
        description=f"Departing in January vs December of the same year could save ~${savings_jan_vs_dec:,.0f} in taxes by enabling 0% LTCG bracket and full-year low-income Roth conversions.",
        actions=[
            "Target January–April departure to maximise low-income year benefits",
            "Negotiate last pay date with employer — clear on Dec 31 vs Jan 1",
            "In final US year: harvest LTCG, do Roth conversions, sell home",
            "File dual-status return for departure year (Pub. 519)",
        ],
        timeline="Plan departure for Q1 of chosen year",
        total_us_tax_usd=round(tax_jan, 0),
        total_us_penalty_usd=0.0,
        total_india_tax_inr=0.0,
        net_inr_immediate=_inr(savings_jan_vs_dec, p.usd_inr_rate),
        net_inr_at_retirement=_inr(savings_jan_vs_dec, p.usd_inr_rate),
        annual_cashflow_inr=0,
        risk_level="Low",
        complexity="Low",
        best_for="Everyone — departure date optimisation costs nothing",
        key_assumptions=[
            f"Annual US salary: ${p.annual_us_income:,.0f} (earned only while resident)",
            "0% LTCG bracket available when annual income < $94,050 (MFJ)",
        ],
        warnings=["Consult employer about final pay period timing for H1B compliance"],
    )


def scenario_nre_routing(p: TaxProfile, rnor_years: int) -> ScenarioResult:
    """Build up NRE account during NRI/RNOR period for tax-free interest."""
    total_liquid = p.savings_checking + max(0.0, p.brokerage_value - p.brokerage_cost_basis * 0.5)
    nre_rate_pct = 7.5   # typical NRE FD rate
    annual_interest = total_liquid * p.usd_inr_rate * (nre_rate_pct / 100)
    rnor_interest_saved = annual_interest * rnor_years  # tax-free during NRI/RNOR

    return ScenarioResult(
        id="nre_routing",
        name="NRE Account Routing — Tax-Free Interest",
        description=f"Route liquid funds (${total_liquid:,.0f}) to NRE FD at ~{nre_rate_pct}% p.a. NRE interest is tax-free in India while NRI/RNOR. Saves ~₹{rnor_interest_saved:,.0f} over {rnor_years} years.",
        actions=[
            "Open NRE account with SBI/HDFC/ICICI before or immediately after arrival",
            "Wire funds from US checking to NRE account",
            "Lock in NRE Fixed Deposits at current rates (typically 7–8% p.a.)",
            "NRE interest is tax-free; NRE balance is fully repatriable",
            "After becoming ROR: interest becomes taxable — plan to shift to other instruments",
        ],
        timeline="Open NRE account in Month 1; build balance over NRI period",
        total_us_tax_usd=0.0,
        total_us_penalty_usd=0.0,
        total_india_tax_inr=0.0,
        net_inr_immediate=_inr(total_liquid, p.usd_inr_rate),
        net_inr_at_retirement=_inr(
            future_value(total_liquid, p.annual_return_pct, _years_to_retirement(p.age, p.retirement_age)),
            p.usd_inr_rate
        ),
        annual_cashflow_inr=round(annual_interest, 0),
        risk_level="Low",
        complexity="Low",
        best_for="Everyone — should be the first banking action on return",
        key_assumptions=[
            f"NRE FD rate: {nre_rate_pct}% p.a. (varies by bank)",
            "Tax-free only while NRI or RNOR",
            "Fully repatriable: can wire back to USD any time",
        ],
        warnings=["After becoming ROR (typically Year 3–4): NRE interest becomes taxable"],
    )


def scenario_rsu_timing(p: TaxProfile, rnor_years: int) -> ScenarioResult:
    """RSU/ESPP liquidation timing — vest and sell before departure."""
    if p.rsu_vested_value + p.espp_value <= 0:
        return _empty("rsu_timing", "RSU/ESPP Timing", "No RSU/ESPP balance entered.")

    # RSUs: ordinary income at vest; sell immediately after vesting
    rsu_tax = us_federal_tax(p.annual_us_income + p.rsu_vested_value, p.filing_status) - \
              us_federal_tax(p.annual_us_income, p.filing_status)

    # ESPP: discount = ordinary income; appreciation = LTCG
    espp_gain = p.espp_value - p.espp_cost_basis
    espp_tax  = us_federal_tax(p.annual_us_income + (p.espp_value * 0.15), p.filing_status) - \
                us_federal_tax(p.annual_us_income, p.filing_status)  # ~15% discount as OI

    total_val = p.rsu_vested_value + p.espp_value
    total_tax = rsu_tax + espp_tax
    net_usd   = total_val - total_tax

    return ScenarioResult(
        id="rsu_timing",
        name="RSU/ESPP — Sell Before Departure",
        description=f"Liquidate ${total_val:,.0f} in RSUs/ESPP before departure. US income tax applies but avoids India tax complexity on cross-border equity income.",
        actions=[
            "Request immediate vest of any accelerated RSUs before last day",
            "Sell all vested RSUs and ESPP shares before departure",
            "Do NOT hold unvested RSUs — cross-border vesting creates complex split-year tax issues",
            "Negotiate with employer: cash out unvested RSUs or have them vest early",
        ],
        timeline="In final 30–60 days of US employment",
        total_us_tax_usd=round(total_tax, 0),
        total_us_penalty_usd=0.0,
        total_india_tax_inr=0.0,
        net_inr_immediate=_inr(net_usd, p.usd_inr_rate),
        net_inr_at_retirement=_inr(net_usd, p.usd_inr_rate),
        annual_cashflow_inr=0,
        risk_level="Low",
        complexity="Medium",
        best_for="Employees with significant unvested RSUs; want clean break",
        key_assumptions=[
            "RSU income = ordinary income at vest; taxed at marginal rate",
            "Cross-border vest requires income apportionment — complex and often under-withheld",
        ],
        warnings=["Unvested RSUs vesting post-departure require both US and India tax filings",
                  "Employer may not cooperate with acceleration — start discussions early"],
    )


# ── Account strategy builder ──────────────────────────────────────────────────

def _add_retirement_recs(recs: list, label_prefix: str, k401_trad: float, k401_roth: float,
                          ira_trad: float, roth_ira: float, hsa_bal: float,
                          person_age: int, rnor_years: int, rate: float) -> None:
    """Add retirement account recommendations for one person (reused for both spouses)."""
    prefix = f"{label_prefix}: " if label_prefix else ""

    if k401_trad > 0:
        sepp = sepp_annual_distribution(k401_trad, person_age)
        recs.append(AccountRecommendation(
            account=f"{prefix}401(k) Traditional",
            balance_usd=k401_trad,
            strategy="Roth Conversion Ladder during RNOR" if rnor_years >= 2 else f"SEPP ${sepp:,.0f}/yr (72t)",
            timing=f"RNOR Year 1–{rnor_years}",
            reason=f"Convert up to 22% bracket/yr. SEPP {prefix.strip()}: ${sepp:,.0f}/yr. No India tax on conversion during RNOR.",
            estimated_tax_usd=round(k401_trad * 0.15, 0),
            estimated_penalty_usd=0.0,
            net_inr=_inr(k401_trad * 0.85, rate),
        ))

    if k401_roth + roth_ira > 0:
        bal = k401_roth + roth_ira
        recs.append(AccountRecommendation(
            account=f"{prefix}Roth 401(k) / Roth IRA",
            balance_usd=bal,
            strategy="Withdraw during RNOR (India-exempt) — NOT at retirement",
            timing=f"RNOR Year 1–{rnor_years} if 5-yr rule met",
            reason="⚠ India DTAA has no Roth exemption. During RNOR = tax-free. As ROR = 30% India slab.",
            estimated_tax_usd=0.0,
            estimated_penalty_usd=0.0,
            net_inr=_inr(bal, rate),
        ))

    if ira_trad > 0:
        recs.append(AccountRecommendation(
            account=f"{prefix}Traditional IRA",
            balance_usd=ira_trad,
            strategy="Include in Roth conversion ladder",
            timing="RNOR Year 1–2",
            reason="No India tax during RNOR. Convert at 0–12% US rate.",
            estimated_tax_usd=round(ira_trad * 0.12, 0),
            estimated_penalty_usd=0.0,
            net_inr=_inr(ira_trad * 0.88, rate),
        ))

    if hsa_bal > 0:
        recs.append(AccountRecommendation(
            account=f"{prefix}HSA",
            balance_usd=hsa_bal,
            strategy="Reimburse past medical receipts during RNOR (tax-free)",
            timing="Before becoming ROR",
            reason="⚠ India taxes HSA at 30% slab as ROR. Drain via receipt reimbursement — no time limit.",
            estimated_tax_usd=0.0,
            estimated_penalty_usd=0.0,
            net_inr=_inr(hsa_bal, rate),
        ))


def build_account_strategy(p: TaxProfile, rnor_years: int) -> list[AccountRecommendation]:
    rate = p.usd_inr_rate
    recs = []

    # ── Person 1 retirement accounts ─────────────────────────────────────────
    _add_retirement_recs(recs, "You", p.k401_traditional, p.k401_roth,
                         p.ira_traditional, p.roth_ira, p.hsa,
                         p.age, rnor_years, rate)

    # ── Person 2 (spouse) retirement accounts ─────────────────────────────────
    spouse_has_retirement = (
        getattr(p, "spouse_k401_traditional", 0) + getattr(p, "spouse_k401_roth", 0) +
        getattr(p, "spouse_ira_traditional", 0) + getattr(p, "spouse_roth_ira", 0) +
        getattr(p, "spouse_hsa", 0)
    )
    if spouse_has_retirement > 0:
        _add_retirement_recs(
            recs, "Spouse",
            getattr(p, "spouse_k401_traditional", 0),
            getattr(p, "spouse_k401_roth", 0),
            getattr(p, "spouse_ira_traditional", 0),
            getattr(p, "spouse_roth_ira", 0),
            getattr(p, "spouse_hsa", 0),
            p.spouse_age, rnor_years, rate,
        )

    # ── Spouse brokerage ─────────────────────────────────────────────────────
    if getattr(p, "spouse_brokerage_value", 0) > 0:
        s_gains = max(0.0, p.spouse_brokerage_value - p.spouse_brokerage_cost_basis)
        s_ltcg  = s_gains * getattr(p, "spouse_brokerage_ltcg_pct", 0.70)
        # Combined income for LTCG bracket (both spouses, departure year)
        combined_inc = p.annual_us_income + getattr(p, "spouse_annual_us_income", 0)
        s_tax   = us_ltcg_tax(s_ltcg, combined_inc, p.filing_status)
        recs.append(AccountRecommendation(
            account="Spouse: Taxable Brokerage",
            balance_usd=p.spouse_brokerage_value,
            strategy="Harvest LTCG at 0% in low-income departure year",
            timing="Departure year — coordinate with your brokerage harvest",
            reason="0% LTCG if combined MFJ income < $94,050. Time both harvests in same low-income year.",
            estimated_tax_usd=round(s_tax, 0),
            estimated_penalty_usd=0.0,
            net_inr=_inr(p.spouse_brokerage_value - s_tax, rate),
        ))

    if getattr(p, "spouse_rsu_vested_value", 0) > 0:
        s_rsu  = p.spouse_rsu_vested_value
        combined_inc = p.annual_us_income + getattr(p, "spouse_annual_us_income", 0)
        s_tax  = us_federal_tax(combined_inc + s_rsu, p.filing_status) - \
                 us_federal_tax(combined_inc, p.filing_status)
        recs.append(AccountRecommendation(
            account="Spouse: RSUs",
            balance_usd=s_rsu,
            strategy="Sell all vested RSUs before departure",
            timing="Final 30–60 days of employment",
            reason="Cross-border RSU vesting post-departure creates complex split-year sourcing.",
            estimated_tax_usd=round(s_tax, 0),
            estimated_penalty_usd=0.0,
            net_inr=_inr(s_rsu - s_tax, rate),
        ))

    if p.brokerage_value > 0:
        gains = max(0.0, p.brokerage_value - p.brokerage_cost_basis)
        ltcg  = gains * p.brokerage_ltcg_pct
        tax   = us_ltcg_tax(ltcg, 0.0, p.filing_status)
        recs.append(AccountRecommendation(
            account="Taxable Brokerage",
            balance_usd=p.brokerage_value,
            strategy="Harvest LTCG at 0% in low-income departure year",
            timing="January–April of departure year",
            reason="0% federal LTCG if taxable income < $94,050 (MFJ). Reset cost basis.",
            estimated_tax_usd=round(tax, 0),
            estimated_penalty_usd=0.0,
            net_inr=_inr(p.brokerage_value - tax, rate),
        ))

    if p.us_home_fmv > 0:
        gain      = max(0.0, p.us_home_fmv - p.us_home_cost_basis)
        exclusion = 500_000 if p.filing_status == "mfj" else 250_000
        exclusion = exclusion if p.us_home_years_primary >= 2 else 0
        taxable   = max(0.0, gain - exclusion)
        tax       = us_ltcg_tax(taxable, p.annual_us_income, p.filing_status) + state_tax(taxable, p.us_state)
        mortgage  = p.us_home_mortgage_balance
        recs.append(AccountRecommendation(
            account="US Real Estate",
            balance_usd=p.us_home_fmv,
            strategy="Sell before departure — claim Section 121 exclusion",
            timing="2–4 months before departure",
            reason=f"${exclusion:,.0f} gain excluded (MFJ, 2-year rule). Only ${taxable:,.0f} taxable." + (f" Mortgage payoff: ${mortgage:,.0f}." if mortgage > 0 else ""),
            estimated_tax_usd=round(tax, 0),
            estimated_penalty_usd=0.0,
            net_inr=_inr(p.us_home_fmv - tax - mortgage, rate),
        ))

    if p.savings_checking > 0:
        recs.append(AccountRecommendation(
            account="Savings / Checking",
            balance_usd=p.savings_checking,
            strategy="Wire to India NRE account",
            timing="Immediately after arrival in India",
            reason="NRE account: tax-free interest, fully repatriable. No taxes on transfer.",
            estimated_tax_usd=0.0,
            estimated_penalty_usd=0.0,
            net_inr=_inr(p.savings_checking, rate),
        ))

    if getattr(p, "plan_529", 0) > 0:
        bal = p.plan_529
        # India has no 529 equivalent; DTAA has no protection.
        # Non-qualified withdrawal: 10% penalty + income tax on earnings portion (~30% of balance typically)
        earnings_est = bal * 0.40   # assume 40% of balance is earnings
        penalty = earnings_est * 0.10
        us_tax  = us_federal_tax(earnings_est, p.filing_status)
        india_tax_if_ror = bal * rate * 0.30
        recs.append(AccountRecommendation(
            account="529 College Savings Plan",
            balance_usd=bal,
            strategy="Use for US/qualified education OR withdraw during RNOR (India-exempt)",
            timing="Before becoming ROR if not used for education",
            reason=(
                "⚠ India DTAA has NO 529 exemption. ROR withdrawal = 30% India slab. "
                "Best: use for beneficiary's qualified education expenses (US tax-free). "
                "Or withdraw during RNOR when India cannot tax foreign income."
            ),
            estimated_tax_usd=round(us_tax + penalty, 0),
            estimated_penalty_usd=round(penalty, 0),
            net_inr=_inr(bal - us_tax - penalty, rate),
        ))

    if getattr(p, "deferred_comp", 0) > 0:
        val    = p.deferred_comp
        us_tax = us_federal_tax(p.annual_us_income + val, p.filing_status) - \
                 us_federal_tax(p.annual_us_income, p.filing_status)
        recs.append(AccountRecommendation(
            account="Deferred Compensation",
            balance_usd=val,
            strategy="Receive/accelerate before departure date if possible",
            timing="Before final US paycheck date",
            reason=(
                "Deferred comp received while US resident = US source income only. "
                "Received after departure = split-source apportionment required (complex). "
                "Negotiate payout before departure to simplify."
            ),
            estimated_tax_usd=round(us_tax, 0),
            estimated_penalty_usd=0.0,
            net_inr=_inr(val - us_tax, rate),
        ))

    if getattr(p, "nro_balance", 0) > 0:
        bal    = p.nro_balance
        tds    = bal * rate * 0.30   # 30% TDS on NRO interest (NRI rate)
        recs.append(AccountRecommendation(
            account="India NRO Account",
            balance_usd=bal,
            strategy="Consolidate → NRE or repatriate to US before becoming ROR",
            timing="As soon as possible during NRI/RNOR",
            reason=(
                "NRO interest: 30% TDS. NRO repatriation limit: $1M/year (needs CA certificate). "
                "Transfer NRO funds to NRE while still NRI/RNOR — simpler repatriation rules."
            ),
            estimated_tax_usd=0.0,
            estimated_penalty_usd=0.0,
            net_inr=_inr(bal * 0.70, rate),   # after TDS on interest portion
        ))

    return recs


# ── RNOR window planner ───────────────────────────────────────────────────────

def build_rnor_window(p: TaxProfile, rnor_years: int) -> list[RNORYear]:
    dep_year = int(p.departure_date[:4])
    window   = []

    for i in range(6):
        cal_year = dep_year + i
        if i == 0:
            status = "NRI (departure year)"
            foreign_taxable = False
            actions = [
                "File dual-status US return (Form 1040 + 1040-NR)",
                "Open NRE/NRO accounts",
                "Inform RBI of return (RBI Form NRI-1)",
                "Harvest LTCG in low-income period",
                "File FBAR if foreign accounts > $10k",
            ]
        elif i <= rnor_years:
            status = f"RNOR Year {i}"
            foreign_taxable = False
            actions = [
                "File ITR — declare only India-sourced income",
                "Schedule FA: declare all US accounts (mandatory even as RNOR)",
                "Do Roth conversions — US tax only, no India tax on foreign income",
                "Continue SEPP withdrawals if applicable",
                "Convert NRI accounts to resident accounts before deadline",
            ]
            if i == 1:
                actions.insert(0, "Begin 401k Roth conversion ladder")
        else:
            status = "ROR — Worldwide income taxable"
            foreign_taxable = True
            actions = [
                "All global income taxable in India — claim DTAA credit (Form 67) for US taxes",
                "⚠ LRS cap: outward USD transfers now limited to $250k/year — plan large moves before this",
                "NRE interest now taxable — shift idle NRE funds to PPF / ELSS / direct equities",
                "File Schedule FA + Schedule FSI with ITR — both mandatory for ROR",
                "⚠ PFIC alert: Indian mutual funds trigger Form 8621 (US) — consider direct stocks instead",
                "Roth + HSA withdrawals taxable in India at 30% slab — should have drained during RNOR",
                "Claim Foreign Tax Credit (Form 1116) on US return for India taxes paid",
            ]

        window.append(RNORYear(
            year=cal_year,
            fiscal_year=f"FY {cal_year}-{str(cal_year+1)[2:]}",
            status=status,
            india_foreign_income_taxable=foreign_taxable,
            recommended_actions=actions,
        ))

    return window


# ── Compliance checklist ──────────────────────────────────────────────────────

def build_compliance_checklist(p: TaxProfile, rnor_years: int) -> list[ComplianceItem]:
    dep_year = int(p.departure_date[:4])
    return [
        ComplianceItem("US Filing", "File dual-status US return (Form 1040 + 1040-NR) for departure year",
                       f"April 15, {dep_year+1}", "Interest + penalties on unpaid tax", "Critical"),
        ComplianceItem("US Filing", "File FBAR (FinCEN 114) if any foreign account > $10,000",
                       f"April 15, {dep_year+1} (auto-extended to Oct 15)", "$10,000–$100,000 per violation", "Critical"),
        ComplianceItem("US Filing", "File Form 8938 (FATCA) if foreign assets > $50,000",
                       f"With tax return", "$10,000 penalty + 40% underpayment penalty", "Critical"),
        ComplianceItem("US Filing", "Submit W-8BEN to 401k/IRA custodian (claim non-resident status)",
                       "Within 30 days of departure", "30% withholding instead of treaty 25%", "Important"),
        ComplianceItem("US Filing", "File Form W-8BEN-E with US brokerage if keeping accounts",
                       "Before first distribution", "Over-withholding", "Important"),
        ComplianceItem("India Filing", "File ITR with Schedule FA (foreign assets) every year",
                       "July 31 each year", "Black Money Act — up to ₹10 crore penalty + 3 years jail", "Critical"),
        ComplianceItem("India Filing", "Declare all US accounts in Schedule FA even as NRI/RNOR",
                       "With annual ITR", "Same as above", "Critical"),
        ComplianceItem("India Filing", "Claim DTAA credit for US taxes paid (Form 67)",
                       "Before filing ITR", "Lose DTAA credit; pay double tax", "Important"),
        ComplianceItem("FEMA/RBI", "Inform RBI of return to India (RBI Circular 2003)",
                       "Within reasonable time after return", "FEMA violation", "Important"),
        ComplianceItem("FEMA/RBI", "Convert NRO account to resident account after becoming ROR",
                       f"By end of FY {dep_year+rnor_years+1}", "FEMA violation", "Important"),
        ComplianceItem("Banking", "Open NRE account immediately upon arrival",
                       "Month 1", "Miss tax-free interest opportunity", "Important"),
        ComplianceItem("Banking", "Keep 401k funds in US custodian until strategic withdrawal — do NOT close account",
                       "Ongoing", "Early closure = 10% penalty + full tax", "Advisory"),
        ComplianceItem("US Filing", "Notify SSA (Social Security) of address change",
                       "At departure", "Future benefit delivery issues", "Advisory"),
        ComplianceItem("HSA", "Gather ALL qualified medical expense receipts since HSA was opened (no time limit for reimbursement)",
                       "Before becoming ROR", "Lose tax-free withdrawal opportunity — India taxes HSA distributions at 30% slab", "Critical"),
        ComplianceItem("HSA", "Withdraw HSA via receipt reimbursement DURING RNOR — India-exempt then; taxable as ROR",
                       f"RNOR window (before FY {dep_year+rnor_years+1})", "India slab tax on full HSA balance if withdrawn as ROR", "Important"),
        ComplianceItem("HSA", "Declare HSA account in Schedule FA (India ITR) — it is a foreign financial account",
                       "With annual ITR", "Black Money Act penalty", "Critical"),
        ComplianceItem("Roth IRA", "Withdraw existing Roth balance DURING RNOR — India-exempt then; India taxes Roth at 30% slab as ROR",
                       f"RNOR window (before FY {dep_year+rnor_years+1})", f"India 30% slab tax on full Roth value if withdrawn as ROR", "Critical"),
        ComplianceItem("Roth IRA", "Declare Roth IRA in Schedule FA annually — India does not recognise Roth exemption",
                       "With annual ITR", "Black Money Act penalty", "Critical"),

        # ── Section 89A / Form 10EE ────────────────────────────────────────────
        *([
            ComplianceItem("Section 89A", (
                "FILE FORM 10EE in the FIRST YEAR of ROR status — this is the single most impactful India tax action "
                "for returning H1B holders with a 401k/IRA. Section 89A (Finance Act 2021) converts India's default "
                "accrual-basis taxation of your 401k to receipt-basis: India taxes you ONLY when you actually withdraw, "
                "not annually on dividends/interest earned inside the account. Without Form 10EE, "
                f"dividends and interest credited inside your 401k/IRA each year are taxable in India at your slab rate "
                "even though no money left the account. File before the ITR due date (31 July for non-audit cases) "
                "of the first ROR assessment year. Per ITAT Mumbai 2025 (Jignesh Naresh Jariwala), "
                "once filed it applies to all future years — no annual re-filing required."
            ),
            f"First ROR year ITR deadline (31 July FY {dep_year+rnor_years+1} or 31 October if audit)",
            "Annual Indian tax on 401k dividends/interest at slab rates (up to 30%) for every ROR year without this filing — "
            "potentially lakhs of rupees per year on a large 401k balance", "Critical"),
        ] if (p.k401_traditional + p.ira_traditional) > 0 else []),

        *([
            ComplianceItem("Section 89A", (
                "File ITR-2 or ITR-3 (NOT ITR-1 or ITR-4) — Indian taxpayers holding a 401k, IRA, or any foreign "
                "retirement account are explicitly required to use ITR-2 (no business income) or ITR-3 (with business income). "
                "Filing ITR-1 (Sahaj) or ITR-4 (Sugam) is technically invalid and could result in a defective return notice. "
                "This requirement applies from AY 2026-27 onward."
            ),
            "Every ITR filing once ROR",
            "Defective return; potential disallowance of Section 89A claim; Black Money Act exposure", "Critical"),
        ] if (p.k401_traditional + p.ira_traditional) > 0 else []),

        *([
            ComplianceItem("Section 89A", (
                "Roth IRA and Section 89A — gray area requiring a CA opinion. "
                "Section 89A / Rule 21AAA defers Indian taxation to the year income is 'taxed in the foreign country'. "
                "Qualified Roth IRA withdrawals are TAX-FREE in the US — creating no triggering event for the deferral. "
                "Without a clear CBDT clarification, India could either (a) tax Roth growth annually without the deferral, "
                "or (b) treat the eventual withdrawal as taxable in India. "
                "Withdraw Roth balance DURING RNOR (India-exempt period) to sidestep this ambiguity entirely."
            ),
            f"Before becoming ROR (RNOR window until {dep_year+rnor_years})",
            "Potentially large unexpected Indian tax liability on Roth IRA income if ROR without CBDT clarification", "Important"),
        ] if (p.k401_roth + p.roth_ira) > 0 else []),

        *([
            ComplianceItem("Section 89A", (
                "Schedule FA — declare your 401k/IRA in Table A2 (retirement accounts) EVERY YEAR even during RNOR. "
                "The Black Money Act applies to undisclosed foreign assets regardless of residency status. "
                "Also: in the year of actual withdrawal from the 401k (after filing Form 10EE), "
                "include the withdrawal amount in Schedule FSI (Foreign Source Income) and file Form 67 "
                "to claim Foreign Tax Credit for US withholding taxes — this prevents double taxation."
            ),
            "Every ITR year including RNOR",
            "Black Money Act: up to ₹10 crore penalty + 3 years imprisonment for undisclosed foreign assets", "Critical"),
        ] if (p.k401_traditional + p.ira_traditional + p.k401_roth + p.roth_ira) > 0 else []),

        # ── Newly added gaps ──────────────────────────────────────────────────
        ComplianceItem("State Tax", f"Formally terminate {p.us_state} domicile before departure — change voter registration, close state bank accounts, surrender driver's licence, file part-year return",
                       "Before departure", f"{p.us_state} (esp. CA/NY) can assert residency and tax worldwide income indefinitely if domicile not cut", "Critical"),
        ComplianceItem("US Filing", "File Form 8621 annually if investing in Indian mutual funds, ETFs, or foreign funds (PFIC rules)",
                       "With US tax return each year", "Up to $10,000 penalty per unreported PFIC; excess distribution tax is punitive", "Critical"),
        ComplianceItem("US Filing", "File Form 3520 if receiving gifts > $100k from non-US persons (family in India) or if India EPF/NPS is a foreign trust",
                       "With US tax return", "Penalty = 35% of unreported amount", "Important"),
        ComplianceItem("India Filing", "File Schedule FSI (foreign source income) with ITR every year as ROR — separate from Schedule FA",
                       "With annual ITR once ROR", "Incomplete ITR; potential penalty", "Important"),
        ComplianceItem("India Filing", "Claim Foreign Tax Credit via Form 67 before ITR deadline — submit online on income tax portal",
                       "Before July 31 each year", "Lose DTAA credit permanently if missed — pay double tax", "Critical"),
        ComplianceItem("FEMA/LRS", f"Plan ALL large outward transfers (USD to US) BEFORE becoming ROR in FY {dep_year+rnor_years+1} — LRS cap of $250k/year applies to ROR residents, not NRI/RNOR",
                       f"Before FY {dep_year+rnor_years+1}", "Post-ROR outward remittances capped at $250k/year — cannot move large amounts freely", "Critical"),
        ComplianceItem("FEMA/LRS", "Avoid TCS on LRS remittances (20% on amounts > ₹7L) — NRI/RNOR status exempts you; complete large transfers before becoming ROR",
                       f"Before FY {dep_year+rnor_years+1}", "20% TCS collected by bank (refundable but locks up capital until ITR refund)", "Important"),
        ComplianceItem("Social Security", f"Check Social Security quarters earned ({getattr(p,'ss_quarters_earned',0)} of 40 required) — No US-India Totalization Agreement; SS taxes paid on H1B are not recoverable unless you reach 40 quarters",
                       "Verify at ssa.gov/myaccount", "SS taxes lost if < 40 quarters and you don't return to US employment", "Advisory"),
        ComplianceItem("Banking", "Drain NRO account during NRI/RNOR — NRO interest taxed at 30% TDS; transfer to NRE (repatriable, tax-free interest) while NRI",
                       "Before becoming ROR", "NRO interest taxable even as NRI; repatriation becomes harder after ROR", "Important"),
        ComplianceItem("Investment", f"After becoming ROR (FY {dep_year+rnor_years+1}): NRE interest becomes taxable — shift to PPF (Section 80C, maturity tax-free), ELSS, or Sukanya Samriddhi for tax-efficient returns",
                       f"From FY {dep_year+rnor_years+1}", "NRE FD interest fully taxable as ROR; missing better tax-efficient India alternatives", "Advisory"),
        ComplianceItem("Investment", "DO NOT invest in Indian mutual funds without understanding PFIC rules — each MF is a PFIC; requires Form 8621 annually with US return. Consider direct India stocks instead (not PFICs)",
                       "Before investing in India", "PFIC excess distribution regime is punitive; effectively eliminates the benefit of Indian MF growth", "Critical"),

        # ── Pre-Departure action items ────────────────────────────────────────
        *([
            ComplianceItem("Pre-Departure", "Verify brokerage NRI policy — Vanguard typically closes non-resident accounts; Fidelity/Schwab restrict trading; Interactive Brokers is most NRI-friendly. Transfer to a NRI-friendly custodian BEFORE departure",
                           "6 months before departure", "Brokerage may force liquidation at worst time; gains triggered unexpectedly", "Critical"),
            ComplianceItem("Pre-Departure", f"Roll 401k to two separate IRAs (Split IRA strategy): direct trustee-to-trustee rollover to avoid 20% mandatory withholding. Must be completed before SEPP is initiated",
                           "3–6 months before departure", "Cannot initiate SEPP inside employer 401k plan; IRA required. Direct rollover avoids 20% withholding.", "Critical"),
            ComplianceItem("Pre-Departure", f"Liquidate brokerage gains before departure — LTCG tax rate as US resident (0%/15%/20%) is lower than non-resident rate (typically 30%); §121 exclusion applies to home only as resident",
                           "Departure year — while still resident", "Non-resident LTCG taxed at 30% flat; no 0% bracket available", "Critical"),
        ] if p.brokerage_value > 0 or (p.k401_traditional + p.ira_traditional) > 0 else []),

        *([
            ComplianceItem("Pre-Departure", "Close home sale WHILE still a US resident — if title transfers after departure, FIRPTA requires buyer to withhold 15% of gross sale price. File Form 8288-B to request IRS exemption/reduction if sale must close after departure",
                           f"Before departure date ({p.departure_date[:10]})", "15% FIRPTA withholding on gross proceeds (not just gain) if sold as non-resident; §121 exclusion still available but process is complex", "Critical"),
        ] if p.us_home_fmv > 0 else []),

        *([
            ComplianceItem("Pre-Departure", "Set up SEPP 72(t) WHILE still a US resident — file IRS Form 5329 documenting the 72(t) exception. Custodian may refuse to honour SEPP elections submitted after you become a non-resident alien",
                           f"Before {p.departure_date[:10]}", "Custodian defaults to 30% NRA withholding; retroactive SEPP election is not recognised by IRS", "Critical"),
            ComplianceItem("Pre-Departure", "Do NOT roll all 401k into one IRA before SEPP — create TWO separate IRAs: small SEPP IRA + large Growth IRA. Once SEPP starts on an IRA pool, that pool is locked for the required period",
                           "Before SEPP initiation", "Entire IRA balance becomes subject to SEPP constraints if rolled into one account before setup", "Important"),
        ] if (p.k401_traditional + p.ira_traditional) > 0 and getattr(p, "k401_strategy", "sepp") != "roth_only" else []),

        ComplianceItem("Pre-Departure", "Open India NRE account 2–3 months before departure — processing takes 2–4 weeks; required to receive USD wire transfers tax-free. NRO account: convert existing India savings account or open new one",
                       "2–3 months before departure", "Cannot wire US proceeds to India without an NRE account; delay = missed NRE FD rates", "Critical"),

        ComplianceItem("Pre-Departure", f"Formally sever {p.us_state} domicile BEFORE departure: change voter registration, close state bank accounts, surrender driver's licence, update employer payroll address, file part-year state return",
                       "Before departure", f"{'CA/NY' if p.us_state in ('CA','NY') else p.us_state} aggressively audits domicile; can assert residency and tax worldwide income for years after departure", "Critical"),

        # ── Brokerage / custodian verification ───────────────────────────────
        ComplianceItem("Brokerage", "H1B holders CAN hold US IRA and brokerage accounts — but custodian may require a US mailing address. Arrange a forwarding address (family member or service) before departure",
                       "Before departure", "Account may be frozen or closed without a valid US address on file", "Important"),

        ComplianceItem("Brokerage", "File IRS Form W-8BEN with every US financial institution (401k custodian, IRA custodian, brokerage, dividend-paying stocks) to claim treaty-reduced 25% rate — without it, payers default to 30% NRA withholding",
                       "Within 30 days of departure; renew every 3 years", "Pay 30% withholding instead of 25% treaty rate on all US distributions; over-withholding recoverable only via US tax return", "Important"),

        # ── Children-specific items ───────────────────────────────────────────
        *([
            ComplianceItem("Gifting", f"File Form 709 (gift tax return) for gifts over $18,000/child/year — no tax owed if under lifetime exemption but return is mandatory. For 529 superfunding ($90,000 per US-citizen child in year 1), Form 709 is required to elect 5-year spread",
                           "By April 15 for each gift year", "IRS can recharacterise undisclosed gifts; lifetime exemption tracking breaks down", "Important"),
            ComplianceItem("Gifting", "529 plans for US-citizen children studying in India: most Indian universities are NOT on the federal eligible institution list — 529 earnings used at ineligible schools trigger income tax + 10% penalty. Verify school eligibility before funding",
                           "Before enrolling child in Indian school", "529 earnings taxed + 10% penalty if used at non-eligible foreign institution", "Important"),
        ] if getattr(p, "children_us_citizen", 0) > 0 else []),

        *([
            ComplianceItem("Gifting", "Gifts to Indian-resident children: must route via NRO account (not NRE). Once you become ROR, outward transfers to Indian residents fall under LRS cap ($250k/year). Structure large transfers while still NRI/RNOR",
                           f"Before FY {dep_year+rnor_years+1}", "Post-ROR outward transfers capped; cannot freely send large amounts to Indian-resident children", "Important"),
        ] if getattr(p, "children_india_citizen", 0) > 0 else []),

        # ── Model assumptions & limitations ──────────────────────────────────
        ComplianceItem("Model Limits", "DUAL-STATUS RETURN: Departure year is a dual-status return — you cannot take the standard deduction; must itemize. This calculator uses full-year standard deduction and may UNDERSTATE departure-year US tax. Use a cross-border CPA for the actual return",
                       "At tax filing", "Underestimated departure-year tax liability", "Critical"),

        ComplianceItem("Model Limits", "ROTH 5-YEAR CONVERSION CLOCK: Each Roth conversion starts its own 5-year clock. Withdrawing a conversion within 5 years triggers 10% penalty on that conversion amount (even past age 59½). The model does NOT enforce this rule — plan withdrawals carefully",
                       "Ongoing — every Roth conversion year", "10% penalty on Roth conversion amounts withdrawn before the 5-year clock expires", "Important"),

        ComplianceItem("Model Limits", "CALIFORNIA / HIGH-TAX STATES: CA does not recognise federal tax treaties. CA-sourced income (rental, deferred comp vesting, partial-year income) is taxable in CA even during RNOR. The model uses a flat CA rate and may mis-estimate low-income-year CA tax",
                       "Departure year and any year with CA-sourced income", "Unexpected CA state tax bill", "Important"),

        ComplianceItem("Model Limits", "AMT RISK: Large Roth conversions ($150k+/year) may trigger Alternative Minimum Tax. The model does not calculate AMT. Verify with a CPA before executing large conversions",
                       "RNOR years with conversions", "AMT reduces the benefit of low-bracket Roth conversion strategy", "Advisory"),

        ComplianceItem("Model Limits", "INDIA BLACK MONEY ACT: All US financial accounts (401k, IRA, brokerage, bank) must be declared in Schedule FA of India ITR every year — even as NRI/RNOR. Non-declaration is a criminal offence. The model does not calculate India penalties",
                       "Every ITR filing", "Up to ₹10 crore penalty + 3 years imprisonment", "Critical"),
    ]


# ── Cashflow timeline ─────────────────────────────────────────────────────────

def build_cashflow_timeline(p: TaxProfile, rnor_years: int) -> list[CashflowYear]:
    """
    Year-by-year optimal cashflow plan from departure to retirement + 2 years.

    Strategy applied:
      Departure year : sell home (§121), harvest LTCG, liquidate RSUs, wire savings → NRE
      RNOR Y1–N     : Roth conversion ladder (stays in Roth) + SEPP income → NRE
      ROR years     : SEPP continues (India tax applies); NRE interest taxable
      Retirement    : Withdraw Roth (tax-free) + 401k at treaty rate
    """
    dep_year  = int(p.departure_date[:4])
    ret_year  = dep_year + _years_to_retirement(p.age, p.retirement_age)
    end_year  = ret_year + 2
    rate      = p.usd_inr_rate
    nre_rate  = 0.075   # 7.5% NRE/FD interest rate

    # ── Mutable state ──────────────────────────────────────────────────────────
    strategy   = getattr(p, "k401_strategy", "sepp")
    trad_total = p.k401_traditional + p.ira_traditional

    if strategy == "sepp_split" and trad_total > 0:
        split_pct  = max(0.05, min(0.95, getattr(p, "k401_sepp_split_pct", 0.30)))
        sepp_ira   = trad_total * split_pct        # small IRA — SEPP runs from here only
        growth_ira = trad_total * (1 - split_pct)  # large IRA — Roth-converted during RNOR
    else:
        sepp_ira   = trad_total
        growth_ira = 0.0

    trad_bal   = sepp_ira        # only the SEPP IRA is tracked through the normal SEPP path
    growth_bal = growth_ira      # Growth IRA is converted to Roth during RNOR
    roth_bal   = p.k401_roth + p.roth_ira
    india_bal  = 0.0

    # For roth_only strategy: no SEPP at all; everything goes to Roth conversion
    if strategy == "roth_only":
        trad_bal  = trad_total
        growth_bal = 0.0

    sepp_dist  = (sepp_annual_distribution(trad_bal, p.age) if trad_bal > 0 and strategy != "roth_only" else 0.0)

    # SEPP 72(t) breakage tracking
    sepp_start_year  = dep_year + 1
    sepp_safe_year   = sepp_start_year + max(5, 59 - p.age)
    sepp_cumulative  = 0.0

    # Section 89A / Form 10EE benefit — annual India tax saved on 401k growth during ROR years
    # India would tax annual 401k dividends/interest at ~30% slab without Form 10EE
    s89a_note_added  = False    # emit the note once in the first ROR year

    # Annual gift exclusion for US-citizen children (departs from India balance)
    annual_gift_exclusion = 18_000   # 2024 limit per recipient
    us_kid_gifts_per_year = annual_gift_exclusion * getattr(p, "children_us_citizen", 0)

    # Roth conversion params
    roth_convert_per_year = 94_300.0
    roth_5yr_lock: list[float] = []

    timeline: list[CashflowYear] = []

    for yr_offset in range(end_year - dep_year + 1):
        cal_year = dep_year + yr_offset
        is_rnor  = 0 < yr_offset <= rnor_years
        is_nri   = yr_offset == 0
        is_ror   = not is_nri and not is_rnor and cal_year < ret_year
        is_ret   = cal_year >= ret_year

        fy         = f"FY {cal_year}-{str(cal_year+1)[2:]}"
        actions:   list[str]  = []
        breakdown: list[dict] = []
        us_withdrawn = 0.0
        us_tax       = 0.0
        india_tax    = 0.0
        net_to_india = 0.0   # USD that flows to India this year
        india_bal_prev = india_bal   # snapshot before this year's interest

        # ── Grow balances from last year ────────────────────────────────────
        if yr_offset > 0:
            trad_bal   *= (1 + p.annual_return_pct / 100)
            growth_bal *= (1 + p.annual_return_pct / 100)
            roth_bal   *= (1 + p.annual_return_pct / 100)

        # ── Departure year: one-time liquidations ───────────────────────────
        if is_nri:
            status = "NRI (Departure Year)"

            # Home sale
            home_ltcg_taxable = 0.0
            if p.us_home_fmv > 0:
                gain      = max(0.0, p.us_home_fmv - p.us_home_cost_basis)
                excl      = (500_000 if p.filing_status == "mfj" else 250_000) if p.us_home_years_primary >= 2 else 0
                taxable   = max(0.0, gain - excl)
                home_ltcg_taxable = taxable
                fed_home  = us_ltcg_tax(taxable, p.annual_us_income, p.filing_status)
                st_home   = state_tax(taxable, p.us_state)
                home_tax  = fed_home + st_home
                mortgage  = p.us_home_mortgage_balance
                net_home  = p.us_home_fmv - home_tax - mortgage
                us_withdrawn += p.us_home_fmv
                us_tax       += home_tax
                net_to_india += net_home
                mortgage_str = f", mortgage payoff ${mortgage:,.0f}" if mortgage > 0 else ""
                actions.append(f"Sell CA home → net ${net_home:,.0f} (§121 exclusion ${excl:,.0f}{mortgage_str})")
                st_rate = STATE_TAX_RATE.get(p.us_state.upper(), 0.05)
                fed_rate_pct = (fed_home / taxable * 100) if taxable > 0 else 0
                bdown_lines = [
                    {"l": "Sale Price (FMV)",                          "v": f"${p.us_home_fmv:,.0f}"},
                    {"l": "Cost Basis",                                 "v": f"-${p.us_home_cost_basis:,.0f}"},
                    {"l": "Gross Capital Gain",                         "v": f"${gain:,.0f}", "sep": True},
                    {"l": f"§121 Exclusion ({p.filing_status.upper()}, {p.us_home_years_primary} yrs primary)", "v": f"-${excl:,.0f}", "color": "green"},
                    {"l": "Taxable Gain",                               "v": f"${taxable:,.0f}", "sep": True, "bold": True},
                    {"l": f"Federal LTCG ({fed_rate_pct:.0f}%)",        "v": f"-${fed_home:,.0f}", "color": "red"},
                    {"l": f"State Tax — {p.us_state} ({st_rate*100:.1f}%)", "v": f"-${st_home:,.0f}", "color": "red"},
                    {"l": "Total Tax",                                  "v": f"-${home_tax:,.0f}", "sep": True, "bold": True},
                    {"l": "After-Tax Proceeds",                         "v": f"${p.us_home_fmv - home_tax:,.0f}"},
                ]
                if mortgage > 0:
                    bdown_lines.append({"l": "Mortgage Payoff", "v": f"-${mortgage:,.0f}", "color": "red", "note": "Loan balance settled at closing"})
                bdown_lines.append({"l": "Net to India", "v": f"${net_home:,.0f}", "bold": True, "color": "green"})
                breakdown.append({"label": "🏠 Home Sale — §121 Exclusion", "type": "home_sale", "lines": bdown_lines, "net_usd": round(net_home, 0)})

            # LTCG harvest — stack on top of W-2 + home sale LTCG already in this year
            if p.brokerage_value > p.brokerage_cost_basis:
                gains        = p.brokerage_value - p.brokerage_cost_basis
                ltcg         = gains * p.brokerage_ltcg_pct
                stcg         = gains * (1 - p.brokerage_ltcg_pct)
                income_base  = p.annual_us_income + home_ltcg_taxable
                fed_brk      = us_ltcg_tax(ltcg, income_base, p.filing_status)
                st_brk       = state_tax(ltcg, p.us_state)
                brk_tax      = fed_brk + st_brk
                net_brk      = p.brokerage_value - brk_tax
                us_withdrawn += p.brokerage_value
                us_tax       += brk_tax
                net_to_india += net_brk
                actions.append(f"Harvest brokerage LTCG → net ${net_brk:,.0f}")
                st_rate  = STATE_TAX_RATE.get(p.us_state.upper(), 0.05)
                fed_rate_pct = (fed_brk / ltcg * 100) if ltcg > 0 else 0
                brk_lines = [
                    {"l": "Portfolio Value",                       "v": f"${p.brokerage_value:,.0f}"},
                    {"l": "Cost Basis",                            "v": f"-${p.brokerage_cost_basis:,.0f}"},
                    {"l": "Total Gains",                           "v": f"${gains:,.0f}", "sep": True},
                    {"l": f"LTCG Portion ({p.brokerage_ltcg_pct*100:.0f}% held > 1 yr)", "v": f"${ltcg:,.0f}", "color": "green"},
                    {"l": f"STCG Portion ({(1-p.brokerage_ltcg_pct)*100:.0f}% held ≤ 1 yr)", "v": f"${stcg:,.0f}", "note": "Taxed as ordinary income (blended into marginal rate)"},
                    {"l": "Income Base for LTCG Rate",             "v": f"${income_base:,.0f}", "note": "W-2 + home sale LTCG stacked to determine bracket"},
                    {"l": f"Federal LTCG ({fed_rate_pct:.0f}%)",   "v": f"-${fed_brk:,.0f}", "color": "red"},
                    {"l": f"State Tax — {p.us_state} ({st_rate*100:.1f}%)", "v": f"-${st_brk:,.0f}", "color": "red"},
                    {"l": "Total Tax",                             "v": f"-${brk_tax:,.0f}", "sep": True, "bold": True},
                    {"l": "Net to India",                          "v": f"${net_brk:,.0f}", "bold": True, "color": "green"},
                ]
                breakdown.append({"label": "📈 Brokerage LTCG Harvest", "type": "brokerage", "lines": brk_lines, "net_usd": round(net_brk, 0)})

            # RSU / ESPP
            if p.rsu_vested_value + p.espp_value > 0:
                equity_val = p.rsu_vested_value + p.espp_value
                eq_tax     = us_federal_tax(p.annual_us_income + equity_val, p.filing_status) - \
                             us_federal_tax(p.annual_us_income, p.filing_status)
                net_eq     = equity_val - eq_tax
                us_withdrawn += equity_val
                us_tax       += eq_tax
                net_to_india += net_eq
                actions.append(f"Liquidate RSUs/ESPP → net ${net_eq:,.0f}")
                marg_rate = (eq_tax / equity_val * 100) if equity_val > 0 else 0
                breakdown.append({"label": "📦 RSU / ESPP Liquidation", "type": "rsu_espp", "lines": [
                    {"l": "RSU Vested Value",               "v": f"${p.rsu_vested_value:,.0f}"},
                    {"l": "ESPP Value",                     "v": f"${p.espp_value:,.0f}"},
                    {"l": "Total Equity Value",             "v": f"${equity_val:,.0f}", "sep": True},
                    {"l": "Taxed as Ordinary Income (W-2)", "v": "", "note": "RSU fair market value at vest = wages"},
                    {"l": f"Federal Marginal Tax ({marg_rate:.0f}% blended)", "v": f"-${eq_tax:,.0f}", "color": "red"},
                    {"l": "State Tax",                      "v": "Included above", "note": "State tax not computed separately for RSU"},
                    {"l": "Early Withdrawal Penalty",       "v": "N/A", "note": "RSUs are not retirement accounts"},
                    {"l": "Total Tax",                      "v": f"-${eq_tax:,.0f}", "sep": True, "bold": True},
                    {"l": "Net to India",                   "v": f"${net_eq:,.0f}", "bold": True, "color": "green"},
                ], "net_usd": round(net_eq, 0)})

            # Savings & checking
            if p.savings_checking > 0:
                net_to_india += p.savings_checking
                us_withdrawn += p.savings_checking
                actions.append(f"Wire savings ${p.savings_checking:,.0f} → NRE account")
                breakdown.append({"label": "💵 Savings & Checking Wire", "type": "savings", "lines": [
                    {"l": "US Savings + Checking",      "v": f"${p.savings_checking:,.0f}"},
                    {"l": "Tax",                         "v": "$0", "color": "green", "note": "Already post-tax cash"},
                    {"l": "Wire / Admin Fee",            "v": "≈$25–$50", "note": "Bank wire fee — deducted by sending bank; not in model"},
                    {"l": "Net to NRE Account",          "v": f"≈${p.savings_checking:,.0f}", "bold": True, "color": "green"},
                ], "net_usd": round(p.savings_checking, 0)})

        # ── RNOR years: Roth conversion + SEPP (+ Growth IRA conversion) ───────
        elif is_rnor:
            yr_num = yr_offset
            status = f"RNOR Year {yr_num}"

            # Annual gift to US-citizen children (reduces India balance but tax-free transfer)
            if us_kid_gifts_per_year > 0 and india_bal > 0:
                gift_inr  = us_kid_gifts_per_year * rate
                india_bal = max(0, india_bal - gift_inr)
                n_kids    = getattr(p, "children_us_citizen", 0)
                actions.append(
                    f"Gift ${us_kid_gifts_per_year:,.0f} to {n_kids} US-citizen child{'ren' if n_kids>1 else ''} "
                    f"(${annual_gift_exclusion:,}/child annual exclusion — US tax-free)"
                )

            # Growth IRA Roth conversion (sepp_split strategy) — additional conversion from growth_ira
            if strategy == "sepp_split" and growth_bal > 0:
                growth_convert = min(growth_bal, roth_convert_per_year)
                if growth_convert > 0:
                    gc_tax    = us_federal_tax(growth_convert, p.filing_status)
                    growth_bal -= growth_convert
                    roth_bal   += (growth_convert - gc_tax)
                    us_withdrawn += growth_convert
                    us_tax       += gc_tax
                    roth_5yr_lock.append(growth_convert - gc_tax)
                    actions.append(f"Growth IRA Roth convert ${growth_convert:,.0f} → tax ${gc_tax:,.0f} (no India tax) → Roth += ${growth_convert-gc_tax:,.0f}")
                    eff_gc = (gc_tax / growth_convert * 100) if growth_convert > 0 else 0
                    breakdown.append({"label": f"📈 Growth IRA → Roth (RNOR Year {yr_num})", "type": "growth_ira_conversion", "lines": [
                        {"l": "Growth IRA converted",          "v": f"${growth_convert:,.0f}", "note": "IRA kept separate from SEPP IRA — no SEPP constraint"},
                        {"l": f"Federal Income Tax ({eff_gc:.1f}%)", "v": f"-${gc_tax:,.0f}", "color": "red"},
                        {"l": "Early Withdrawal Penalty",      "v": "$0", "color": "green", "note": "Conversion is not a distribution — no penalty"},
                        {"l": "India Tax (RNOR)",              "v": "$0", "color": "green"},
                        {"l": "Net to Roth",                   "v": f"${growth_convert - gc_tax:,.0f}", "bold": True, "color": "green"},
                    ], "net_usd": round(growth_convert - gc_tax, 0), "note": "Stays in US Roth"})

            # Roth conversion (stays in US Roth — no India cash yet)
            convert = min(trad_bal, roth_convert_per_year)
            if convert > 0:
                conv_tax = us_federal_tax(convert, p.filing_status)   # no other income
                trad_bal -= convert
                roth_bal += (convert - conv_tax)   # after-tax goes into Roth
                us_withdrawn += convert
                us_tax       += conv_tax
                roth_5yr_lock.append(convert - conv_tax)
                actions.append(f"Roth convert ${convert:,.0f} → pay ${conv_tax:,.0f} US tax (no India tax) → Roth += ${convert-conv_tax:,.0f}")
                std_ded = STANDARD_DEDUCTION.get(p.filing_status, 29_200)
                eff_rate = (conv_tax / convert * 100) if convert > 0 else 0
                breakdown.append({"label": f"🔄 Roth Conversion (RNOR Year {yr_num})", "type": "roth_conversion", "lines": [
                    {"l": "Amount Converted",              "v": f"${convert:,.0f}"},
                    {"l": "Other Income This Year",        "v": "$0", "note": "No salary in RNOR — maximises low bracket"},
                    {"l": f"Standard Deduction ({p.filing_status.upper()})", "v": f"-${std_ded:,.0f}"},
                    {"l": "Taxable Income",                "v": f"${max(0, convert - std_ded):,.0f}", "sep": True},
                    {"l": f"Federal Income Tax ({eff_rate:.1f}% effective)", "v": f"-${conv_tax:,.0f}", "color": "red"},
                    {"l": "Early Withdrawal Penalty",      "v": "$0", "color": "green", "note": "Conversions are not withdrawals — penalty does not apply"},
                    {"l": "India Tax (RNOR)",              "v": "$0", "color": "green", "note": "Foreign-sourced income exempt during RNOR"},
                    {"l": "Amount Added to Roth",          "v": f"${convert - conv_tax:,.0f}", "bold": True, "color": "green", "note": "Stays in US Roth — not sent to India yet"},
                ], "net_usd": round(convert - conv_tax, 0), "note": "Stays in US Roth — not wired to India"})

            # SEPP withdrawal: goes to India
            if sepp_dist > 0 and trad_bal > 0:
                sepp_tax  = 0.0   # below standard deduction if no other income
                actual    = min(sepp_dist, trad_bal)
                trad_bal -= actual
                sepp_cumulative += actual
                us_withdrawn += actual
                net_to_india += actual - sepp_tax
                penalty_exposure = sepp_cumulative * EARLY_WITHDRAWAL_PENALTY
                yrs_left = max(0, sepp_safe_year - cal_year)
                sepp_note = (
                    f"⚠ Breakage risk: modifying SEPP now triggers ${penalty_exposure:,.0f} "
                    f"retroactive penalty ({yrs_left} yr{'s' if yrs_left != 1 else ''} left in required period)"
                    if yrs_left > 0 else
                    "✓ SEPP safe-harbour complete — stream can now be modified without penalty"
                )
                actions.append(f"SEPP 72(t) ${actual:,.0f} → India NRE (no US tax, no India tax)")
                actions.append(sepp_note)
                std_ded = STANDARD_DEDUCTION.get(p.filing_status, 29_200)
                sepp_lines = [
                    {"l": "Annual Distribution (IRS RMD method)", "v": f"${actual:,.0f}"},
                    {"l": "Calculation Method",                    "v": "Balance ÷ IRS life-expectancy factor", "note": f"Age {p.age + yr_num} → factor from IRS Uniform Table"},
                    {"l": "72(t) Penalty Exemption",              "v": "$0 penalty", "color": "green", "note": "IRC §72(t) explicitly exempts SEPP from 10% early withdrawal penalty"},
                    {"l": "US Income Tax",                         "v": "$0", "color": "green", "note": f"Distribution (${actual:,.0f}) < standard deduction (${std_ded:,.0f})"},
                    {"l": "India Tax (RNOR)",                      "v": "$0", "color": "green", "note": "Foreign-sourced income exempt during RNOR window"},
                    {"l": "Admin / Custodian Fee",                 "v": "≈$0–$50/yr", "note": "IRA custodian fee varies; not modelled"},
                    {"l": f"Cumulative SEPP Distributed",          "v": f"${sepp_cumulative:,.0f}"},
                    {"l": "Breakage Penalty (10% × cumulative)",   "v": f"${penalty_exposure:,.0f} if modified", "color": "orange" if yrs_left > 0 else "green",
                     "note": f"{yrs_left} yr{'s' if yrs_left!=1 else ''} remaining in required period" if yrs_left > 0 else "Safe-harbour complete"},
                    {"l": "Net to NRE Account",                    "v": f"${actual:,.0f}", "bold": True, "color": "green"},
                ]
                breakdown.append({"label": "📤 SEPP 72(t) Distribution", "type": "sepp", "lines": sepp_lines, "net_usd": round(actual, 0)})

        # ── ROR years ───────────────────────────────────────────────────────
        elif is_ror:
            status = "ROR (Global Income Taxable)"

            # SEPP continues; now taxable in India
            if sepp_dist > 0 and trad_bal > 0:
                actual    = min(sepp_dist, trad_bal)
                trad_bal -= actual
                sepp_cumulative += actual
                us_withdrawn += actual
                net_to_india += actual

                # India tax: SEPP converted to INR + India salary income
                sepp_inr       = actual * rate
                india_inc_inr  = p.india_annual_income_inr + sepp_inr
                india_total_tx = india_tax_new_regime(india_inc_inr)
                india_base_tx  = india_tax_new_regime(p.india_annual_income_inr)
                india_tax      = max(0, india_total_tx - india_base_tx)
                india_tax_rate = (india_tax / sepp_inr * 100) if sepp_inr > 0 else 0
                net_to_india  -= india_tax / rate   # deduct India tax in USD equiv
                actions.append(f"SEPP ${actual:,.0f} → ₹{sepp_inr/1e5:.1f}L India tax on SEPP ₹{india_tax/1e5:.1f}L")
                penalty_exposure = sepp_cumulative * EARLY_WITHDRAWAL_PENALTY
                yrs_left = max(0, sepp_safe_year - cal_year)
                sepp_note = (
                    f"⚠ Breakage risk: modifying SEPP now triggers ${penalty_exposure:,.0f} "
                    f"retroactive penalty ({yrs_left} yr{'s' if yrs_left != 1 else ''} left in required period)"
                    if yrs_left > 0 else
                    "✓ SEPP safe-harbour complete — stream can now be modified without penalty"
                )
                actions.append(sepp_note)
                ror_sepp_lines = [
                    {"l": "Annual Distribution (IRS RMD method)", "v": f"${actual:,.0f}"},
                    {"l": "72(t) Penalty Exemption",              "v": "$0 penalty", "color": "green"},
                    {"l": "US Income Tax",                         "v": "$0", "color": "green", "note": "Below US standard deduction"},
                    {"l": "Converted to INR",                      "v": f"₹{sepp_inr/1e5:.2f}L", "note": f"at ₹{rate:.0f}/$"},
                    {"l": "India Salary Income",                   "v": f"₹{p.india_annual_income_inr/1e5:.1f}L"},
                    {"l": "Total India Taxable Income",            "v": f"₹{india_inc_inr/1e5:.1f}L", "sep": True},
                    {"l": f"India Tax on SEPP ({india_tax_rate:.1f}% marginal)", "v": f"-₹{india_tax/1e5:.2f}L", "color": "red", "note": "Marginal slab rate — new regime"},
                    {"l": "Breakage Penalty (10% × cumulative)",   "v": f"${penalty_exposure:,.0f} if modified", "color": "orange" if yrs_left > 0 else "green"},
                    {"l": "Net to NRE Account",                    "v": f"${actual - india_tax/rate:,.0f}", "bold": True, "color": "green"},
                ]
                # Section 89A note: 401k growth (non-SEPP portion) is India-tax-free this year
                if not s89a_note_added and (trad_bal + growth_bal) > 0:
                    s89a_note_added = True
                    remaining_401k = trad_bal + growth_bal
                    annual_growth  = remaining_401k * (p.annual_return_pct / 100)
                    india_tax_saved = annual_growth * 0.30   # ~30% slab on dividends/interest
                    actions.append(
                        f"📋 Section 89A (Form 10EE) — 401k growth (${annual_growth:,.0f} ≈ ₹{annual_growth*rate/1e5:.1f}L) "
                        f"is India-tax-deferred this year (saved ≈₹{india_tax_saved*rate/1e5:.1f}L in India tax). "
                        "FILE FORM 10EE in your first ROR ITR."
                    )
                    ror_sepp_lines.append({
                        "l": "Section 89A benefit (Form 10EE)",
                        "v": f"₹{india_tax_saved*rate/1e5:.1f}L India tax saved",
                        "color": "green",
                        "note": "401k growth tax-deferred in India — only SEPP withdrawal taxable, not annual growth"
                    })

                breakdown.append({"label": "📤 SEPP 72(t) Distribution (ROR — India taxable)", "type": "sepp_ror", "lines": ror_sepp_lines, "net_usd": round(actual - india_tax / rate, 0)})

        # ── Retirement years ────────────────────────────────────────────────
        elif is_ret:
            status = "Retirement"

            # Roth withdrawal — US tax-free, BUT India taxes as ordinary income
            # (DTAA 1989 has no Roth exemption; India treats as "income from other sources")
            if roth_bal > 0:
                roth_before        = roth_bal
                roth_india_tax_inr = roth_bal * rate * 0.30   # ~30% India slab for ROR
                us_withdrawn  += roth_bal
                net_to_india  += roth_bal
                india_tax     += roth_india_tax_inr
                net_to_india  -= roth_india_tax_inr / rate    # deduct India tax
                actions.append(
                    f"Roth ${roth_bal:,.0f} — US tax-free; India taxes at 30% slab "
                    f"(₹{roth_india_tax_inr/1e5:.1f}L) — DTAA has no Roth exemption"
                )
                breakdown.append({"label": "💚 Roth IRA Withdrawal (Retirement)", "type": "roth_withdrawal", "lines": [
                    {"l": "Roth Balance",                  "v": f"${roth_before:,.0f}"},
                    {"l": "US Tax",                        "v": "$0", "color": "green", "note": "Qualified Roth withdrawal — US tax-free for account aged ≥5 yrs and age ≥59½"},
                    {"l": "Early Withdrawal Penalty",      "v": "$0", "color": "green", "note": "No penalty at retirement age"},
                    {"l": "Converted to INR",              "v": f"₹{roth_before * rate / 1e7:.2f} Cr", "note": f"at ₹{rate:.0f}/$"},
                    {"l": "India Tax (~30% slab, ROR)",    "v": f"-₹{roth_india_tax_inr/1e5:.1f}L", "color": "red", "note": "DTAA 1989 Article does not cover Roth IRAs — India taxes as 'income from other sources'"},
                    {"l": "Net to India",                  "v": f"${roth_before - roth_india_tax_inr/rate:,.0f}", "bold": True, "color": "green"},
                ], "net_usd": round(roth_before - roth_india_tax_inr / rate, 0)})
                roth_bal = 0

            # Residual Growth IRA at retirement (sepp_split — any unconverted portion)
            if growth_bal > 0 and yr_offset == ret_year - dep_year:
                # Grown with annual return; withdraw via treaty at 25%
                growth_tax   = growth_bal * 0.25
                growth_net   = growth_bal - growth_tax
                us_withdrawn += growth_bal
                us_tax       += growth_tax
                net_to_india += growth_net
                actions.append(f"Growth IRA ${growth_bal:,.0f} @ 25% treaty rate → net ${growth_net:,.0f}")
                breakdown.append({"label": "📈 Growth IRA Withdrawal (Retirement)", "type": "growth_ira_retirement", "lines": [
                    {"l": "Growth IRA Balance (at retirement)", "v": f"${growth_bal:,.0f}", "note": "Grew independently of SEPP — no breakage risk ever applied"},
                    {"l": "US Treaty Withholding (25%)",        "v": f"-${growth_tax:,.0f}", "color": "red"},
                    {"l": "India Tax",                          "v": "Nil (DTAA credit)", "color": "green"},
                    {"l": "Net to India",                       "v": f"${growth_net:,.0f}", "bold": True, "color": "green"},
                ], "net_usd": round(growth_net, 0)})
                growth_bal = 0

            # 401k/IRA remainder via US-India treaty
            if trad_bal > 0 and yr_offset == ret_year - dep_year:
                trad_before = trad_bal
                treaty_tax  = trad_bal * 0.25   # 25% US treaty withholding
                net_trad    = trad_bal - treaty_tax
                us_withdrawn += trad_bal
                us_tax       += treaty_tax
                net_to_india += net_trad
                trad_label = "SEPP IRA" if strategy == "sepp_split" else "401k / IRA"
                actions.append(f"{trad_label} ${trad_bal:,.0f} @ 25% treaty rate → net ${net_trad:,.0f}")
                breakdown.append({"label": "🏦 401k / IRA Treaty Withdrawal (Retirement)", "type": "treaty_401k", "lines": [
                    {"l": "Traditional 401k + IRA Balance", "v": f"${trad_before:,.0f}"},
                    {"l": "US Withholding Rate",             "v": "25%", "note": "DTAA Article 20 — reduced pension withholding rate (vs. 30% default for non-residents)"},
                    {"l": "US Treaty Tax",                   "v": f"-${treaty_tax:,.0f}", "color": "red"},
                    {"l": "India Tax",                       "v": "Nil (DTAA credit)", "color": "green", "note": "US tax paid credited against India slab — prevents double taxation"},
                    {"l": "Admin / Custodian Fee",           "v": "≈$0–$100", "note": "401k plan distribution fee; varies by provider"},
                    {"l": "Net to India",                    "v": f"${net_trad:,.0f}", "bold": True, "color": "green"},
                ], "net_usd": round(net_trad, 0)})
                trad_bal = 0

            if not actions:
                actions.append("Investment income only")

        # ── NRE interest (all non-departure years) ─────────────────────────
        nre_interest = 0.0
        if yr_offset > 0 and india_bal > 0:
            nre_gross    = india_bal_prev * nre_rate
            nre_interest = nre_gross
            if is_ror or is_ret:
                nre_tax_inr  = nre_gross * 0.30
                india_tax   += nre_tax_inr
                nre_interest = nre_gross - nre_tax_inr
                if is_ror:
                    actions.append(f"NRE interest ₹{nre_gross/1e5:.1f}L (net after 30% tax ₹{nre_interest/1e5:.1f}L)")
                breakdown.append({"label": "🏦 NRE / FD Interest (ROR — taxable)", "type": "nre_interest", "lines": [
                    {"l": "NRE Balance (start of year)", "v": f"₹{india_bal_prev/1e7:.2f} Cr"},
                    {"l": "Interest Rate",               "v": f"{nre_rate*100:.1f}% p.a.", "note": "Typical NRE FD rate; actual rate varies by bank"},
                    {"l": "Gross Interest",              "v": f"₹{nre_gross/1e5:.2f}L"},
                    {"l": "Admin / TDS",                 "v": "Nil on NRE", "note": "No TDS on NRE FD interest for NRI/RNOR; ROR FDs may attract TDS at source"},
                    {"l": "India Tax (ROR, ~30%)",       "v": f"-₹{nre_tax_inr/1e5:.2f}L", "color": "red", "note": "NRE interest fully taxable as ROR — DTAA provides no exemption"},
                    {"l": "Net Interest",                "v": f"₹{nre_interest/1e5:.2f}L", "bold": True, "color": "green"},
                ], "net_inr": round(nre_interest, 0)})
            else:
                actions.append(f"NRE/FD interest ₹{nre_interest/1e5:.1f}L — TAX-FREE")
                breakdown.append({"label": "🏦 NRE / FD Interest (RNOR — tax-free)", "type": "nre_interest", "lines": [
                    {"l": "NRE Balance (start of year)", "v": f"₹{india_bal_prev/1e7:.2f} Cr"},
                    {"l": "Interest Rate",               "v": f"{nre_rate*100:.1f}% p.a.", "note": "Typical NRE FD rate; actual rate varies by bank"},
                    {"l": "Gross Interest",              "v": f"₹{nre_interest/1e5:.2f}L"},
                    {"l": "India Tax (RNOR)",            "v": "₹0 — TAX-FREE", "color": "green", "note": "NRE interest exempt for NRI and RNOR under Section 10(4)(ii) of ITA"},
                    {"l": "Admin / TDS",                 "v": "Nil", "note": "No TDS on NRE FD for NRI/RNOR"},
                    {"l": "Net Interest",                "v": f"₹{nre_interest/1e5:.2f}L", "bold": True, "color": "green"},
                ], "net_inr": round(nre_interest, 0)})

        # ── Update cumulative India balance ─────────────────────────────────
        net_inr_this_year = round(net_to_india * rate + nre_interest, 0)
        india_bal        += net_inr_this_year

        timeline.append(CashflowYear(
            year=cal_year,
            fiscal_year=fy,
            status=status,
            actions=actions if actions else ["No major transactions"],
            us_withdrawals_usd=round(us_withdrawn, 0),
            us_tax_usd=round(us_tax, 0),
            india_tax_inr=round(india_tax, 0),
            net_to_india_inr=round(net_inr_this_year, 0),
            nre_interest_inr=round(nre_interest, 0),
            cumulative_india_inr=round(india_bal, 0),
            us_retirement_balance_usd=round(trad_bal + roth_bal, 0),
            breakdown=breakdown,
        ))

    return timeline


# ── Master orchestrator ───────────────────────────────────────────────────────

def run_full_analysis(p: TaxProfile) -> TaxAnalysisResult:
    dep_year   = int(p.departure_date[:4])
    rnor_years = compute_rnor_years(p.h1b_start_year, dep_year,
                                    getattr(p, "india_days_last_7_years", 60))

    total_usd = (p.k401_traditional + p.k401_roth + p.ira_traditional + p.roth_ira +
                 p.hsa + p.brokerage_value + p.us_home_fmv +
                 p.rsu_vested_value + p.espp_value + p.savings_checking +
                 getattr(p, "spouse_k401_traditional", 0) + getattr(p, "spouse_k401_roth", 0) +
                 getattr(p, "spouse_ira_traditional", 0) + getattr(p, "spouse_roth_ira", 0) +
                 getattr(p, "spouse_hsa", 0) + getattr(p, "spouse_brokerage_value", 0) +
                 getattr(p, "spouse_rsu_vested_value", 0))

    scenarios_map = {
        "roth_ladder":           lambda: scenario_roth_ladder(p, rnor_years),
        "sepp_72t":              lambda: scenario_sepp_72t(p, rnor_years),
        "early_withdrawal":      lambda: scenario_early_withdrawal(p),
        "leave_until_retirement":lambda: scenario_leave_until_retirement(p, rnor_years),
        "ltcg_harvest":          lambda: scenario_ltcg_harvest(p),
        "home_sale":             lambda: scenario_home_sale(p),
        "brokerage_transfer":    lambda: scenario_brokerage_transfer(p),
        "rsu_timing":            lambda: scenario_rsu_timing(p, rnor_years),
        "optimal_departure_date":lambda: scenario_optimal_departure_date(p),
        "nre_routing":           lambda: scenario_nre_routing(p, rnor_years),
    }

    run = p.run_scenarios or list(scenarios_map.keys())
    scenarios = [scenarios_map[s]() for s in run if s in scenarios_map]

    account_recs    = build_account_strategy(p, rnor_years)
    rnor_window     = build_rnor_window(p, rnor_years)
    compliance      = build_compliance_checklist(p, rnor_years)
    cashflow_timeline = build_cashflow_timeline(p, rnor_years)

    # Top 3 moves
    moves = []
    if rnor_years >= 2 and p.k401_traditional + p.ira_traditional > 50_000:
        moves.append(f"💡 Do Roth Conversion Ladder in your {rnor_years}-year RNOR window — save India tax on ${p.k401_traditional+p.ira_traditional:,.0f} of conversions.")
    if p.k401_roth + p.roth_ira > 0 and rnor_years > 0:
        india_saved = (p.k401_roth + p.roth_ira) * p.usd_inr_rate * 0.30 / 1e5
        moves.append(f"⚠ Withdraw Roth ${p.k401_roth+p.roth_ira:,.0f} DURING RNOR — India taxes Roth at 30% slab as ROR (saves ~₹{india_saved:.0f}L).")
    if p.hsa > 0 and rnor_years > 0:
        india_saved_hsa = p.hsa * p.usd_inr_rate * 0.30 / 1e5
        moves.append(f"🧾 Drain HSA ${p.hsa:,.0f} via past medical receipts (no time limit) before becoming ROR — India taxes HSA at 30% slab, saving ~₹{india_saved_hsa:.0f}L.")
    if p.brokerage_value > p.brokerage_cost_basis:
        moves.append(f"📈 Harvest LTCG at 0% federal rate in your low-income departure year — save ~${us_ltcg_tax((p.brokerage_value-p.brokerage_cost_basis)*p.brokerage_ltcg_pct, p.annual_us_income, p.filing_status):,.0f}.")
    if p.savings_checking > 0:
        moves.append(f"🏦 Open NRE account on Day 1 in India — earn ~7.5% tax-free interest on ${p.savings_checking:,.0f}.")
    if p.us_home_fmv > 0 and p.us_home_years_primary >= 2:
        moves.append(f"🏠 Sell home before departure — claim ${500_000 if p.filing_status=='mfj' else 250_000:,.0f} Section 121 exclusion.")
    if not moves:
        moves.append("File FBAR and Schedule FA every year — these are non-negotiable compliance items.")
        moves.append(f"Open NRE account immediately and route liquid funds there for tax-free interest.")
        moves.append(f"Leave 401k invested and start SEPP 72(t) if income is needed before 59½.")

    # Dual H1B: compute spouse RNOR independently, show the joint safe window
    spouse_h1b = getattr(p, "spouse_h1b_start_year", 0)
    spouse_rnor = compute_rnor_years(spouse_h1b, dep_year, getattr(p, "india_days_last_7_years", 60)) if spouse_h1b else 0
    joint_rnor  = min(rnor_years, spouse_rnor) if spouse_h1b else rnor_years  # conservative: use shorter window

    return TaxAnalysisResult(
        profile_summary={
            "name": f"Family of {2 + p.dependents} | Age {p.age}",
            "departure": p.departure_date,
            "h1b_years": dep_year - p.h1b_start_year,
            "spouse_h1b_years": dep_year - spouse_h1b if spouse_h1b else 0,
            "spouse_rnor_years": spouse_rnor,
            "joint_rnor_years":  joint_rnor,
            "is_dual_h1b": spouse_h1b > 0,
            "us_state": p.us_state,
            "filing_status": p.filing_status.upper(),
        },
        total_us_assets_usd=round(total_usd, 0),
        total_us_assets_inr=round(total_usd * p.usd_inr_rate, 0),
        rnor_eligible=rnor_years > 0,
        rnor_years=rnor_years,
        rnor_window=rnor_window,
        account_recommendations=account_recs,
        scenarios=scenarios,
        compliance_checklist=compliance,
        top_3_moves=moves[:3],
        cashflow_timeline=cashflow_timeline,
        assumptions={
            "usd_inr_rate": p.usd_inr_rate,
            "annual_return_pct": p.annual_return_pct,
            "retirement_age": p.retirement_age,
            "us_federal_brackets": "2024",
            "india_slabs": "FY 2024-25 New Regime",
            "disclaimer": "Estimates only. Consult a qualified CPA and CA before acting.",
        },
    )


# ── Helpers ───────────────────────────────────────────────────────────────────

def _empty(id: str, name: str, reason: str) -> ScenarioResult:
    return ScenarioResult(
        id=id, name=name, description=reason, actions=[], timeline="N/A",
        total_us_tax_usd=0, total_us_penalty_usd=0, total_india_tax_inr=0,
        net_inr_immediate=0, net_inr_at_retirement=0, annual_cashflow_inr=0,
        risk_level="N/A", complexity="N/A", best_for="N/A",
        key_assumptions=[], warnings=[reason],
    )

def STATE_TAX_RATE_FOR_CALC(state: str) -> float:
    from tax_engine.calculations import STATE_TAX_RATE
    return STATE_TAX_RATE.get(state.upper(), 0.05)
