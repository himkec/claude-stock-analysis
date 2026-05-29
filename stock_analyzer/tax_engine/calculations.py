"""US and India tax calculation primitives."""
from __future__ import annotations
import math
from datetime import date, datetime

# ── US Federal Tax 2024 ───────────────────────────────────────────────────────

_MFJ_BRACKETS = [
    (23_200,    0.10),
    (94_300,    0.12),
    (201_050,   0.22),
    (383_900,   0.24),
    (487_450,   0.32),
    (731_200,   0.35),
    (math.inf,  0.37),
]
_SINGLE_BRACKETS = [
    (11_600,    0.10),
    (47_150,    0.12),
    (100_525,   0.22),
    (191_950,   0.24),
    (243_725,   0.32),
    (365_600,   0.35),
    (math.inf,  0.37),
]
STANDARD_DEDUCTION = {"mfj": 29_200, "single": 14_600}
LTCG_0_THRESHOLD  = {"mfj": 94_050,  "single": 47_025}
LTCG_15_THRESHOLD = {"mfj": 583_750, "single": 518_900}

# ── US State tax (top marginal, simplified) ───────────────────────────────────
STATE_TAX_RATE: dict[str, float] = {
    "CA": 0.133, "NY": 0.109, "NJ": 0.1075, "OR": 0.099,
    "MN": 0.0985, "VT": 0.0875, "ME": 0.0715, "MA": 0.09,
    "IL": 0.0495, "DC": 0.1075, "VA": 0.0575, "GA": 0.0549,
    "NC": 0.0475, "CO": 0.044,  "PA": 0.0307, "AZ": 0.025,
    "SC": 0.065,  "WI": 0.0765, "CT": 0.0699, "MD": 0.0575,
    "OH": 0.0399, "MI": 0.0425, "IN": 0.031,  "KY": 0.045,
    "TX": 0.0,    "FL": 0.0,    "WA": 0.0,    "NV": 0.0,
    "SD": 0.0,    "WY": 0.0,    "AK": 0.0,    "TN": 0.0,
    "NH": 0.0,
}

# ── India Tax New Regime FY 2024-25 ──────────────────────────────────────────
_INDIA_SLABS_INR = [
    (300_000,       0.00),
    (700_000,       0.05),
    (1_000_000,     0.10),
    (1_200_000,     0.15),
    (1_500_000,     0.20),
    (math.inf,      0.30),
]
INDIA_REBATE_87A_INCOME_LIMIT = 700_000   # rebate up to ₹25k if income ≤ 7L
INDIA_REBATE_87A_MAX          = 25_000
INDIA_SURCHARGE_THRESHOLDS = [
    (5_000_000,  0.10),
    (10_000_000, 0.15),
    (20_000_000, 0.25),
    (50_000_000, 0.37),
]
INDIA_CESS_RATE = 0.04   # health & education cess

# ── IRS life expectancy table (uniform, simplified) ───────────────────────────
_SEPP_LIFE_EXPECTANCY = {
    30: 55.3, 32: 53.3, 34: 51.4, 35: 50.4, 36: 49.4, 38: 47.5,
    40: 45.5, 42: 43.6, 44: 41.7, 45: 40.7, 46: 39.8, 48: 37.9,
    50: 36.0, 52: 34.2, 54: 32.3, 55: 31.4, 56: 30.5, 58: 28.7,
    60: 27.0,
}


# ── US federal income tax ─────────────────────────────────────────────────────

def us_federal_tax(taxable_income: float, filing_status: str = "mfj") -> float:
    """Compute US federal income tax (ordinary income) after standard deduction."""
    brackets = _MFJ_BRACKETS if filing_status == "mfj" else _SINGLE_BRACKETS
    std_ded   = STANDARD_DEDUCTION.get(filing_status, 29_200)
    income    = max(0.0, taxable_income - std_ded)

    tax = 0.0
    prev = 0.0
    for threshold, rate in brackets:
        if income <= prev:
            break
        band = min(income, threshold) - prev
        tax += band * rate
        prev = threshold

    return round(tax, 2)


def us_marginal_rate(taxable_income: float, filing_status: str = "mfj") -> float:
    """Return marginal federal rate at given taxable income (before std deduction)."""
    brackets  = _MFJ_BRACKETS if filing_status == "mfj" else _SINGLE_BRACKETS
    std_ded   = STANDARD_DEDUCTION.get(filing_status, 29_200)
    income    = max(0.0, taxable_income - std_ded)
    prev = 0.0
    rate = 0.10
    for threshold, r in brackets:
        if income <= threshold:
            rate = r
            break
        prev = threshold
    return rate


