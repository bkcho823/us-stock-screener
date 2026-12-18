"""
TradingView Chart Cockpit & Multi-Chart Wall (`src/ui/tradingview_cockpit.py`) —
Supports two interactive modes inside the Layer 3 tab:
  1. Multi-Chart TradingView Wall (`render_tradingview_chart_wall`):
     Displays ALL stocks on the current Layer 3 page in a single 2- or 3-column CSS Grid
     using official TradingView Advanced Charts (`s3.tradingview.com/tv.js`), with
     IntersectionObserver lazy-loading + staggered initialization so 20-50+ charts load smoothly
     without freezing the browser. Each card includes key VCP/Pivot/RS metrics and a 1-click
     'BKCHO Chart ↗' link to the user's saved TradingView layout.
  2. Single-Stock Expanded Cockpit (`render_tradingview_cockpit`):
     Full-size TradingView chart with Prev/Next keyboard shortcuts (`PageUp`/`PageDown`/`Space`)
     and live Yahoo Finance news catalyst / risk scanner.
"""

from __future__ import annotations

import html
import json
import math
from typing import Any, Dict, List

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from src.config import build_tv_chart_url, extract_tv_layout_id
from src.providers.yahoo_finance import fetch_stock_news_catalyst


DEFAULT_TV_STUDIES: List[Dict[str, Any]] = [
    {"id": "MASimple@tv-basicstudies", "inputs": {"length": 10}},
    {"id": "MAExp@tv-basicstudies", "inputs": {"length": 21}},
    {"id": "MASimple@tv-basicstudies", "inputs": {"length": 50}},
    {"id": "MASimple@tv-basicstudies", "inputs": {"length": 150}},
    {"id": "MASimple@tv-basicstudies", "inputs": {"length": 200}},
]


def _build_selected_studies(study_flags: Dict[str, bool] | None = None) -> List[Dict[str, Any]]:
    """Builds TradingView built-in studies array matching user's custom indicator selections."""
    if not study_flags:
        return list(DEFAULT_TV_STUDIES)
    studies: List[Dict[str, Any]] = []
    if study_flags.get("sma10", True):
        studies.append({"id": "MASimple@tv-basicstudies", "inputs": {"length": 10}})
    if study_flags.get("ema21", True):
        studies.append({"id": "MAExp@tv-basicstudies", "inputs": {"length": 21}})
    if study_flags.get("sma50", True):
        studies.append({"id": "MASimple@tv-basicstudies", "inputs": {"length": 50}})
    if study_flags.get("sma150", True):
        studies.append({"id": "MASimple@tv-basicstudies", "inputs": {"length": 150}})
    if study_flags.get("sma200", True):
        studies.append({"id": "MASimple@tv-basicstudies", "inputs": {"length": 200}})
    if study_flags.get("rsi", False):
        studies.append({"id": "RSI@tv-basicstudies"})
    if study_flags.get("macd", False):
        studies.append({"id": "MACD@tv-basicstudies"})
    if study_flags.get("bb", False):
        studies.append({"id": "BB@tv-basicstudies"})
    return studies


def _render_tradingview_advanced_chart(
    exchange: str,
    ticker: str,
    height: int = 500,
    interval: str = "D",
    studies: List[Dict[str, Any]] | None = None,
) -> None:
    """
    Renders the official live interactive TradingView Advanced Chart Widget (`s3.tradingview.com/tv.js`)
    with Daily/Weekly interval, Drawing Toolbar enabled, Volume, and user-selected MAs/indicators.
    """
    tv_symbol = f"{exchange}:{ticker}"
    widget_config = {
        "autosize": True,
        "symbol": tv_symbol,
        "interval": interval,
        "timezone": "Etc/UTC",
        "theme": "dark",
        "style": "1",
        "locale": "en",
        "enable_publishing": False,
        "allow_symbol_change": True,
        "hide_side_toolbar": False,
        "withdateranges": True,
        "details": False,
        "hotlist": False,
        "calendar": False,
        "studies": studies if studies is not None else list(DEFAULT_TV_STUDIES),
        "container_id": "tv_advanced_chart_container",
    }

    html_code = f"""
    <div class="tradingview-widget-container" style="height:{height}px;width:100%;">
      <div id="tv_advanced_chart_container" style="height:{height - 10}px;width:100%;"></div>
      <script type="text/javascript" src="https://s3.tradingview.com/tv.js"></script>
      <script type="text/javascript">
      new TradingView.widget({json.dumps(widget_config)});
      </script>
    </div>
    """
    components.html(html_code, height=height)


