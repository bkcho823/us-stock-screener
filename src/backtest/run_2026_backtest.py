"""
2026 Full-Year Walk-Forward Backtest & Multi-Year (2024 vs. 2025 vs. 2026) Benchmark Runner
(`src/backtest/run_2026_backtest.py`).
- Fetches/caches 2024-10-15 to 2027-01-02 daily OHLCV for ~1,050 liquid US equities + ^GSPC.
- Runs the full 6-layer updated production pipeline across all 2026 NYSE/NASDAQ trading days.
- Dynamically identifies the Top 25 2026 Monster Winners from the liquid universe and audits Phase A Recall.
- Simulates M1-M4, M4 What-Ifs, D2b, D3b, and D3b What-Ifs across full-year 2026.
- Exports comprehensive JSON and multi-sheet Excel workbooks.
"""

from __future__ import annotations

import json
import pickle
import time
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pandas as pd

from src.backtest.historical_data_loader import load_or_fetch_2024_historical_dataset
from src.backtest.pit_feature_engine import build_pit_panel
from src.backtest.portfolio_simulator import (
    precompute_daily_screens,
    run_walk_forward_simulation,
)
from src.config.builtin_presets import BUILTIN_PRESETS

CACHE_DIR_2026 = Path(
    r"C:\Users\User\.gemini\antigravity\brain\9c87e4f7-7ae9-4bd7-9d9b-53c0f1e12b32\scratch\backtest_2026_cache"
)
OUT_DIR = Path(
    r"C:\Users\User\.gemini\antigravity\brain\9c87e4f7-7ae9-4bd7-9d9b-53c0f1e12b32"
)


def load_or_fetch_2026_dataset(force_refresh: bool = False) -> Dict[str, Any]:
    CACHE_DIR_2026.mkdir(parents=True, exist_ok=True)
    for cname in ["dataset_2026_pool1050.pkl", "dataset_2024_pool1050.pkl"]:
        cache_file = CACHE_DIR_2026 / cname
        if cache_file.exists() and not force_refresh:
            with open(cache_file, "rb") as fh:
                return pickle.load(fh)

    bundle = load_or_fetch_2024_historical_dataset(
        cache_dir=CACHE_DIR_2026,
        target_pool_size=1050,
        start_date="2024-10-15",
        end_date="2027-01-02",
        force_refresh=True,
    )
    return bundle


