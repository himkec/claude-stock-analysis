"""Data models for the US→India tax advisor."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class TaxProfile:
    # ── Personal ─────────────────────────────────────────────────────────────
    age: int
    filing_status: str          # "mfj" | "single"
    spouse_age: int
    dependents: int
    h1b_start_year: int
    departure_date: str         # YYYY-MM-DD
    us_state: str               # e.g. "CA"
    india_state: str            # e.g. "Karnataka"
    retirement_age: int = 60
    spouse_h1b_start_year: int = 0  # 0 = individual profile; > 0 = dual H1B family

    # ── Person 1 (Primary) accounts ───────────────────────────────────────────
    k401_traditional: float = 0.0
    k401_roth: float = 0.0
    ira_traditional: float = 0.0
    roth_ira: float = 0.0
    hsa: float = 0.0
    brokerage_value: float = 0.0
    brokerage_cost_basis: float = 0.0
    brokerage_ltcg_pct: float = 0.70
    savings_checking: float = 0.0

    # ── Person 2 (Spouse) accounts — dual H1B household ───────────────────────
    spouse_k401_traditional: float = 0.0
    spouse_k401_roth: float = 0.0
    spouse_ira_traditional: float = 0.0
    spouse_roth_ira: float = 0.0
    spouse_hsa: float = 0.0
    spouse_brokerage_value: float = 0.0
    spouse_brokerage_cost_basis: float = 0.0
    spouse_brokerage_ltcg_pct: float = 0.70
    spouse_annual_us_income: float = 0.0
    spouse_rsu_vested_value: float = 0.0
    spouse_espp_value: float = 0.0
    spouse_espp_cost_basis: float = 0.0

    # ── Real Estate ───────────────────────────────────────────────────────────
    us_home_fmv: float = 0.0
    us_home_cost_basis: float = 0.0
    us_home_years_primary: int = 0
    us_home_mortgage_balance: float = 0.0   # outstanding loan; paid off at closing

    # ── Equity Compensation ───────────────────────────────────────────────────
    rsu_vested_value: float = 0.0
    espp_value: float = 0.0
    espp_cost_basis: float = 0.0

    # ── Income ────────────────────────────────────────────────────────────────
    annual_us_income: float = 0.0      # W-2 in departure year
    india_annual_income_inr: float = 0.0  # expected India salary

    # ── Additional accounts ───────────────────────────────────────────────────
    plan_529: float = 0.0               # 529 college savings balance
    deferred_comp: float = 0.0          # unvested/deferred compensation
    stock_options_value: float = 0.0    # vested ISOs/NSOs at current spread
    nro_balance: float = 0.0            # existing India NRO account balance

    # ── Children & family ─────────────────────────────────────────────────────
    children_us_citizen: int = 0        # number of US-citizen children (born in US — jus soli)
    children_india_citizen: int = 0     # number of India-citizen-only children
    roth_contributions_basis: float = 0.0  # total Roth IRA *contributions* (not earnings) — always penalty-free to withdraw

    # ── 401k / IRA early-access strategy ─────────────────────────────────────
    # "sepp"        — single SEPP 72(t) from full traditional balance (current default)
    # "sepp_split"  — split into two IRAs: small SEPP IRA + larger Growth IRA (Roth-converted in RNOR)
    # "roth_only"   — skip SEPP entirely; rely on Roth conversions + wait until 59½ for traditional
    k401_strategy: str = "sepp"
    k401_sepp_split_pct: float = 0.30   # for sepp_split: fraction routed to the SEPP IRA (rest = Growth IRA)

    # ── RNOR calibration ──────────────────────────────────────────────────────
    india_days_last_7_years: int = 60   # total days visited India in last 7 yrs (for RNOR cond. 2)
    ss_quarters_earned: int = 0         # Social Security quarters earned (40 = eligible for benefits)

    # ── Assumptions ───────────────────────────────────────────────────────────
    usd_inr_rate: float = 84.0
    annual_return_pct: float = 7.0

    # ── Scenario selection ────────────────────────────────────────────────────
    run_scenarios: list = field(default_factory=lambda: [
        "roth_ladder", "sepp_72t", "early_withdrawal",
        "leave_until_retirement", "ltcg_harvest",
        "home_sale", "brokerage_transfer", "rsu_timing",
        "optimal_departure_date", "nre_routing"
    ])


@dataclass
class AccountRecommendation:
    account: str
    balance_usd: float
    strategy: str
    timing: str
    reason: str
    estimated_tax_usd: float
    estimated_penalty_usd: float
    net_inr: float


@dataclass
class ScenarioResult:
    id: str
    name: str
    description: str
    actions: list[str]
    timeline: str
    total_us_tax_usd: float
    total_us_penalty_usd: float
    total_india_tax_inr: float
    net_inr_immediate: float
    net_inr_at_retirement: float
    annual_cashflow_inr: float          # 0 if lump-sum
    risk_level: str                     # Low / Medium / High
    complexity: str                     # Low / Medium / High
    best_for: str
    key_assumptions: list[str]
    warnings: list[str]


@dataclass
class RNORYear:
    year: int
    fiscal_year: str          # e.g. "FY 2025-26"
    status: str               # "NRI" | "RNOR" | "ROR"
    india_foreign_income_taxable: bool
    recommended_actions: list[str]


@dataclass
class ComplianceItem:
    category: str             # "US Filing" | "India Filing" | "FEMA/RBI" | "Banking"
    action: str
    deadline: str
    penalty_for_missing: str
    priority: str             # "Critical" | "Important" | "Advisory"


@dataclass
class CashflowYear:
    year: int
    fiscal_year: str                   # e.g. "FY 2025-26"
    status: str                        # NRI / RNOR Y1 / ROR / Retirement
    actions: list[str]                 # what happens this year
    us_withdrawals_usd: float          # total drawn from US accounts
    us_tax_usd: float                  # US federal + state tax
    india_tax_inr: float               # India tax (0 during RNOR)
    net_to_india_inr: float            # new money landing in Indian account this year
    nre_interest_inr: float            # passive NRE/FD interest earned
    cumulative_india_inr: float        # running total in Indian accounts
    us_retirement_balance_usd: float   # remaining 401k/IRA/Roth balance in US
    # Structured per-action breakdown for the detail panel
    # Each entry: {label, lines: [{label, value, note?, highlight?}], net_usd?, net_inr?}
    breakdown: list[dict] = None

    def __post_init__(self):
        if self.breakdown is None:
            self.breakdown = []


@dataclass
class TaxAnalysisResult:
    profile_summary: dict
    total_us_assets_usd: float
    total_us_assets_inr: float
    rnor_eligible: bool
    rnor_years: int
    rnor_window: list[RNORYear]
    account_recommendations: list[AccountRecommendation]
    scenarios: list[ScenarioResult]
    compliance_checklist: list[ComplianceItem]
    top_3_moves: list[str]
    cashflow_timeline: list[CashflowYear]
    assumptions: dict