def render_tradingview_chart_wall(
    df_view: pd.DataFrame,
    cols_per_row: int = 2,
    chart_height: int = 360,
    interval: str = "D",
    study_flags: Dict[str, bool] | None = None,
    as_of_date: str = "",
) -> None:
    """
    Renders ALL stocks in `df_view` together in a single 2- or 3-column TradingView Chart Wall.
    Uses a single `s3.tradingview.com/tv.js` load + IntersectionObserver lazy-loading + staggered
    initialization queue so even 30-50+ stocks on the page render smoothly without freezing the browser.
    """
    if df_view is None or df_view.empty:
        return

    cols_per_row = 3 if int(cols_per_row) >= 3 else 2
    chart_height = max(280, min(520, int(chart_height)))
    active_layout_id = st.session_state.get("tv_layout_id", "")
    has_custom_layout = bool(extract_tv_layout_id(active_layout_id))
    open_btn_text = "BKCHO ↗" if has_custom_layout else "TV ↗"
    studies = _build_selected_studies(study_flags)

    total_stocks = len(df_view)
    num_rows = math.ceil(total_stocks / cols_per_row)
    card_total_h = chart_height + 64
    gap_px = 12
    header_bar_h = 38

    # Exact fit when <= 3 rows; clean scrollable viewport with guaranteed IntersectionObserver when > 3 rows
    natural_h = header_bar_h + (num_rows * card_total_h) + max(0, num_rows - 1) * gap_px + 20
    iframe_h = min(1060, max(440, natural_h))
    scroller_h = iframe_h - header_bar_h - 8

    chart_items: List[Dict[str, Any]] = []
    cards_html_parts: List[str] = []

    for idx, (_, row) in enumerate(df_view.iterrows()):
        ticker = str(row.get("ticker", "")).strip()
        exch = str(row.get("exchange", "NASDAQ") or "NASDAQ").strip()
        tv_sym = f"{exch}:{ticker}"
        tv_url = build_tv_chart_url(exch, ticker, active_layout_id)

        close_px = float(row.get("close", 0.0) or 0.0)
        pivot_px = float(row.get("pivot_price", 0.0) or 0.0)
        vcp_sc = float(row.get("vcp_score", 0.0) or 0.0)
        rs_val = int(row.get("rs_percentile", 0) or 0)
        tight_pct = float(row.get("last_contraction_pct", 0.0) or 0.0)
        status = str(row.get("action_status", "BUILDING") or "BUILDING")

        if status == "TRIGGERED":
            st_bg, st_fg, st_txt = "rgba(16,185,129,0.22)", "#34d399", "🚀 TRIGGERED"
        elif status == "BUY_ZONE":
            st_bg, st_fg, st_txt = "rgba(56,189,248,0.22)", "#38bdf8", "⚡ BUY ZONE"
        elif status == "ON_DECK":
            st_bg, st_fg, st_txt = "rgba(245,158,11,0.22)", "#fbbf24", "⏳ ON DECK"
        elif status == "EXTENDED":
            st_bg, st_fg, st_txt = "rgba(239,68,68,0.20)", "#f87171", "🛑 EXTENDED"
        else:
            st_bg, st_fg, st_txt = "rgba(148,163,184,0.18)", "#cbd5e1", "〰 BUILDING"

        container_id = f"tv_wall_slot_{idx}"
        chart_items.append({"idx": idx, "container_id": container_id, "symbol": tv_sym})

        safe_ticker = html.escape(ticker)
        safe_exch = html.escape(exch)
        safe_url = html.escape(tv_url, quote=True)
        safe_btn = html.escape(open_btn_text)

        cards_html_parts.append(
            f"""
            <div class="tv-wall-card" data-idx="{idx}">
              <div class="tv-card-hdr">
                <div class="tv-card-left">
                  <span class="tv-rank">#{idx + 1}</span>
                  <span class="tv-sym">{safe_ticker}</span>
                  <span class="tv-exch">{safe_exch}</span>
                  <span class="tv-status" style="background:{st_bg};color:{st_fg};">{st_txt}</span>
                </div>
                <div class="tv-card-right">
                  <span class="tv-metric">${close_px:.2f}</span>
                  <span class="tv-metric">Piv ${pivot_px:.2f}</span>
                  <span class="tv-metric">RS {rs_val}</span>
                  <span class="tv-metric">VCP {vcp_sc:.0f} ({tight_pct:.1f}%)</span>
                  <a class="tv-open-link" href="{safe_url}" target="_blank" rel="noopener noreferrer">{safe_btn}</a>
                </div>
              </div>
              <div class="tv-chart-slot" id="{container_id}" data-idx="{idx}" style="height:{chart_height}px;">
                <div class="tv-placeholder">⏳ 載入 TradingView 圖表：{safe_exch}:{safe_ticker} ...</div>
              </div>
            </div>
            """
        )

    date_tag = f"（{html.escape(as_of_date)}）" if as_of_date else ""
    cards_joined = "\n".join(cards_html_parts)

    html_doc = f"""
    <!DOCTYPE html>
    <html>
    <head>
    <meta charset="utf-8" />
    <style>
      * {{ box-sizing: border-box; margin: 0; padding: 0; }}
      body {{
        background: transparent;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
        color: #e2e8f0;
        overflow: hidden;
      }}
      .wall-topbar {{
        display: flex;
        justify-content: space-between;
        align-items: center;
        padding: 6px 10px;
        margin-bottom: 6px;
        background: rgba(15, 23, 42, 0.88);
        border: 1px solid rgba(56, 189, 248, 0.28);
        border-radius: 8px;
        font-size: 12.5px;
      }}
      .wall-count-badge {{
        font-weight: 700;
        color: #38bdf8;
      }}
      .wall-load-status {{
        color: #94a3b8;
        font-size: 12px;
      }}
      #tv-wall-scroller {{
        height: {scroller_h}px;
        overflow-y: auto;
        padding-right: 4px;
      }}
      #tv-wall-scroller::-webkit-scrollbar {{
        width: 8px;
      }}
      #tv-wall-scroller::-webkit-scrollbar-thumb {{
        background: rgba(148, 163, 184, 0.35);
        border-radius: 4px;
      }}
      .tv-wall-grid {{
        display: grid;
        grid-template-columns: repeat({cols_per_row}, minmax(0, 1fr));
        gap: {gap_px}px;
      }}
      .tv-wall-card {{
        background: #0f172a;
        border: 1px solid rgba(148, 163, 184, 0.24);
        border-radius: 10px;
        overflow: hidden;
        display: flex;
        flex-direction: column;
      }}
      .tv-wall-card:hover {{
        border-color: rgba(56, 189, 248, 0.6);
      }}
      .tv-card-hdr {{
        display: flex;
        flex-wrap: wrap;
        justify-content: space-between;
        align-items: center;
        gap: 4px 8px;
        padding: 7px 10px;
        background: rgba(30, 41, 59, 0.92);
        border-bottom: 1px solid rgba(148, 163, 184, 0.16);
        min-height: 44px;
      }}
      .tv-card-left, .tv-card-right {{
        display: flex;
        align-items: center;
        flex-wrap: wrap;
        gap: 6px;
      }}
      .tv-rank {{
        font-size: 11px;
        color: #94a3b8;
        font-weight: 700;
      }}
      .tv-sym {{
        font-size: 14px;
        font-weight: 800;
        color: #f8fafc;
        letter-spacing: 0.3px;
      }}
      .tv-exch {{
        font-size: 10.5px;
        color: #94a3b8;
      }}
      .tv-status {{
        font-size: 10.5px;
        font-weight: 700;
        padding: 2px 6px;
        border-radius: 5px;
      }}
      .tv-metric {{
        font-size: 11px;
        color: #cbd5e1;
        background: rgba(15, 23, 42, 0.72);
        padding: 2px 6px;
        border-radius: 4px;
        border: 1px solid rgba(148, 163, 184, 0.14);
      }}
      .tv-open-link {{
        font-size: 11px;
        font-weight: 700;
        color: #38bdf8;
        text-decoration: none;
        background: rgba(56, 189, 248, 0.14);
        border: 1px solid rgba(56, 189, 248, 0.42);
        padding: 2px 7px;
        border-radius: 5px;
        transition: all 0.15s ease;
      }}
      .tv-open-link:hover {{
        background: rgba(56, 189, 248, 0.28);
        color: #ffffff;
      }}
      .tv-chart-slot {{
        width: 100%;
        background: #131722;
        position: relative;
      }}
      .tv-placeholder {{
        height: 100%;
        display: flex;
        align-items: center;
        justify-content: center;
        color: #64748b;
        font-size: 12px;
      }}
    </style>
    </head>
    <body>
      <div class="wall-topbar">
        <div class="wall-count-badge">
          📊 當日{date_tag}本頁共 <strong>{total_stocks}</strong> 檔候選股 · 每排 {cols_per_row} 張 · 同頁顯示全部 {total_stocks} 張 TradingView 圖表
        </div>
        <div class="wall-load-status" id="wall-load-status">
          已載入 0 / {total_stocks} 張（往下滾動即時自動載入）
        </div>
      </div>
      <div id="tv-wall-scroller">
        <div class="tv-wall-grid">
          {cards_joined}
        </div>
      </div>

      <script type="text/javascript" src="https://s3.tradingview.com/tv.js"></script>
      <script type="text/javascript">
      (function() {{
        const items = {json.dumps(chart_items)};
        const studies = {json.dumps(studies)};
        const interval = {json.dumps(interval)};
        const total = items.length;
        const statusEl = document.getElementById("wall-load-status");
        const scroller = document.getElementById("tv-wall-scroller");

        const loadedSet = new Set();
        const queuedSet = new Set();
        const queue = [];
        let draining = false;

        function updateStatus() {{
          if (!statusEl) return;
          if (loadedSet.size >= total) {{
            statusEl.textContent = "✅ 本頁全部 " + total + " / " + total + " 張 TradingView 圖表已載入完成";
            statusEl.style.color = "#34d399";
          }} else {{
            statusEl.textContent = "⚡ 已載入 " + loadedSet.size + " / " + total + " 張（往下滾動自動載入其餘圖表）";
          }}
        }}

        function mountOne(item) {{
          if (loadedSet.has(item.idx)) return;
          const el = document.getElementById(item.container_id);
          if (!el) return;
          el.innerHTML = "";
          loadedSet.add(item.idx);
          try {{
            new TradingView.widget({{
              "autosize": true,
              "symbol": item.symbol,
              "interval": interval,
              "timezone": "Etc/UTC",
              "theme": "dark",
              "style": "1",
              "locale": "en",
              "enable_publishing": false,
              "allow_symbol_change": false,
              "hide_side_toolbar": true,
              "hide_top_toolbar": false,
              "withdateranges": false,
              "details": false,
              "hotlist": false,
              "calendar": false,
              "studies": studies,
              "container_id": item.container_id
            }});
          }} catch (err) {{
            el.innerHTML = '<div class="tv-placeholder">⚠️ 圖表載入失敗，請點右上角連結開啟</div>';
          }}
          updateStatus();
        }}

        function drainQueue() {{
          if (draining) return;
          draining = true;
          function step() {{
            if (queue.length === 0) {{
              draining = false;
              return;
            }}
            const nextItem = queue.shift();
            mountOne(nextItem);
            setTimeout(step, 110);
          }}
          step();
        }}

        function enqueue(idx) {{
          if (loadedSet.has(idx) || queuedSet.has(idx)) return;
          const item = items[idx];
          if (!item) return;
          queuedSet.add(idx);
          queue.push(item);
          drainQueue();
        }}

        function checkVisibleSlots() {{
          if (!scroller || scroller.clientWidth === 0 || scroller.clientHeight === 0) {{
            return false;
          }}
          const sRect = scroller.getBoundingClientRect();
          const lookahead = 460;
          const slots = document.querySelectorAll(".tv-chart-slot");
          slots.forEach(function(slot) {{
            const idx = parseInt(slot.getAttribute("data-idx"), 10);
            if (isNaN(idx) || loadedSet.has(idx) || queuedSet.has(idx)) return;
            const r = slot.getBoundingClientRect();
            if (r.bottom >= sRect.top - 120 && r.top <= sRect.bottom + lookahead) {{
              enqueue(idx);
            }}
          }});
          return true;
        }}

        function startObserver() {{
          if (typeof TradingView === "undefined") {{
            setTimeout(startObserver, 150);
            return;
          }}

          // Scroll listener guarantees newly visible rows always load smoothly
          if (scroller) {{
            scroller.addEventListener("scroll", checkVisibleSlots, {{ passive: true }});
          }}

          // ResizeObserver triggers immediately when user switches from another Streamlit tab to Layer 4
          if ("ResizeObserver" in window && scroller) {{
            const ro = new ResizeObserver(function() {{
              checkVisibleSlots();
            }});
            ro.observe(scroller);
          }}

          if ("IntersectionObserver" in window && scroller) {{
            const obs = new IntersectionObserver(
              function(entries) {{
                entries.forEach(function(entry) {{
                  if (entry.isIntersecting && scroller.clientWidth > 0) {{
                    const idx = parseInt(entry.target.getAttribute("data-idx"), 10);
                    if (!isNaN(idx)) {{
                      enqueue(idx);
                      obs.unobserve(entry.target);
                    }}
                  }}
                }});
              }},
              {{ root: scroller, rootMargin: "420px 0px", threshold: 0.01 }}
            );
            document.querySelectorAll(".tv-chart-slot").forEach(function(slot) {{
              obs.observe(slot);
            }});
          }}

          // Initial visibility check (works immediately if Layer 4 is active, or waits for ResizeObserver)
          checkVisibleSlots();
        }}

        startObserver();
      }})();
      </script>
    </body>
    </html>
    """
    components.html(html_doc, height=iframe_h, scrolling=False)


