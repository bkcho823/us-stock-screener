"""
Presentation Layer (`src/ui/`) — Modular Streamlit Components for the US Stock Screener.
"""

from src.ui.theme import apply_custom_theme
from src.ui.state_manager import (
    init_session_state,
    apply_preset_to_state,
    ensure_market_data_loaded,
)
from src.ui.top_header import render_top_header
from src.ui.pills.layer0_pills import render_layer0_pills
from src.ui.pills.layer1_pills import render_layer1_pills
from src.ui.pills.layer2_pills import render_layer2_pills
from src.ui.pills.layer3_pills import render_layer3_pills
from src.ui.pills.layer4_pills import render_layer4_pills
from src.ui.pills.layer5_pills import render_layer5_pills
from src.ui.bottleneck_strip import render_bottleneck_strip
from src.ui.watchlist_grid import (
    render_watchlist_grid,
    render_layer0_tab_results,
    render_layer1_tab_results,
    render_layer2_tab_results,
    render_layer3_tab_results_with_chart,
    render_layer4_tab_results,
    render_layer5_tab_results,
)
from src.ui.tradingview_cockpit import (
    render_tradingview_chart_wall,
    render_tradingview_cockpit,
)

__all__ = [
    "apply_custom_theme",
    "init_session_state",
    "apply_preset_to_state",
    "ensure_market_data_loaded",
    "render_top_header",
    "render_layer0_pills",
    "render_layer1_pills",
    "render_layer2_pills",
    "render_layer3_pills",
    "render_layer4_pills",
    "render_layer5_pills",
    "render_bottleneck_strip",
    "render_watchlist_grid",
    "render_layer0_tab_results",
    "render_layer1_tab_results",
    "render_layer2_tab_results",
    "render_layer3_tab_results_with_chart",
    "render_layer4_tab_results",
    "render_layer5_tab_results",
    "render_tradingview_chart_wall",
    "render_tradingview_cockpit",
]