def us_ltcg_tax(ltcg_amount: float, ordinary_income: float, filing_status: str = "mfj") -> float:
    """Compute federal LTCG tax on capital gain given ordinary income level."""
    t0  = LTCG_0_THRESHOLD.get(filing_status, 94_050)
    t15 = LTCG_15_THRESHOLD.get(filing_status, 583_750)
    std = STANDARD_DEDUCTION.get(filing_status, 29_200)
    agi = max(0.0, ordinary_income - std)   # approximate AGI

    tax = 0.0
    # portion in 0% band
    room_0  = max(0.0, t0 - agi)
    in_0    = min(ltcg_amount, room_0)
    # portion in 15% band
    room_15 = max(0.0, t15 - max(agi, t0))
    in_15   = min(ltcg_amount - in_0, room_15)
    # remainder at 20%
    in_20   = max(0.0, ltcg_amount - in_0 - in_15)

    tax = in_15 * 0.15 + in_20 * 0.20
    return round(tax, 2)


def state_tax(income: float, state: str) -> float:
    rate = STATE_TAX_RATE.get(state.upper(), 0.05)
    return round(income * rate, 2)


# ── SEPP 72(t) ────────────────────────────────────────────────────────────────

def sepp_annual_distribution(balance: float, age: int) -> float:
    """RMD method: balance / IRS uniform life expectancy factor."""
    # round age to nearest known key
    ages = sorted(_SEPP_LIFE_EXPECTANCY.keys())
    nearest = min(ages, key=lambda a: abs(a - age))
    factor  = _SEPP_LIFE_EXPECTANCY[nearest]
    return round(balance / factor, 2)


# ── India tax ─────────────────────────────────────────────────────────────────

def india_tax_new_regime(annual_income_inr: float) -> float:
    """Compute India income tax under new regime including cess."""
    if annual_income_inr <= 0:
        return 0.0

    # Basic tax
    tax = 0.0
    prev = 0.0
    for threshold, rate in _INDIA_SLABS_INR:
        if annual_income_inr <= prev:
            break
        band = min(annual_income_inr, threshold) - prev
        tax += band * rate
        prev = threshold

    # 87A rebate
    if annual_income_inr <= INDIA_REBATE_87A_INCOME_LIMIT:
        tax = max(0.0, tax - INDIA_REBATE_87A_MAX)

    # Surcharge
    surcharge_rate = 0.0
    for threshold, rate in INDIA_SURCHARGE_THRESHOLDS:
        if annual_income_inr > threshold:
            surcharge_rate = rate
    tax *= (1 + surcharge_rate)

    # 4% cess
    tax *= (1 + INDIA_CESS_RATE)

    return round(tax, 2)


# ── RNOR eligibility ──────────────────────────────────────────────────────────

def compute_rnor_years(h1b_start_year: int, departure_year: int,
                       india_days_last_7_years: int = 60) -> int:
    """
    Estimate RNOR duration for a returning H1B holder.

    India Income Tax Act s.6 — RNOR if EITHER condition met:
      Condition 1: NRI for ≥ 9 of 10 preceding years (most H1B holders satisfy this)
      Condition 2: Stayed in India ≤ 729 days in preceding 7 years

    india_days_last_7_years: total days visited India in last 7 years (default 60 = ~2 visits/yr).

    RNOR duration (once qualified):
      9+ years abroad → 3 RNOR years (satisfies both conditions easily)
      6–8 years       → 2 RNOR years
      3–5 years       → 1 RNOR year
      <3 years        → 0 (likely ROR immediately unless condition 2 applies)
    """
    years_abroad = departure_year - h1b_start_year

    # Condition 2 override: if India visits ≤ 729 days in last 7 years, qualifies for RNOR
    # regardless of years abroad (useful for short-tenure H1B holders)
    cond2_qualifies = india_days_last_7_years <= 729

    if years_abroad >= 9:
        return 3
    elif years_abroad >= 6:
        return 2
    elif years_abroad >= 3:
        return 1 if not cond2_qualifies else 2   # condition 2 may extend RNOR
    elif cond2_qualifies:
        return 1   # short tenure but low India visits → still 1 year RNOR
    return 0


# ── Future value ─────────────────────────────────────────────────────────────

def future_value(present: float, rate_pct: float, years: int) -> float:
    return round(present * ((1 + rate_pct / 100) ** years), 2)
