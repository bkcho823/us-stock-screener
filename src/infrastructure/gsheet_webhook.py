"""
Google Sheets Webhook Sync Service (Scheme A: Google Apps Script Webhook).
Formats Layer 4 actionable breakout candidates (`TRIGGERED`, `BUY_ZONE`, `ON_DECK`)
into the standardized 25-column `Layer4_Daily_Log` schema and pushes idempotently
(deduplicated by `as_of_date`) to a Google Apps Script Web App endpoint.

Credentials resolution order (mirrors `get_supabase_credentials()`):
  1. Environment variables (`GSHEET_WEBHOOK_URL`, `GSHEET_WEBHOOK_TOKEN`) — GitHub Actions / CLI
  2. Local `.streamlit/secrets.toml` via `tomllib` — local CLI / scheduled runs
  3. Streamlit `st.secrets` — Streamlit Community Cloud (`https://share.streamlit.io/`)

Standalone CLI usage (loads cached snapshot from Supabase and pushes Layer 4):
    python -m src.infrastructure.gsheet_webhook
"""

from __future__ import annotations

import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import requests

from src.config import (
    build_tv_chart_url,
    get_default_layer0_config,
    get_default_layer1_config,
    get_default_layer2_config,
    get_default_layer3_config,
    get_default_layer4_config,
    get_default_layer5_config,
)
from src.layers import run_screening_pipeline

_PROJECT_ROOT = Path(__file__).resolve().parents[2]

LAYER4_SHEET_NAME = "Layer4_Daily_Log"
ACTIONABLE_L4_STATUSES = ("TRIGGERED", "BUY_ZONE", "ON_DECK")