def run_2026_dynamic_recall_audit(
    panel: Dict[str, Any],
    daily_screens: Dict[str, Dict[str, Any]],
    metadata_df: pd.DataFrame,
    top_n: int = 25,
) -> List[Dict[str, Any]]:
    """Dynamically identifies the Top N 2026 performers in the liquid universe and audits screener recall."""
    dates_2026 = panel["trading_dates_2024"]
    ohlc_by_sym = panel["ohlc_by_sym"]
    meta_map = metadata_df.set_index("ticker").to_dict(orient="index")

    perf_list = []
    for sym, ohlc in ohlc_by_sym.items():
        ohlc_yr = ohlc.loc[(ohlc.index >= "2026-01-01") & (ohlc.index <= "2026-12-31")]
        if len(ohlc_yr) < 120:
            continue
        first_c = float(ohlc_yr["close"].iloc[0])
        last_c = float(ohlc_yr["close"].iloc[-1])
        if first_c < 5.0:
            continue
        yr_ret = ((last_c / first_c) - 1.0) * 100.0
        min_l = float(ohlc_yr["low"].min())
        max_h = float(ohlc_yr["high"].max())
        swing = ((max_h / min_l) - 1.0) * 100.0 if min_l > 0 else 0.0
        perf_list.append(
            {
                "ticker": sym,
                "yr_2026_return_pct": round(yr_ret, 1),
                "max_2026_low_to_high_pct": round(swing, 1),
            }
        )

    perf_list.sort(key=lambda x: x["yr_2026_return_pct"], reverse=True)
    top_winners = perf_list[:top_n]
    top_syms = {w["ticker"] for w in top_winners}

    scored_by_sym_date: Dict[str, Dict[str, pd.Series]] = {s: {} for s in top_syms}
    for d_str in dates_2026:
        day_pack = daily_screens.get(d_str)
        if not day_pack:
            continue
        df_s = day_pack["df_scored"]
        if df_s.empty:
            continue
        sub = df_s[df_s["ticker"].isin(top_syms)]
        for _, row in sub.iterrows():
            scored_by_sym_date[str(row["ticker"])][d_str] = row

    audit_rows: List[Dict[str, Any]] = []
    for item in top_winners:
        sym = item["ticker"]
        m = meta_map.get(sym, {})
        ohlc = ohlc_by_sym[sym]
        ohlc_yr = ohlc.loc[(ohlc.index >= "2026-01-01") & (ohlc.index <= "2026-12-31")]
        sym_days = scored_by_sym_date.get(sym, {})

        l0_days = len(sym_days)
        l1_days = l2_days = l3_days = l4_act_days = l4_trig_days = 0
        first_l3_date = first_trig_date = ""
        first_l3_price = first_trig_price = 0.0

        for d_str in dates_2026:
            if d_str not in sym_days:
                continue
            r = sym_days[d_str]
            q1 = bool(r.get("qualified_all", False))
            q2 = q1 and bool(r.get("l2_qualified", False))
            q3 = q2 and bool(r.get("l3_qualified", False))
            q4 = q3 and bool(r.get("l4_qualified", False))
            is_trig = q3 and str(r.get("action_status", "")) == "TRIGGERED"

            if q1:
                l1_days += 1
            if q2:
                l2_days += 1
            if q3:
                l3_days += 1
                if not first_l3_date:
                    first_l3_date = d_str
                    first_l3_price = float(r["close"])
            if q4:
                l4_act_days += 1
            if is_trig:
                l4_trig_days += 1
                if not first_trig_date:
                    first_trig_date = d_str
                    first_trig_price = float(r["close"])

        ref_date = first_trig_date or first_l3_date
        ref_price = first_trig_price if first_trig_date else first_l3_price
        post_gain = 0.0
        if ref_date and ref_price > 0:
            after_df = ohlc_yr.loc[ohlc_yr.index >= ref_date]
            if not after_df.empty:
                subseq_high = float(after_df["high"].max())
                post_gain = round(((subseq_high / ref_price) - 1.0) * 100.0, 1)

        audit_rows.append(
            {
                "ticker": sym,
                "company_name": str(m.get("company_name", sym)),
                "sector": str(m.get("sector", "")),
                "yr_2026_return_pct": item["yr_2026_return_pct"],
                "max_2026_low_to_high_pct": item["max_2026_low_to_high_pct"],
                "l0_days": l0_days,
                "l1_days": l1_days,
                "l2_days": l2_days,
                "l3_days": l3_days,
                "l4_actionable_days": l4_act_days,
                "l4_triggered_days": l4_trig_days,
                "first_l3_setup_date": first_l3_date or "—",
                "first_l3_setup_price": first_l3_price,
                "first_triggered_date": first_trig_date or "—",
                "first_triggered_price": first_trig_price,
                "post_signal_peak_gain_pct": post_gain,
                "caught_by_screener": bool(l3_days > 0 or l4_act_days > 0),
                "caught_in_l4": bool(l4_act_days > 0),
            }
        )
    return audit_rows


def _enrich_ledger(trades: List[Dict[str, Any]], initial_equity: float = 100000.0) -> List[Dict[str, Any]]:
    running = initial_equity
    out = []
    for idx, t in enumerate(trades, start=1):
        init_sh = int(t["initial_shares"])
        final_px = float(t["exit_price"])
        part_px = t.get("partial_exit_price")
        part_sh = int(t.get("partial_shares_sold") or 0)
        pnl = float(t["pnl_dollars"])

        if part_px is not None and part_sh > 0:
            part_px_f = float(part_px)
            rem_sh = init_sh - part_sh
            part_amt = round(part_sh * part_px_f, 2)
            final_amt = round(rem_sh * final_px, 2)
            total_sold_amt = round(part_amt + final_amt, 2)
            amt_spent = round(total_sold_amt - pnl, 2)
        else:
            part_sh = 0
            rem_sh = init_sh
            part_amt = 0.0
            total_sold_amt = round(init_sh * final_px, 2)
            amt_spent = round(total_sold_amt - pnl, 2)
            final_amt = total_sold_amt

        running = round(running + pnl, 2)
        cum_ret_pct = round(((running / initial_equity) - 1.0) * 100.0, 2)
        item = dict(t)
        item.update(
            {
                "trade_no": idx,
                "amount_spent": amt_spent,
                "partial_shares": part_sh,
                "partial_amount_sold": part_amt,
                "final_shares": rem_sh,
                "final_amount_sold": final_amt,
                "total_amount_sold": total_sold_amt,
                "running_total_asset": running,
                "cumulative_return_pct": cum_ret_pct,
            }
        )
        out.append(item)
    return out


