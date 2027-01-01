"""
Daily EOD Layer 4 Screener & Excel `Layer4_Daily_Log` Appender.
Used by the Antigravity Scheduled Task (`daily-us-stock-layer3-screener`):
    python "c:\BKCHO\Job\USStockVCP\scripts\daily_l4_screener.py" --xlsx "<path_to_daily_screener.xlsx>" --summary "<path_to_summary.json>"
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List

import openpyxl
import pandas as pd
import yfinance as yf

PROJECT_DIR = Path(__file__).resolve().parents[1]
SHEET_NAME = "Layer4_Daily_Log"

OUTPUT_COLUMNS: List[str] = [
    "as_of_date",
    "ticker",
    "company_name",
    "sector",
    "industry",
    "action_status_badge",
    "vcp_score",
    "vcp_badge",
    "last_contraction_pct",
    "vol_dryup_pct",
    "adr_20_pct",
    "dist_to_ema21_pct",
    "pivot_price",
    "dist_to_pivot_pct",
    "close",
    "ema_21",
    "ema_50",
    "composite_score",
    "rs_percentile",
    "group_rs_percentile",
    "industry_rank_str",
    "stop_loss_price",
    "risk_pct",
    "target_price",
    "tv_url",
]


def normalize_date_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, (datetime, date)):
        return val.strftime("%Y-%m-%d")
    s = str(val).strip()
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return s[:10]
    return s


def get_latest_us_trading_date() -> str:
    for sym in ["^GSPC", "SPY"]:
        try:
            hist = yf.Ticker(sym).history(period="5d", interval="1d", auto_adjust=True)
            if hist is not None and not hist.empty:
                closes = hist["Close"].dropna()
                if not closes.empty:
                    return str(closes.index[-1].date())
        except Exception:
            continue
    return ""


def clean_cell_value(val: Any) -> Any:
    if val is None:
        return ""
    if pd.isna(val):
        return ""
    if hasattr(val, "item"):
        return val.item()
    return val


def run_daily_screener(xlsx_path: Path, summary_path: Path | None = None) -> Dict[str, Any]:
    os.chdir(str(PROJECT_DIR))
    if str(PROJECT_DIR) not in sys.path:
        sys.path.insert(0, str(PROJECT_DIR))

    from src.config import (
        build_tv_chart_url,
        get_default_layer0_config,
        get_default_layer1_config,
        get_default_layer2_config,
        get_default_layer3_config,
        get_default_layer4_config,
        get_default_layer5_config,
    )
    from src.infrastructure.market_repo import load_cached_market_data
    from src.infrastructure.supabase_client import is_supabase_configured
    from src.infrastructure.user_prefs_repo import load_tv_layout_id
    from src.layers import run_screening_pipeline
    from src.providers.eod_sync_service import refresh_daily_market_data

    latest_trade_date = get_latest_us_trading_date()
    print(f"Latest US trading date from yfinance: {latest_trade_date}")

    sb_configured = is_supabase_configured()
    print(f"Supabase configured: {sb_configured}")

    df_universe = None
    sp500_bm = None
    data_source = "live_refresh"

    if sb_configured:
        df_cached, bm_cached = load_cached_market_data()
        cached_date = bm_cached.get("as_of_date", "") if isinstance(bm_cached, dict) else ""
        print(f"Supabase cached as_of_date: {cached_date}, rows: {0 if df_cached is None else len(df_cached)}")
        if (
            df_cached is not None
            and not df_cached.empty
            and isinstance(bm_cached, dict)
            and (not latest_trade_date or cached_date == latest_trade_date)
        ):
            df_universe, sp500_bm = df_cached, bm_cached
            data_source = "supabase_cache"
            print("Using already-synced Supabase snapshot for latest trading day.")

    if df_universe is None or df_universe.empty or sp500_bm is None:
        print("Running refresh_daily_market_data(enrich_yf=True, max_symbols_for_yf=800)...")
        df_universe, sp500_bm = refresh_daily_market_data(
            enrich_yf=True,
            max_symbols_for_yf=800,
            progress_callback=lambda p, msg: print(f"[{int(p * 100):3d}%] {msg}"),
        )
        data_source = "live_refresh"

    as_of_date = normalize_date_str(sp500_bm.get("as_of_date", latest_trade_date))
    print(f"Screening as_of_date: {as_of_date}, universe rows: {len(df_universe)}")

    result = run_screening_pipeline(
        df_universe=df_universe,
        sp500_bm=sp500_bm,
        layer0_cfg=get_default_layer0_config(),
        layer1_cfg=get_default_layer1_config(),
        layer2_cfg=get_default_layer2_config(),
        layer3_cfg=get_default_layer3_config(),
        layer4_cfg=get_default_layer4_config(),
        layer5_cfg=get_default_layer5_config(),
    )

    df_scored = result.df_scored.copy()
    mask = (
        df_scored.get("qualified_all", pd.Series(False, index=df_scored.index)).fillna(False).astype(bool)
        & df_scored.get("l2_qualified", pd.Series(False, index=df_scored.index)).fillna(False).astype(bool)
        & df_scored.get("l3_qualified", pd.Series(False, index=df_scored.index)).fillna(False).astype(bool)
        & df_scored.get("l4_qualified", pd.Series(False, index=df_scored.index)).fillna(False).astype(bool)
        & df_scored.get("action_status", pd.Series("", index=df_scored.index)).isin(["TRIGGERED", "BUY_ZONE", "ON_DECK"])
    )
    df_l4 = df_scored[mask].copy()

    status_rank_map = {"TRIGGERED": 0, "BUY_ZONE": 1, "ON_DECK": 2}
    if not df_l4.empty:
        df_l4["_status_rank"] = df_l4["action_status"].map(status_rank_map).fillna(9)
        sort_cols = [c for c in ["_status_rank", "composite_score", "vcp_score", "rs_percentile"] if c in df_l4.columns]
        sort_asc = [True, False, False, False][: len(sort_cols)]
        df_l4 = df_l4.sort_values(by=sort_cols, ascending=sort_asc).reset_index(drop=True)

        tv_layout_id = load_tv_layout_id()
        df_l4["as_of_date"] = as_of_date
        df_l4["tv_url"] = df_l4.apply(
            lambda r: build_tv_chart_url(str(r.get("exchange", "NASDAQ")), str(r["ticker"]), tv_layout_id),
            axis=1,
        )

    trig_cnt = int((df_l4["action_status"] == "TRIGGERED").sum()) if not df_l4.empty else 0
    bz_cnt = int((df_l4["action_status"] == "BUY_ZONE").sum()) if not df_l4.empty else 0
    deck_cnt = int((df_l4["action_status"] == "ON_DECK").sum()) if not df_l4.empty else 0

    if xlsx_path.is_file():
        wb = openpyxl.load_workbook(xlsx_path)
    else:
        wb = openpyxl.Workbook()
        if wb.active and wb.active.title != SHEET_NAME:
            wb.active.title = SHEET_NAME
            wb.active.append(OUTPUT_COLUMNS)

    if SHEET_NAME not in wb.sheetnames:
        ws = wb.create_sheet(title=SHEET_NAME)
        ws.append(OUTPUT_COLUMNS)
        headers = list(OUTPUT_COLUMNS)
    else:
        ws = wb[SHEET_NAME]
        headers = [ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)]
        if not headers or headers[0] is None:
            headers = list(OUTPUT_COLUMNS)
            for c_idx, h in enumerate(headers, start=1):
                ws.cell(row=1, column=c_idx, value=h)

    col_index_by_name = {str(h): idx for idx, h in enumerate(headers) if h is not None}
    date_col_idx = col_index_by_name.get("as_of_date", 0)

    kept_rows: List[List[Any]] = []
    removed_existing = 0
    for r_idx in range(2, ws.max_row + 1):
        row_vals = [ws.cell(row=r_idx, column=c_idx).value for c_idx in range(1, len(headers) + 1)]
        if all(v is None or str(v).strip() == "" for v in row_vals):
            continue
        row_date = normalize_date_str(row_vals[date_col_idx] if date_col_idx < len(row_vals) else "")
        if row_date == as_of_date:
            removed_existing += 1
            continue
        kept_rows.append(row_vals)

    mapped_new_rows: List[List[Any]] = []
    for _, r in df_l4.iterrows():
        mapped_new_rows.append([clean_cell_value(r.get(str(h), "")) for h in headers])

    all_data_rows = kept_rows + mapped_new_rows

    if ws.max_row >= 2:
        ws.delete_rows(2, ws.max_row - 1)
    for row_vals in all_data_rows:
        ws.append(row_vals)

    xlsx_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(xlsx_path)

    top_10 = [
        {
            "ticker": str(r["ticker"]),
            "action_status": str(r["action_status"]),
            "composite_score": float(r["composite_score"]),
            "vcp_score": float(r["vcp_score"]),
            "rs_percentile": int(r["rs_percentile"]),
            "close": float(r["close"]),
            "pivot_price": float(r["pivot_price"]),
            "dist_to_pivot_pct": float(r["dist_to_pivot_pct"]),
        }
        for _, r in df_l4.head(10).iterrows()
    ]

    summary: Dict[str, Any] = {
        "as_of_date": as_of_date,
        "latest_us_trading_date": latest_trade_date,
        "data_source": data_source,
        "universe_rows": int(len(df_universe)),
        "layer0_count": int(result.summary_meta.get("layer0_count", len(result.df_l0))),
        "layer1_count": int(result.summary_meta.get("qualified_count", 0)),
        "layer2_count": int(result.summary_meta.get("l2_qualified_count", 0)),
        "layer3_count": int(result.summary_meta.get("l3_qualified_count", 0)),
        "layer4_count": int(len(df_l4)),
        "triggered_count": trig_cnt,
        "buy_zone_count": bz_cnt,
        "on_deck_count": deck_cnt,
        "removed_duplicate_rows": removed_existing,
        "existing_kept_rows": len(kept_rows),
        "total_cumulative_rows": len(all_data_rows),
        "top_10": top_10,
        "sp500_benchmark": {
            "symbol": sp500_bm.get("symbol"),
            "last_close": sp500_bm.get("last_close"),
            "market_regime": sp500_bm.get("market_regime"),
            "perf_1m_pct": sp500_bm.get("perf_1m_pct"),
            "perf_6m_pct": sp500_bm.get("perf_6m_pct"),
        },
    }

    if summary_path is not None:
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run USStockVCP Daily Layer 4 Screener & Excel Log Appender")
    parser.add_argument("--xlsx", required=True, help="Path to the downloaded daily_screener.xlsx")
    parser.add_argument("--summary", default="", help="Optional path to write summary.json")
    args = parser.parse_args()

    xlsx_p = Path(args.xlsx).resolve()
    summary_p = Path(args.summary).resolve() if args.summary else None
    run_daily_screener(xlsx_p, summary_p)


if __name__ == "__main__":
    main()
