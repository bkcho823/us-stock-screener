"""
Unit tests for Google Sheets Webhook Sync Service (`src/infrastructure/gsheet_webhook.py`).
Verifies:
  1. Exact 25-column output schema & ordering (`LAYER4_LOG_COLUMNS`).
  2. Strict Layer 4 filtering (`qualified_all`, `l2_qualified`, `l3_qualified`, `l4_qualified`,
     and `action_status` in `TRIGGERED`, `BUY_ZONE`, `ON_DECK`, excluding `BUILDING` & `EXTENDED`).
  3. Priority sorting (`TRIGGERED` -> `BUY_ZONE` -> `ON_DECK`, then `composite_score`, `vcp_score`, `rs_percentile` desc).
  4. JSON-safe serialization & `requests.post` payload structure, plus HTML redirect error detection.
"""

from __future__ import annotations

import os
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd

from src.infrastructure.gsheet_webhook import (
    LAYER4_LOG_COLUMNS,
    LAYER4_SHEET_NAME,
    build_layer4_daily_log_df,
    push_layer4_log_to_gsheet,
)


class TestGSheetWebhook(unittest.TestCase):
    def test_column_count_and_exact_order(self) -> None:
        expected = [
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
        self.assertEqual(len(LAYER4_LOG_COLUMNS), 25)
        self.assertEqual(LAYER4_LOG_COLUMNS, expected)

    def test_filtering_and_sorting_rules(self) -> None:
        df_mock = pd.DataFrame(
            [
                {
                    "ticker": "DECK_LOW",
                    "exchange": "NASDAQ",
                    "company_name": "Deck Low Inc",
                    "sector": "Tech",
                    "industry": "Software",
                    "qualified_all": True,
                    "l2_qualified": True,
                    "l3_qualified": True,
                    "l4_qualified": True,
                    "action_status": "ON_DECK",
                    "action_status_badge": "⏳ ON DECK (-1.0%)",
                    "composite_score": 82.0,
                    "vcp_score": 70.0,
                    "rs_percentile": 90,
                    "close": 100.0,
                    "ema_21": 96.12345,
                    "ema_50": 92.98765,
                },
                {
                    "ticker": "BUY_A",
                    "exchange": "NYSE",
                    "company_name": "Buy Zone Corp",
                    "sector": "Health",
                    "industry": "MedTech",
                    "qualified_all": True,
                    "l2_qualified": True,
                    "l3_qualified": True,
                    "l4_qualified": True,
                    "action_status": "BUY_ZONE",
                    "action_status_badge": "⚡ BUY ZONE (+1.2%)",
                    "composite_score": 88.5,
                    "vcp_score": 75.0,
                    "rs_percentile": 94,
                    "close": 50.5,
                    "ema_21": 48.0,
                    "ema_50": 45.0,
                },
                {
                    "ticker": "TRIG_TOP",
                    "exchange": "NASDAQ",
                    "company_name": "Triggered Rocket",
                    "sector": "Tech",
                    "industry": "Semis",
                    "qualified_all": True,
                    "l2_qualified": True,
                    "l3_qualified": True,
                    "l4_qualified": True,
                    "action_status": "TRIGGERED",
                    "action_status_badge": "🚀 TRIGGERED (+2.1%)",
                    "composite_score": 95.0,
                    "vcp_score": 85.0,
                    "rs_percentile": 99,
                    "close": 210.0,
                    "ema_21": 198.0,
                    "ema_50": 180.0,
                },
                {
                    "ticker": "DECK_HIGH",
                    "exchange": "NYSE",
                    "company_name": "Deck High Inc",
                    "sector": "Tech",
                    "industry": "Software",
                    "qualified_all": True,
                    "l2_qualified": True,
                    "l3_qualified": True,
                    "l4_qualified": True,
                    "action_status": "ON_DECK",
                    "action_status_badge": "⏳ ON DECK (-0.5%)",
                    "composite_score": 91.0,
                    "vcp_score": 80.0,
                    "rs_percentile": 96,
                    "close": 120.0,
                    "ema_21": 115.0,
                    "ema_50": 108.0,
                },
                # Should be excluded: EXTENDED even if l4_qualified=True
                {
                    "ticker": "EXT_SKIP",
                    "qualified_all": True,
                    "l2_qualified": True,
                    "l3_qualified": True,
                    "l4_qualified": True,
                    "action_status": "EXTENDED",
                    "composite_score": 99.0,
                },
                # Should be excluded: BUILDING
                {
                    "ticker": "BLD_SKIP",
                    "qualified_all": True,
                    "l2_qualified": True,
                    "l3_qualified": True,
                    "l4_qualified": True,
                    "action_status": "BUILDING",
                    "composite_score": 99.0,
                },
                # Should be excluded: l3_qualified=False
                {
                    "ticker": "L3_FAIL",
                    "qualified_all": True,
                    "l2_qualified": True,
                    "l3_qualified": False,
                    "l4_qualified": True,
                    "action_status": "TRIGGERED",
                    "composite_score": 99.0,
                },
            ]
        )

        out = build_layer4_daily_log_df(df_mock, as_of_date="2026-12-30", tv_layout_id="AbCd1234")
        self.assertEqual(list(out.columns), LAYER4_LOG_COLUMNS)
        self.assertEqual(out["ticker"].tolist(), ["TRIG_TOP", "BUY_A", "DECK_HIGH", "DECK_LOW"])
        self.assertTrue((out["as_of_date"] == "2026-12-30").all())
        self.assertEqual(
            out.loc[0, "tv_url"],
            "https://www.tradingview.com/chart/AbCd1234/?symbol=NASDAQ%3ATRIG_TOP",
        )
        # Verify rounding of ema_21 / ema_50
        self.assertEqual(out.loc[3, "ema_21"], 96.12)
        self.assertEqual(out.loc[3, "ema_50"], 92.99)

    @patch("src.infrastructure.gsheet_webhook.requests.post")
    def test_push_webhook_payload_and_response(self, mock_post: MagicMock) -> None:
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.status_code = 200
        mock_resp.url = "https://script.googleusercontent.com/macros/echo"
        mock_resp.json.return_value = {
            "ok": True,
            "sheet_name": LAYER4_SHEET_NAME,
            "as_of_date": "2026-12-30",
            "removed_count": 2,
            "appended_count": 1,
            "total_rows": 24,
        }
        mock_post.return_value = mock_resp

        df_log = pd.DataFrame(
            [
                {
                    "as_of_date": "2026-12-30",
                    "ticker": "NVDA",
                    "vcp_score": np.nan,  # Should cleanly serialize as ""
                    "rs_percentile": 98,
                }
            ]
        ).reindex(columns=LAYER4_LOG_COLUMNS)

        with patch.dict(
            os.environ,
            {
                "GSHEET_WEBHOOK_URL": "https://script.google.com/macros/s/TEST_ID/exec",
                "GSHEET_WEBHOOK_TOKEN": "my-secret-token",
            },
            clear=False,
        ):
            res = push_layer4_log_to_gsheet(df_log, as_of_date="2026-12-30")

        self.assertTrue(res["ok"])
        self.assertEqual(res["removed_count"], 2)
        self.assertEqual(res["appended_count"], 1)

        called_kwargs = mock_post.call_args.kwargs
        sent_payload = called_kwargs["json"]
        self.assertEqual(sent_payload["token"], "my-secret-token")
        self.assertEqual(sent_payload["sheet_name"], "Layer4_Daily_Log")
        self.assertEqual(sent_payload["as_of_date"], "2026-12-30")
        self.assertEqual(sent_payload["columns"], LAYER4_LOG_COLUMNS)
        self.assertEqual(len(sent_payload["rows"]), 1)
        self.assertEqual(len(sent_payload["rows"][0]), 25)
        self.assertEqual(sent_payload["rows"][0][0], "2026-12-30")
        self.assertEqual(sent_payload["rows"][0][1], "NVDA")
        self.assertEqual(sent_payload["rows"][0][6], "")  # NaN -> ""

    @patch("src.infrastructure.gsheet_webhook.requests.post")
    def test_html_login_redirect_raises_actionable_error(self, mock_post: MagicMock) -> None:
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.status_code = 200
        mock_resp.url = "https://accounts.google.com/ServiceLogin"
        mock_resp.text = "<!DOCTYPE html><html><body>Sign in</body></html>"
        mock_resp.json.side_effect = ValueError("No JSON")
        mock_post.return_value = mock_resp

        empty_df = pd.DataFrame(columns=LAYER4_LOG_COLUMNS)
        with patch.dict(
            os.environ,
            {"GSHEET_WEBHOOK_URL": "https://script.google.com/macros/s/TEST_ID/exec"},
            clear=False,
        ):
            with self.assertRaises(RuntimeError) as ctx:
                push_layer4_log_to_gsheet(empty_df, as_of_date="2026-12-30")
            self.assertIn("Anyone", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