def _inject_keyboard_row_navigation() -> None:
    """
    Binds global keyboard shortcuts on the parent Streamlit document:
    - PageUp   -> Clicks the '◀ Prev' button (moves highlight & chart up 1 row)
    - PageDown -> Clicks the 'Next ▶' button (moves highlight & chart down 1 row)
    - Spacebar -> Clicks the 'Next ▶' button (unless typing inside an input/textarea)
    """
    js_code = """
    <script>
    (function() {
        const parentDoc = window.parent.document;
        if (parentDoc.__usStockKeyNavBound) return;
        parentDoc.__usStockKeyNavBound = true;

        parentDoc.addEventListener('keydown', function(e) {
            const tag = (e.target && e.target.tagName) ? e.target.tagName.toUpperCase() : '';
            const isEditable = (
                tag === 'INPUT' ||
                tag === 'TEXTAREA' ||
                tag === 'SELECT' ||
                (e.target && e.target.isContentEditable)
            );
            if (isEditable) return;

            if (e.key === 'PageDown' || e.code === 'Space' || e.key === ' ') {
                const buttons = Array.from(parentDoc.querySelectorAll('button'));
                const nextBtn = buttons.find(b => b.innerText && b.innerText.includes('Next ▶'));
                if (nextBtn && !nextBtn.disabled) {
                    e.preventDefault();
                    e.stopPropagation();
                    nextBtn.click();
                }
            } else if (e.key === 'PageUp') {
                const buttons = Array.from(parentDoc.querySelectorAll('button'));
                const prevBtn = buttons.find(b => b.innerText && b.innerText.includes('◀ Prev'));
                if (prevBtn && !prevBtn.disabled) {
                    e.preventDefault();
                    e.stopPropagation();
                    prevBtn.click();
                }
            }
        }, true);
    })();
    </script>
    """
    components.html(js_code, height=0, width=0)