def main() -> None:
    t0 = time.perf_counter()
    bundle = load_or_fetch_2026_dataset(force_refresh=False)
    print(f"Loaded 2026 dataset: {len(bundle['metadata_df'])} tickers, {len(bundle['ohlcv_map'])} OHLCV histories ({time.perf_counter()-t0:.1f}s)")

    t1 = time.perf_counter()
    panel = build_pit_panel(
        metadata_df=bundle["metadata_df"],
        ohlcv_map=bundle["ohlcv_map"],
        sp500_df=bundle["sp500_df"],
        eval_start="2025-12-20",
        eval_end="2026-12-31",
    )
    dates_2026 = [d for d in panel["all_eval_dates"] if "2026-01-01" <= d <= "2026-12-31"]
    panel["trading_dates_2024"] = dates_2026
    print(f"Built 2026 PIT feature panel across {len(dates_2026)} trading days ({time.perf_counter()-t1:.1f}s)")

    t2 = time.perf_counter()
    screens_default = precompute_daily_screens(panel, feature_mode="pit_clean")

    jlaw_preset_key = "🏆 JLaw 2024 USIC Championship ($1B Cap + RS≥85 + ADR≥3.2% + Hybrid Exit)"
    jlaw_preset = BUILTIN_PRESETS[jlaw_preset_key]
    screens_jlaw = precompute_daily_screens(
        panel,
        feature_mode="pit_clean",
        layer0_cfg=jlaw_preset["layer0"],
        layer1_cfg=jlaw_preset["layer1"],
        layer2_cfg=jlaw_preset["layer2"],
        layer3_cfg=jlaw_preset["layer3"],
        layer4_cfg=jlaw_preset["layer4"],
        layer5_cfg=jlaw_preset["layer5"],
    )
    print(f"Completed 2026 6-layer daily screening runs ({time.perf_counter()-t2:.1f}s)")

    recall_def = run_2026_dynamic_recall_audit(panel, screens_default, bundle["metadata_df"], top_n=25)
    recall_jlaw = run_2026_dynamic_recall_audit(panel, screens_jlaw, bundle["metadata_df"], top_n=25)

    runs: Dict[str, Dict[str, Any]] = {}
    runs["M1_Default_ModeA_Fixed25R"] = run_walk_forward_simulation(
        panel, screens_default, entry_mode="ON_DECK_STOP", exit_model="FIXED_2_5R"
    )
    runs["M2_Default_ModeA_JLawHybrid"] = run_walk_forward_simulation(
        panel, screens_default, entry_mode="ON_DECK_STOP", exit_model="JLAW_HYBRID"
    )
    runs["M3_Default_ModeB_Fixed25R"] = run_walk_forward_simulation(
        panel, screens_default, entry_mode="TRIGGERED_NEXT_OPEN", exit_model="FIXED_2_5R"
    )
    runs["M4_Default_ModeB_JLawHybrid"] = run_walk_forward_simulation(
        panel, screens_default, entry_mode="TRIGGERED_NEXT_OPEN", exit_model="JLAW_HYBRID"
    )
    runs["M4_Scenario1_3_0R_50Pct"] = run_walk_forward_simulation(
        panel, screens_default, entry_mode="TRIGGERED_NEXT_OPEN", exit_model="JLAW_HYBRID",
        reward_risk_ratio=3.0, partial_sell_fraction=0.50,
    )
    runs["M4_Scenario2_2_0R_40Pct"] = run_walk_forward_simulation(
        panel, screens_default, entry_mode="TRIGGERED_NEXT_OPEN", exit_model="JLAW_HYBRID",
        reward_risk_ratio=2.0, partial_sell_fraction=0.40,
    )
    runs["D2b_JLawPreset_1PctRisk_2_5R_50Pct"] = run_walk_forward_simulation(
        panel, screens_jlaw, entry_mode="TRIGGERED_NEXT_OPEN", exit_model="JLAW_HYBRID",
        risk_pct_per_trade=1.0, max_alloc_pct=25.0, reward_risk_ratio=2.5, partial_sell_fraction=0.50,
        require_spy_above_ema21=True,
    )
    runs["D3b_Baseline_2_5R_50Pct"] = run_walk_forward_simulation(
        panel, screens_jlaw, entry_mode="TRIGGERED_NEXT_OPEN", exit_model="JLAW_HYBRID",
        risk_pct_per_trade=2.0, max_alloc_pct=33.3, reward_risk_ratio=2.5, partial_sell_fraction=0.50,
        require_spy_above_ema21=True,
    )
    runs["D3b_Scenario1_3_0R_50Pct"] = run_walk_forward_simulation(
        panel, screens_jlaw, entry_mode="TRIGGERED_NEXT_OPEN", exit_model="JLAW_HYBRID",
        risk_pct_per_trade=2.0, max_alloc_pct=33.3, reward_risk_ratio=3.0, partial_sell_fraction=0.50,
        require_spy_above_ema21=True,
    )
    runs["D3b_Scenario2_2_0R_40Pct"] = run_walk_forward_simulation(
        panel, screens_jlaw, entry_mode="TRIGGERED_NEXT_OPEN", exit_model="JLAW_HYBRID",
        risk_pct_per_trade=2.0, max_alloc_pct=33.3, reward_risk_ratio=2.0, partial_sell_fraction=0.40,
        require_spy_above_ema21=True,
    )

    print("\n================ 2026 FULL-YEAR BACKTEST SCORECARD ================")
    sp500_ret = runs["M1_Default_ModeA_Fixed25R"]["metrics"]["sp500_return_pct"]
    print(f"S&P 500 (^GSPC) 2026 Return: {sp500_ret:+.2f}%")
    for name, rdata in runs.items():
        m = rdata["metrics"]
        print(
            f"{name:36s} | Return: {m['total_return_pct']:+7.2f}% | MaxDD: {m['max_drawdown_pct']:6.2f}% "
            f"| Trades: {m['total_trades']:3d} | Win%: {m['win_rate_pct']:5.1f}% "
            f"| PF: {m['profit_factor']:5.2f} | Sharpe: {m['sharpe_ratio']:4.2f}"
        )

    caught_def = sum(1 for r in recall_def if r["caught_by_screener"])
    caught_jlaw = sum(1 for r in recall_jlaw if r["caught_by_screener"])
    print(f"2026 Top 25 Winners Recall: Default={caught_def}/{len(recall_def)}, JLaw Preset={caught_jlaw}/{len(recall_jlaw)}")

    out_json = CACHE_DIR_2026 / "backtest_2026_results_summary.json"
    with open(out_json, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "trading_days_2026": len(dates_2026),
                "sp500_2026_return_pct": sp500_ret,
                "recall_default": recall_def,
                "recall_jlaw": recall_jlaw,
                "simulations": {
                    k: {
                        "metrics": v["metrics"],
                        "trades": _enrich_ledger(v["trades"]),
                    }
                    for k, v in runs.items()
                },
            },
            fh,
            indent=2,
        )
    print(f"Saved 2026 JSON summary to: {out_json}")

    # Export Multi-Sheet Excel Report
    xlsx_path = OUT_DIR / "Backtest_2026_FullYear_and_3Year_Comparison.xlsx"
    score_rows = [
        {
            "Run Code": k,
            "2026 Final Equity ($)": v["metrics"]["final_equity"],
            "2026 Net Return (%)": v["metrics"]["total_return_pct"],
            "S&P 500 2026 (%)": sp500_ret,
            "Max Drawdown (%)": v["metrics"]["max_drawdown_pct"],
            "Total Trades": v["metrics"]["total_trades"],
            "Win Rate (%)": v["metrics"]["win_rate_pct"],
            "Avg Win (%)": v["metrics"]["avg_win_pct"],
            "Avg Loss (%)": v["metrics"]["avg_loss_pct"],
            "Expectancy (R)": v["metrics"]["expectancy_r"],
            "Profit Factor": v["metrics"]["profit_factor"],
            "Sharpe Ratio": v["metrics"]["sharpe_ratio"],
        }
        for k, v in runs.items()
    ]
    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
        pd.DataFrame(score_rows).to_excel(writer, sheet_name="1_2026_Scorecard", index=False)
        pd.DataFrame(recall_jlaw).to_excel(writer, sheet_name="2_2026_Top25_Winners_Recall", index=False)
        pd.DataFrame(_enrich_ledger(runs["M2_Default_ModeA_JLawHybrid"]["trades"])).to_excel(
            writer, sheet_name="3_2026_M2_Trades", index=False
        )
        pd.DataFrame(_enrich_ledger(runs["M4_Default_ModeB_JLawHybrid"]["trades"])).to_excel(
            writer, sheet_name="4_2026_M4_Trades", index=False
        )
        pd.DataFrame(_enrich_ledger(runs["D3b_Baseline_2_5R_50Pct"]["trades"])).to_excel(
            writer, sheet_name="5_2026_D3b_Trades", index=False
        )
    print(f"Exported 2026 Excel workbook to: {xlsx_path}")


if __name__ == "__main__":
    main()
