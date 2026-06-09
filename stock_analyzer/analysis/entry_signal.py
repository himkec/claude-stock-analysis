# =============================================================================
# analysis/entry_signal.py — Blended fair value + entry price signal
# =============================================================================
# Framework: multi-method blended fair value with 20% margin of safety
#
# Methods & weights:
#   DCF value                      40%  (already computed by FundamentalAnalyzer)
#   Earnings-based (Lynch PEG=1)   30%  forward_eps × clamp(eps_growth%, 10, 30)
#   Graham Number                  20%  sqrt(22.5 × EPS × BVPS)
#   PEG fair value                 10%  eps × min(eps_growth%, 25)
#
# Buy target  = blended_fair_value × 0.80  (20% margin of safety)
# Floor check = max(buy_target, SMA200) only when price > SMA200  (realistic pullback target)
#
# Entry signals (relative to blended fair value):
#   STRONG BUY  — price ≤ fair_value × 0.85   (≥15% margin of safety)
#   BUY         — price ≤ fair_value × 0.95
#   ACCUMULATE  — price ≤ fair_value × 1.05
#   HOLD        — price ≤ fair_value × 1.20
#   WAIT        — price >  fair_value × 1.20   (overvalued; show buy target)
# =============================================================================

from __future__ import annotations
import math


def compute_entry_signal(fundamental: dict, technical: dict) -> dict | None:
    """
    Compute blended fair value and entry signal.

    Returns a dict, or None if there is insufficient data to compute
    (e.g. negative EPS, missing DCF).

    Result keys:
      fair_value        float   — blended intrinsic value
      buy_target        float   — fair_value × 0.80 (20% MoS), floored at SMA200
      current_price     float
      premium_pct       float   — how far price is above/below fair_value (%)
      signal            str     — STRONG BUY / BUY / ACCUMULATE / HOLD / WAIT
      signal_cls        str     — CSS class: sig-strong-buy / sig-buy / sig-acc / sig-hold / sig-wait
      methods           dict    — per-method fair values that contributed
      method_weights    dict    — actual normalised weights used
      sma200            float | None
      sma200_used       bool    — True if SMA200 raised the buy_target floor
    """
    price = fundamental.get("current_price")
    if not price or price <= 0:
        return None

    # ── Gather inputs ─────────────────────────────────────────────────────────
    dcf_value      = fundamental.get("dcf_value")
    graham_number  = fundamental.get("graham_number")
    eps            = fundamental.get("eps")                  # TTM EPS
    forward_eps    = _forward_eps(fundamental)
    eps_growth_pct = fundamental.get("eps_growth_pct")       # YoY %

    sma200 = technical.get("sma200") if technical else None

    # ── Method 1 — DCF (40%) ──────────────────────────────────────────────────
    dcf_contrib   = None
    if dcf_value and dcf_value > 0:
        dcf_contrib = dcf_value

    # ── Method 2 — Lynch earnings-based (30%) ────────────────────────────────
    # Fair P/E = earnings growth rate (PEG = 1), clamped to [10, 30]
    lynch_contrib = None
    if forward_eps and forward_eps > 0 and eps_growth_pct:
        fair_pe = max(10.0, min(float(eps_growth_pct), 30.0))
        lynch_contrib = forward_eps * fair_pe

    # ── Method 3 — Graham Number (20%) ────────────────────────────────────────
    graham_contrib = None
    if graham_number and graham_number > 0:
        graham_contrib = graham_number

    # ── Method 4 — PEG fair value (10%) ───────────────────────────────────────
    peg_contrib = None
    if eps and eps > 0 and eps_growth_pct and eps_growth_pct > 0:
        fair_pe_peg = min(float(eps_growth_pct), 25.0)
        peg_contrib = eps * fair_pe_peg

    # ── Blend ─────────────────────────────────────────────────────────────────
    raw_weights = {
        "DCF":     (dcf_contrib,    0.40),
        "Earnings":(lynch_contrib,  0.30),
        "Graham":  (graham_contrib, 0.20),
        "PEG":     (peg_contrib,    0.10),
    }

    # Only include methods that produced a value
    available = {k: (v, w) for k, (v, w) in raw_weights.items() if v is not None and v > 0}
    if not available:
        return None

    total_weight = sum(w for _, w in available.values())
    blended = sum(v * w for v, w in available.values()) / total_weight

    if blended <= 0:
        return None

    # Normalised weights actually used
    method_weights = {k: round(w / total_weight, 3) for k, (_, w) in available.items()}
    methods        = {k: round(v, 2) for k, (v, _) in available.items()}

    # ── Buy target with MoS and SMA200 floor ─────────────────────────────────
    # Only floor at SMA200 when price > SMA200 (stock above moving average).
    # If price < SMA200, the stock is already below its MA; using SMA200 as the
    # floor would produce a buy target above the current price, which is nonsense.
    buy_target_raw = blended * 0.80
    sma200_used    = False
    if sma200 and sma200 > 0 and buy_target_raw < sma200 and price > sma200:
        buy_target  = sma200
        sma200_used = True
    else:
        buy_target  = buy_target_raw

    # ── Signal ────────────────────────────────────────────────────────────────
    ratio = price / blended
    if   ratio <= 0.85: signal, cls = "STRONG BUY",  "sig-strong-buy"
    elif ratio <= 0.95: signal, cls = "BUY",          "sig-buy"
    elif ratio <= 1.05: signal, cls = "ACCUMULATE",   "sig-acc"
    elif ratio <= 1.20: signal, cls = "HOLD",          "sig-hold"
    else:               signal, cls = "WAIT",          "sig-wait"

    premium_pct = (price / blended - 1) * 100

    return {
        "fair_value":     round(blended, 2),
        "buy_target":     round(buy_target, 2),
        "current_price":  round(price, 2),
        "premium_pct":    round(premium_pct, 1),
        "signal":         signal,
        "signal_cls":     cls,
        "methods":        methods,
        "method_weights": method_weights,
        "sma200":         round(sma200, 2) if sma200 else None,
        "sma200_used":    sma200_used,
    }


# ── Helpers ───────────────────────────────────────────────────────────────────

def _forward_eps(f: dict) -> float | None:
    """Derive forward EPS from most-recent-quarter annualised, or fall back to TTM EPS."""
    fwd_pe = f.get("forward_pe")
    price  = f.get("current_price")
    if fwd_pe and fwd_pe > 0 and price and price > 0:
        return price / fwd_pe
    return f.get("eps")