def render_tradingview_cockpit(
    df_view: pd.DataFrame,
    interval: str = "D",
    study_flags: Dict[str, bool] | None = None,
    key_prefix: str = "l3",
    state_idx_key: str = "active_row_idx",
) -> None:
    """Renders the active stock navigation header, keyboard shortcuts, and embedded TradingView widget."""
    if df_view is None or df_view.empty:
        return

    active_idx = int(st.session_state.get(state_idx_key, 0))
    active_idx = max(0, min(active_idx, len(df_view) - 1))
    active_layout_id = st.session_state.get("tv_layout_id", "")

    inspected_row = df_view.iloc[active_idx]
    sel_ticker = str(inspected_row["ticker"])
    sel_name = str(inspected_row.get("company_name", ""))
    sel_exch = str(inspected_row.get("exchange", "NASDAQ"))
    tv_link = build_tv_chart_url(sel_exch, sel_ticker, active_layout_id)

    pass_sum = inspected_row.get("pass_summary", "")
    diag_b = inspected_row.get("diagnostic_badge", "")
    vcp_b = inspected_row.get("vcp_badge", "")
    act_b = inspected_row.get("action_status_badge", "")
    risk_b = inspected_row.get("risk_badge", "")
    er_b = inspected_row.get("earnings_badge", "")
    er_display = er_b if er_b and er_b != "✅ Clear" else ""
    badges = [f"`{b}`" for b in [act_b, risk_b, er_display, pass_sum, diag_b, vcp_b] if b]
    badge_str = f"({' · '.join(badges)})" if badges else ""

    dr_hdr1, nav_prev_col, nav_next_col, news_col, dr_hdr2 = st.columns([2.5, 0.6, 0.8, 0.9, 1.15])
    with dr_hdr1:
        st.markdown(
            f"#### 📈 **[{active_idx + 1}/{len(df_view)}] {sel_exch}:{sel_ticker}** — {sel_name} {badge_str}"
        )
    with nav_prev_col:
        if st.button(
            "◀ Prev (PgUp)",
            key=f"{key_prefix}_prev_btn",
            disabled=(active_idx <= 0),
            use_container_width=True,
            help="Shortcut: Press PageUp key",
        ):
            st.session_state[state_idx_key] = max(0, active_idx - 1)
            st.rerun()
    with nav_next_col:
        if st.button(
            "Next ▶ (PgDn/Space)",
            key=f"{key_prefix}_next_btn",
            disabled=(active_idx >= len(df_view) - 1),
            use_container_width=True,
            help="Shortcut: Press PageDown or Spacebar",
        ):
            st.session_state[state_idx_key] = min(len(df_view) - 1, active_idx + 1)
            st.rerun()
    with news_col:
        with st.popover(f"📰 {sel_ticker} News", use_container_width=True):
            st.markdown(f"**📰 Latest Headlines & Catalyst Check ({sel_ticker})**")
            if st.button(f"🔍 Scan Live {sel_ticker} News", key=f"{key_prefix}_btn_news_{sel_ticker}", use_container_width=True):
                st.session_state[f"news_cache_{sel_ticker}"] = fetch_stock_news_catalyst(sel_ticker)
            nc = st.session_state.get(f"news_cache_{sel_ticker}")
            if nc:
                st.write(f"**Status:** {nc.get('summary_badge', '')}")
                for h_item in nc.get("headlines", []):
                    st.markdown(f"- {h_item['tag']} **{h_item['title']}** *({h_item['publisher']})*")
            else:
                st.caption("Click above to scan real-time Yahoo Finance headlines for earnings catalysts or CEO/governance risk alerts.")
    with dr_hdr2:
        btn_label = (
            f"📈 Open {sel_ticker} in BKCHO Chart ↗"
            if extract_tv_layout_id(active_layout_id)
            else f"📈 Open {sel_ticker} in TradingView ↗"
        )
        st.link_button(
            btn_label,
            url=tv_link,
            use_container_width=True,
        )

    _inject_keyboard_row_navigation()
    _render_tradingview_advanced_chart(
        sel_exch,
        sel_ticker,
        height=500,
        interval=interval,
        studies=_build_selected_studies(study_flags),
    )
