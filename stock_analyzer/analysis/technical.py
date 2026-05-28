# =============================================================================
# analysis/technical.py — Technical analysis using pandas-ta
# =============================================================================

import os
import sys

import pandas as pd
import pandas_ta as ta

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config


def _safe(val, default=None):
    try:
        f = float(val)
        return None if f != f else round(f, 4)
    except (TypeError, ValueError):
        return default


class TechnicalAnalyzer:

    def analyze(self, price_data: list[dict]) -> dict:
        """
        Takes FMP historical price data (list of dicts, newest first).
        Returns a structured technical analysis dict.
        """
        if not price_data or len(price_data) < 50:
            return {"error": "Insufficient price data for technical analysis."}

        # FMP returns newest-first — reverse for pandas-ta
        df = pd.DataFrame(price_data[::-1])
        df["date"]   = pd.to_datetime(df["date"])
        df           = df.set_index("date")
        df["close"]  = pd.to_numeric(df["close"],  errors="coerce")
        df["open"]   = pd.to_numeric(df["open"],   errors="coerce")
        df["high"]   = pd.to_numeric(df["high"],   errors="coerce")
        df["low"]    = pd.to_numeric(df["low"],    errors="coerce")
        df["volume"] = pd.to_numeric(df["volume"], errors="coerce")
        df.dropna(subset=["close"], inplace=True)

        current_price = df["close"].iloc[-1]

        # ── Moving Averages ───────────────────────────────────────────────────
        df[f"sma{config.SMA_SHORT}"]  = ta.sma(df["close"], length=config.SMA_SHORT)
        df[f"sma{config.SMA_LONG}"]   = ta.sma(df["close"], length=config.SMA_LONG)
        df["ema20"]                   = ta.ema(df["close"], length=20)

        sma50  = _safe(df[f"sma{config.SMA_SHORT}"].iloc[-1])
        sma200 = _safe(df[f"sma{config.SMA_LONG}"].iloc[-1])
        ema20  = _safe(df["ema20"].iloc[-1])

        golden_cross = (sma50 and sma200 and sma50 > sma200)
        death_cross  = (sma50 and sma200 and sma50 < sma200)

        price_vs_sma50  = ((current_price - sma50)  / sma50  * 100 if sma50  else None)
        price_vs_sma200 = ((current_price - sma200) / sma200 * 100 if sma200 else None)

        # ── RSI ───────────────────────────────────────────────────────────────
        df["rsi"] = ta.rsi(df["close"], length=config.RSI_PERIOD)
        rsi = _safe(df["rsi"].iloc[-1])
        rsi_signal = (
            "overbought" if rsi and rsi > config.RSI_OB else
            "oversold"   if rsi and rsi < config.RSI_OS else
            "neutral"
        )

        # ── MACD ──────────────────────────────────────────────────────────────
        macd_df = ta.macd(
            df["close"],
            fast=config.MACD_FAST,
            slow=config.MACD_SLOW,
            signal=config.MACD_SIGNAL,
        )
        if macd_df is not None and not macd_df.empty:
            macd_line   = _safe(macd_df.iloc[:, 0].iloc[-1])
            macd_signal = _safe(macd_df.iloc[:, 2].iloc[-1])
            macd_hist   = _safe(macd_df.iloc[:, 1].iloc[-1])
        else:
            macd_line = macd_signal = macd_hist = None

        macd_bullish = (macd_line and macd_signal and macd_line > macd_signal)

        # ── Bollinger Bands ───────────────────────────────────────────────────
        bb = ta.bbands(df["close"], length=config.BB_PERIOD, std=config.BB_STD)
        if bb is not None and not bb.empty:
            bb_upper = _safe(bb.iloc[:, 2].iloc[-1])
            bb_mid   = _safe(bb.iloc[:, 1].iloc[-1])
            bb_lower = _safe(bb.iloc[:, 0].iloc[-1])
            bb_width = ((bb_upper - bb_lower) / bb_mid * 100
                        if bb_upper and bb_lower and bb_mid else None)
            bb_position = (
                "above_upper" if bb_upper and current_price > bb_upper else
                "below_lower" if bb_lower and current_price < bb_lower else
                "within_bands"
            )
        else:
            bb_upper = bb_mid = bb_lower = bb_width = None
            bb_position = "unknown"

        # ── ATR (Volatility) ──────────────────────────────────────────────────
        df["atr"] = ta.atr(df["high"], df["low"], df["close"], length=14)
        atr = _safe(df["atr"].iloc[-1])
        atr_pct = (atr / current_price * 100) if atr and current_price else None

        # ── Volume Analysis ───────────────────────────────────────────────────
        avg_volume_20  = df["volume"].tail(20).mean()
        today_volume   = df["volume"].iloc[-1]
        volume_ratio   = (today_volume / avg_volume_20) if avg_volume_20 else None
        volume_signal  = (
            "high_volume"  if volume_ratio and volume_ratio > 1.5 else
            "low_volume"   if volume_ratio and volume_ratio < 0.5 else
            "normal_volume"
        )

        # ── 52-week Hi/Lo ─────────────────────────────────────────────────────
        year_data    = df.tail(252)
        week52_high  = _safe(year_data["high"].max())
        week52_low   = _safe(year_data["low"].min())
        pct_from_high = ((current_price - week52_high) / week52_high * 100
                         if week52_high else None)
        pct_from_low  = ((current_price - week52_low)  / week52_low  * 100
                         if week52_low else None)

        # ── Trend Determination ───────────────────────────────────────────────
        trend = self._determine_trend(
            golden_cross, death_cross, rsi, macd_bullish, price_vs_sma50
        )

        return {
            "current_price":       round(current_price, 2),
            "sma50":               sma50,
            "sma200":              sma200,
            "ema20":               ema20,
            "golden_cross":        golden_cross,
            "death_cross":         death_cross,
            "price_vs_sma50_pct":  round(price_vs_sma50,  2) if price_vs_sma50  else None,
            "price_vs_sma200_pct": round(price_vs_sma200, 2) if price_vs_sma200 else None,
            "rsi":                 rsi,
            "rsi_signal":          rsi_signal,
            "macd_line":           macd_line,
            "macd_signal_line":    macd_signal,
            "macd_histogram":      macd_hist,
            "macd_bullish":        macd_bullish,
            "bb_upper":            bb_upper,
            "bb_lower":            bb_lower,
            "bb_width_pct":        round(bb_width, 2) if bb_width else None,
            "bb_position":         bb_position,
            "atr":                 atr,
            "atr_pct":             round(atr_pct, 2) if atr_pct else None,
            "volume_ratio":        round(volume_ratio, 2) if volume_ratio else None,
            "volume_signal":       volume_signal,
            "week52_high":         week52_high,
            "week52_low":          week52_low,
            "pct_from_52w_high":   round(pct_from_high, 2) if pct_from_high else None,
            "pct_from_52w_low":    round(pct_from_low,  2) if pct_from_low  else None,
            "trend":               trend,
        }

    def _determine_trend(self, golden_cross, death_cross, rsi, macd_bullish, price_vs_sma50) -> str:
        bullish_signals = sum([
            bool(golden_cross),
            bool(macd_bullish),
            bool(rsi and 40 < rsi < 70),
            bool(price_vs_sma50 and price_vs_sma50 > 0),
        ])
        bearish_signals = sum([
            bool(death_cross),
            bool(not macd_bullish),
            bool(rsi and (rsi > 70 or rsi < 30)),
            bool(price_vs_sma50 and price_vs_sma50 < 0),
        ])
        if bullish_signals >= 3:
            return "strong_uptrend"
        elif bullish_signals == 2:
            return "uptrend"
        elif bearish_signals >= 3:
            return "strong_downtrend"
        elif bearish_signals == 2:
            return "downtrend"
        return "sideways"
