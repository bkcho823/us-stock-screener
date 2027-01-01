"""
Composite Market Regime & Progressive Exposure Evaluator.
Combines:
  1. Multi-Index Breadth: SPY (S&P 500), QQQ (Nasdaq 100), IWM (Russell 2000) vs. 21EMA
  2. Leading Industry Breadth: Count of distinct strong industries (L2 qualified & Group RS >= 75,
     plus L3 VCP-ready industries)
Outputs a Progressive Exposure Multiplier (1.0 / 0.5 / 0.0) and clear UI/backtest badges.
"""

from __future__ import annotations

from typing import Any, Dict, Optional
import pandas as pd


def count_leading_industries(
    df_l2: Optional[pd.DataFrame] = None,
    df_l3: Optional[pd.DataFrame] = None,
    min_group_rs: float = 75.0,
) -> Dict[str, int]:
    """Counts distinct leading industries from Layer 2 / Layer 3 DataFrames."""
    leading_industries = 0
    l3_industries = 0

    src_df = df_l3 if (df_l3 is not None and not df_l3.empty) else df_l2
    if src_df is None or src_df.empty or "industry" not in src_df.columns:
        return {"leading_industries_count": 0, "l3_setup_industries_count": 0}

    l2_mask = src_df.get("l2_qualified", pd.Series(False, index=src_df.index)).fillna(False).astype(bool)
    grp_rs = pd.to_numeric(src_df.get("group_rs_percentile", 0.0), errors="coerce").fillna(0.0)
    l3_mask = src_df.get("l3_qualified", pd.Series(False, index=src_df.index)).fillna(False).astype(bool)

    lead_df = src_df[l2_mask & ((grp_rs >= min_group_rs) | l3_mask)]
    if not lead_df.empty:
        leading_industries = int(lead_df["industry"].dropna().astype(str).nunique())

    l3_df = src_df[l3_mask]
    if not l3_df.empty:
        l3_industries = int(l3_df["industry"].dropna().astype(str).nunique())

    return {
        "leading_industries_count": leading_industries,
        "l3_setup_industries_count": l3_industries,
    }


def evaluate_composite_market_regime(
    sp500_bm: Optional[Dict[str, Any]],
    df_l2: Optional[pd.DataFrame] = None,
    df_l3: Optional[pd.DataFrame] = None,
) -> Dict[str, Any]:
    """
    Evaluates Market Regime using:
      - Multi-Index Breadth (SPY, QQQ, IWM above 21EMA)
      - Leading Industry Count (active sector rotation breadth)
    """
    bm = sp500_bm or {}
    sym = str(bm.get("symbol", "^GSPC"))
    c_val = float(bm.get("last_close", 0.0))
    e21_val = float(bm.get("ema_21", 0.0))
    s50_val = float(bm.get("sma_50", 0.0))
    dist21 = float(bm.get("dist_to_ema21_pct", 0.0))
    spy_above_21 = bool(c_val >= e21_val) if (c_val > 0 and e21_val > 0) else bool(bm.get("above_ema21", True))
    spy_above_50 = bool(c_val >= s50_val) if (c_val > 0 and s50_val > 0) else True

    benchmarks_map = bm.get("benchmarks", {}) if isinstance(bm.get("benchmarks"), dict) else {}
    index_flags: Dict[str, bool] = {}
    for k in ["SPY", "QQQ", "IWM"]:
        if k in benchmarks_map and isinstance(benchmarks_map[k], dict):
            index_flags[k] = bool(benchmarks_map[k].get("above_ema21", True))

    if not index_flags:
        index_flags = {"SPY": spy_above_21}

    breadth_total = len(index_flags)
    breadth_count = sum(1 for v in index_flags.values() if v)

    ind_stats = count_leading_industries(df_l2=df_l2, df_l3=df_l3)
    leading_ind = ind_stats["leading_industries_count"]
    l3_ind = ind_stats["l3_setup_industries_count"]
    has_sector_data = (df_l2 is not None and not df_l2.empty) or (df_l3 is not None and not df_l3.empty)

    flags_str = " · ".join(f"{k} {'✓' if v else '✗'}" for k, v in index_flags.items())

    # Classification logic: Multi-Index Breadth + Leading Industry Rotation
    if breadth_count >= 2 or (breadth_count >= 1 and leading_ind >= 10):
        regime_code = "GREEN_POWER_TREND"
        exposure_mult = 1.0
        ind_part = f" · {leading_ind} 領漲產業" if has_sector_data else ""
        regime_badge = f"🟢 POWER TREND ({breadth_count}/{breadth_total} >21EMA: {flags_str}{ind_part})"
        rec_exposure = "100% 滿倉進攻 (1.0%–2.0% Risk · 75%–100%+ Invested)"
    elif breadth_count >= 1 or leading_ind >= 4 or spy_above_50 or (e21_val > 0 and c_val >= e21_val * 0.99):
        regime_code = "YELLOW_PULLBACK"
        exposure_mult = 0.5
        ind_part = f" · {leading_ind} 領漲產業輪動" if has_sector_data else ""
        regime_badge = f"🟡 ROTATION / PULLBACK ({breadth_count}/{breadth_total} >21EMA: {flags_str}{ind_part})"
        rec_exposure = "50% 半倉輪動 (0.5%–0.75% Risk · 專注最強領漲產業)"
    else:
        regime_code = "RED_DEFENSIVE"
        exposure_mult = 0.0
        ind_part = f" · 僅 {leading_ind} 領漲產業" if has_sector_data else ""
        regime_badge = f"🔴 DEFENSIVE / CHOP ({breadth_count}/{breadth_total} >21EMA: {flags_str}{ind_part})"
        rec_exposure = "0%–25% 防守觀望 (0.25% Pilot or Cash)"

    return {
        "symbol": sym,
        "dist_to_ema21_pct": dist21,
        "index_breadth_count": breadth_count,
        "index_breadth_total": breadth_total,
        "index_flags": index_flags,
        "index_breadth_str": f"{breadth_count}/{breadth_total} >21EMA ({flags_str})",
        "leading_industries_count": leading_ind,
        "l3_setup_industries_count": l3_ind,
        "has_sector_data": has_sector_data,
        "exposure_multiplier": exposure_mult,
        "market_regime": regime_code,
        "regime_badge": regime_badge,
        "recommended_exposure_str": rec_exposure,
    }