# Fixed 25 output columns in exact specification order (Columns A through Y)
LAYER4_LOG_COLUMNS: List[str] = [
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


def _clean_secret_str(val: Any) -> str:
    return str(val or "").strip().strip('"').strip("'")


def get_gsheet_webhook_credentials() -> Tuple[str, str]:
    """
    Retrieves `GSHEET_WEBHOOK_URL` and `GSHEET_WEBHOOK_TOKEN` from:
      1. `os.environ` (GitHub Actions / CLI)
      2. `.streamlit/secrets.toml` (local CLI convenience)
      3. `st.secrets` (Streamlit Community Cloud)
    """
    url = _clean_secret_str(os.environ.get("GSHEET_WEBHOOK_URL", ""))
    token = _clean_secret_str(os.environ.get("GSHEET_WEBHOOK_TOKEN", ""))

    if not url or not token:
        secrets_path = _PROJECT_ROOT / ".streamlit" / "secrets.toml"
        if secrets_path.is_file():
            try:
                import tomllib

                data = tomllib.loads(secrets_path.read_text(encoding="utf-8-sig"))
                if not url and "GSHEET_WEBHOOK_URL" in data:
                    url = _clean_secret_str(data["GSHEET_WEBHOOK_URL"])
                if not token and "GSHEET_WEBHOOK_TOKEN" in data:
                    token = _clean_secret_str(data["GSHEET_WEBHOOK_TOKEN"])
            except Exception:
                pass

    if not url or not token:
        try:
            import streamlit as st

            if not url and "GSHEET_WEBHOOK_URL" in st.secrets:
                url = _clean_secret_str(st.secrets["GSHEET_WEBHOOK_URL"])
            if not token and "GSHEET_WEBHOOK_TOKEN" in st.secrets:
                token = _clean_secret_str(st.secrets["GSHEET_WEBHOOK_TOKEN"])
        except Exception:
            pass

    return url, token


def is_gsheet_webhook_configured() -> bool:
    """Returns True when a non-empty `GSHEET_WEBHOOK_URL` is configured."""
    url, _ = get_gsheet_webhook_credentials()
    return bool(url)


def build_layer4_daily_log_df(
    df_scored: pd.DataFrame,
    as_of_date: str,
    tv_layout_id: str = "",
) -> pd.DataFrame:
    """
    Filters, sorts, and formats `result.df_scored` into the standardized 25-column
    `Layer4_Daily_Log` DataFrame:
      - Filter: `qualified_all == True` & `l2_qualified == True` & `l3_qualified == True`
                & `l4_qualified == True` & `action_status in {'TRIGGERED', 'BUY_ZONE', 'ON_DECK'}`
      - Sort: `action_status` (`TRIGGERED` -> `BUY_ZONE` -> `ON_DECK`), then
              `composite_score`, `vcp_score`, `rs_percentile` descending.
    """
    if df_scored is None or df_scored.empty:
        return pd.DataFrame(columns=LAYER4_LOG_COLUMNS)

    idx = df_scored.index
    mask = (
        df_scored.get("qualified_all", pd.Series(False, index=idx)).fillna(False).astype(bool)
        & df_scored.get("l2_qualified", pd.Series(False, index=idx)).fillna(False).astype(bool)
        & df_scored.get("l3_qualified", pd.Series(False, index=idx)).fillna(False).astype(bool)
        & df_scored.get("l4_qualified", pd.Series(False, index=idx)).fillna(False).astype(bool)
        & df_scored.get("action_status", pd.Series("", index=idx))
        .fillna("")
        .astype(str)
        .str.upper()
        .isin(ACTIONABLE_L4_STATUSES)
    )

    df_l4 = df_scored[mask].copy()
    if df_l4.empty:
        return pd.DataFrame(columns=LAYER4_LOG_COLUMNS)

    status_rank_map = {"TRIGGERED": 0, "BUY_ZONE": 1, "ON_DECK": 2}
    df_l4["_status_rank"] = (
        df_l4["action_status"].astype(str).str.upper().map(status_rank_map).fillna(9)
    )

    sort_cols: List[str] = ["_status_rank"]
    sort_asc: List[bool] = [True]
    for col in ("composite_score", "vcp_score", "rs_percentile"):
        if col in df_l4.columns:
            sort_cols.append(col)
            sort_asc.append(False)

    df_l4 = df_l4.sort_values(by=sort_cols, ascending=sort_asc).reset_index(drop=True)

    clean_date = str(as_of_date or "").strip() or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    df_l4["as_of_date"] = clean_date
    df_l4["tv_url"] = df_l4.apply(
        lambda r: build_tv_chart_url(
            str(r.get("exchange", "NASDAQ") or "NASDAQ"),
            str(r.get("ticker", "")).strip(),
            tv_layout_id,
        ),
        axis=1,
    )

    # Clean numeric rounding for spreadsheet readability
    round_2_cols = (
        "last_contraction_pct",
        "adr_20_pct",
        "dist_to_ema21_pct",
        "pivot_price",
        "dist_to_pivot_pct",
        "close",
        "ema_21",
        "ema_50",
        "stop_loss_price",
        "risk_pct",
        "target_price",
    )
    round_1_cols = ("vcp_score", "vol_dryup_pct", "composite_score")
    int_cols = ("rs_percentile", "group_rs_percentile")

    for c in round_2_cols:
        if c in df_l4.columns:
            df_l4[c] = pd.to_numeric(df_l4[c], errors="coerce").round(2)
    for c in round_1_cols:
        if c in df_l4.columns:
            df_l4[c] = pd.to_numeric(df_l4[c], errors="coerce").round(1)
    for c in int_cols:
        if c in df_l4.columns:
            df_l4[c] = pd.to_numeric(df_l4[c], errors="coerce").round(0).astype("Int64")

    for c in LAYER4_LOG_COLUMNS:
        if c not in df_l4.columns:
            df_l4[c] = ""

    return df_l4[LAYER4_LOG_COLUMNS].copy()


def _to_json_safe_cell(val: Any) -> Any:
    """Converts pandas/numpy cell values into JSON-safe native Python primitives."""
    if val is None or val is pd.NA:
        return ""
    if isinstance(val, (float, np.floating)):
        f_val = float(val)
        if math.isnan(f_val) or math.isinf(f_val):
            return ""
        return f_val
    if isinstance(val, (int, np.integer)):
        return int(val)
    if isinstance(val, (bool, np.bool_)):
        return bool(val)
    try:
        if pd.isna(val):
            return ""
    except Exception:
        pass
    return str(val)


def push_layer4_log_to_gsheet(
    df_log: pd.DataFrame,
    as_of_date: str,
    sheet_name: str = LAYER4_SHEET_NAME,
) -> Dict[str, Any]:
    """
    Sends the formatted 25-column `Layer4_Daily_Log` rows to the configured
    Google Apps Script Web App Webhook via HTTP POST.
    """
    webhook_url, webhook_token = get_gsheet_webhook_credentials()
    if not webhook_url:
        raise RuntimeError(
            "GSHEET_WEBHOOK_URL is not configured in environment variables or Streamlit secrets."
        )

    clean_date = str(as_of_date or "").strip() or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    ordered_df = df_log.reindex(columns=LAYER4_LOG_COLUMNS) if not df_log.empty else pd.DataFrame(columns=LAYER4_LOG_COLUMNS)

    rows: List[List[Any]] = [
        [_to_json_safe_cell(v) for v in row]
        for row in ordered_df.itertuples(index=False, name=None)
    ]

    payload: Dict[str, Any] = {
        "token": webhook_token,
        "sheet_name": sheet_name,
        "as_of_date": clean_date,
        "columns": LAYER4_LOG_COLUMNS,
        "rows": rows,
    }

    resp = requests.post(
        webhook_url,
        json=payload,
        timeout=45,
        allow_redirects=True,
    )

    if not resp.ok:
        snippet = (resp.text or "")[:300]
        raise RuntimeError(
            f"Google Sheets Webhook HTTP {resp.status_code} error: {snippet}"
        )

    try:
        data = resp.json()
    except ValueError as exc:
        body_preview = (resp.text or "").strip()[:200]
        if "accounts.google.com" in resp.url or "<!DOCTYPE html" in body_preview or "<html" in body_preview.lower():
            raise RuntimeError(
                "Google Apps Script Webhook returned an HTML page instead of JSON. "
                "Please verify that the Web App deployment has 'Who has access' set to 'Anyone' "
                "and the URL ends with '/exec'."
            ) from exc
        raise RuntimeError(
            f"Google Apps Script Webhook returned invalid JSON: {body_preview}"
        ) from exc

    if not isinstance(data, dict) or not data.get("ok", False):
        err_msg = data.get("error", str(data)) if isinstance(data, dict) else str(data)
        raise RuntimeError(f"Google Apps Script Webhook rejected request: {err_msg}")

    return {
        "ok": True,
        "sheet_name": str(data.get("sheet_name", sheet_name)),
        "as_of_date": str(data.get("as_of_date", clean_date)),
        "removed_count": int(data.get("removed_count", 0)),
        "appended_count": int(data.get("appended_count", len(rows))),
        "total_rows": data.get("total_rows"),
    }


def sync_scored_df_to_gsheet(
    df_scored: pd.DataFrame,
    sp500_bm: Optional[Dict[str, Any]] = None,
    tv_layout_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Formats an already-evaluated `result.df_scored` DataFrame and pushes its
    actionable Layer 4 candidates (`TRIGGERED`, `BUY_ZONE`, `ON_DECK`) to Google Sheets.
    """
    from src.infrastructure.user_prefs_repo import load_tv_layout_id

    as_of_date = ""
    if isinstance(sp500_bm, dict):
        as_of_date = str(sp500_bm.get("as_of_date", "") or "").strip()
    if not as_of_date:
        as_of_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    effective_layout_id = tv_layout_id if tv_layout_id is not None else load_tv_layout_id()
    df_log = build_layer4_daily_log_df(
        df_scored=df_scored,
        as_of_date=as_of_date,
        tv_layout_id=effective_layout_id,
    )
    return push_layer4_log_to_gsheet(df_log=df_log, as_of_date=as_of_date)


def sync_default_strategy_to_gsheet(
    df_universe: pd.DataFrame,
    sp500_bm: Dict[str, Any],
    tv_layout_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Evaluates the default `Bryan's Full Setup` (`get_default_layer0_config()` through
    `get_default_layer5_config()`) against `df_universe` & `sp500_bm`, and pushes the
    resulting Layer 4 actionable log rows to Google Sheets.
    """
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
    return sync_scored_df_to_gsheet(
        df_scored=result.df_scored,
        sp500_bm=sp500_bm,
        tv_layout_id=tv_layout_id,
    )


def _run_cli() -> int:
    """
    CLI entrypoint (`python -m src.infrastructure.gsheet_webhook`):
    Loads cached EOD snapshot from Supabase (or fetches live if unavailable) and pushes
    `Bryan's Full Setup` Layer 4 daily candidates to Google Sheets.
    """
    if not is_gsheet_webhook_configured():
        print(
            "[GSheet] Skipping Google Sheets sync: GSHEET_WEBHOOK_URL is not set "
            "in environment variables or .streamlit/secrets.toml."
        )
        return 0

    from src.infrastructure.market_repo import load_cached_market_data
    from src.providers.eod_sync_service import refresh_daily_market_data

    df_universe, sp500_bm = load_cached_market_data()
    if df_universe is None or df_universe.empty or sp500_bm is None:
        print("[GSheet] No cached snapshot found in Supabase; fetching live EOD market data...")
        df_universe, sp500_bm = refresh_daily_market_data(enrich_yf=True, max_symbols_for_yf=800)

    print(
        f"[GSheet] Evaluating Bryan's Full Setup on {len(df_universe)} equities "
        f"(as_of_date={sp500_bm.get('as_of_date', 'N/A')})..."
    )
    res = sync_default_strategy_to_gsheet(df_universe=df_universe, sp500_bm=sp500_bm)
    print(
        f"[GSheet] Sync complete -> sheet='{res['sheet_name']}', "
        f"as_of_date={res['as_of_date']}, removed={res['removed_count']}, "
        f"appended={res['appended_count']}, total_rows={res.get('total_rows')}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(_run_cli())
