# =============================================================================
# SENSEX OPTIONS RESEARCH TERMINAL: LAYOUT CONFIGURATION
# =============================================================================

from dash import dcc, html

TARGET_DATE = "2026-06-04"

# Standard Toolbar styling configuration
TOOLBAR_STYLE = {
    "display": "flex",
    "justifyContent": "space-between",
    "alignItems": "center",
    "padding": "8px 16px",
    "backgroundColor": "#181818",
    "borderBottom": "1px solid #282828",
    "boxShadow": "0 2px 4px rgba(0,0,0,0.5)",
    "gap": "10px"
}

TOOLBAR_ELEMENTS_STYLE = {
    "display": "flex",
    "gap": "12px",
    "alignItems": "center"
}

BUTTON_STYLE = {
    "padding": "6px 12px",
    "backgroundColor": "#222",
    "border": "1px solid #333",
    "color": "#e0e0e0",
    "borderRadius": "3px",
    "cursor": "pointer",
    "fontFamily": "monospace",
    "fontSize": "11px"
}

# Left Sidebar Section Styles
SIDEBAR_HEADER_STYLE = {
    "fontSize": "11px",
    "fontWeight": "bold",
    "color": "#00ffd0",
    "borderBottom": "1px solid #282828",
    "paddingBottom": "4px",
    "marginTop": "16px",
    "marginBottom": "8px",
    "textTransform": "uppercase",
    "letterSpacing": "0.5px"
}

CHECKBOX_CONTAINER_STYLE = {
    "display": "flex",
    "flexDirection": "column",
    "gap": "6px",
    "fontSize": "11px",
    "fontFamily": "monospace"
}

def get_layout() -> html.Div:
    """Returns the main Dash container layout for the Quant Terminal."""
    return html.Div(
        style={
            "backgroundColor": "#111111",
            "color": "#e0e0e0",
            "fontFamily": "monospace",
            "minHeight": "100vh",
            "margin": "0",
            "padding": "0",
            "display": "flex",
            "flexDirection": "column",
            "overflow": "hidden"
        },
        children=[
            # Data Stores & Hidden Trigger Inputs
            dcc.Store(id="chart-data-store"),
            dcc.Store(id="hover-lookup-store"),
            dcc.Input(id="requested-range-trigger", type="text", style={"display": "none"}, value=""),
            dcc.Input(id="jump-timestamp-trigger", type="text", style={"display": "none"}, value=""),

            # 1. TOP TOOLBAR
            html.Div(
                style=TOOLBAR_STYLE,
                children=[
                    # Title
                    html.H2(
                        f"SENSEX Options Research Terminal — {TARGET_DATE}",
                        style={"margin": "0", "fontSize": "14px", "fontWeight": "bold", "color": "#00ffd0"}
                    ),
                    
                    # Toolbar Controls
                    html.Div(
                        style=TOOLBAR_ELEMENTS_STYLE,
                        children=[
                            # Price Source Selector
                            html.Div([
                                html.Label("Metric", style={"fontSize": "9px", "color": "#666", "display": "block", "marginBottom": "2px"}),
                                dcc.Dropdown(
                                    id="price-metric-select",
                                    options=[
                                        {"label": "mid_close", "value": "mid_close"},
                                        {"label": "ltp_close", "value": "ltp_close"},
                                        {"label": "best_bid", "value": "best_bid"},
                                        {"label": "best_ask", "value": "best_ask"},
                                        {"label": "spread_avg", "value": "spread_avg"},
                                        {"label": "tick_count", "value": "tick_count"}
                                    ],
                                    value="mid_close",
                                    clearable=False,
                                    style={"width": "120px", "backgroundColor": "#222", "border": "1px solid #333", "color": "#fff"}
                                )
                            ]),
                            # Window Size Selector
                            html.Div([
                                html.Label("Window Size", style={"fontSize": "9px", "color": "#666", "display": "block", "marginBottom": "2px"}),
                                dcc.Dropdown(
                                    id="window-size-select",
                                    options=[
                                        {"label": "30 sec", "value": "30s"},
                                        {"label": "1 min", "value": "1m"},
                                        {"label": "5 min", "value": "5m"},
                                        {"label": "15 min", "value": "15m"},
                                        {"label": "30 min", "value": "30m"},
                                        {"label": "1 hour", "value": "1h"},
                                        {"label": "Whole Day", "value": "day"}
                                    ],
                                    value="15m",
                                    clearable=False,
                                    style={"width": "110px", "backgroundColor": "#222", "border": "1px solid #333", "color": "#fff"}
                                )
                            ]),
                            # Action Buttons
                            html.Button("Reset View", id="reset-view-btn", n_clicks=0, style=BUTTON_STYLE),
                            html.Button("Auto Scale", id="autoscale-btn", n_clicks=0, style=BUTTON_STYLE),
                            html.Button("Fit Content", id="fit-content-btn", n_clicks=0, style=BUTTON_STYLE),
                            html.Button("Screenshot", id="screenshot-btn", n_clicks=0, style=BUTTON_STYLE),
                            
                            # Divider
                            html.Div(style={"width": "1px", "height": "24px", "backgroundColor": "#333", "margin": "0 8px"}),
                            
                            # Placeholder Replay Controls
                            html.Div(
                                style={"display": "flex", "alignItems": "center", "gap": "6px"},
                                children=[
                                    html.Button("<<", id="replay-rewind", n_clicks=0, style=BUTTON_STYLE),
                                    html.Button("<", id="replay-prev", n_clicks=0, style=BUTTON_STYLE),
                                    html.Button("▶", id="replay-play", n_clicks=0, style={**BUTTON_STYLE, "color": "#00ff66"}),
                                    html.Button("||", id="replay-pause", n_clicks=0, style=BUTTON_STYLE),
                                    html.Button(">", id="replay-next", n_clicks=0, style=BUTTON_STYLE),
                                    html.Button(">>", id="replay-ff", n_clicks=0, style=BUTTON_STYLE)
                                ]
                            )
                        ]
                    )
                ]
            ),
            
            # 2. MAIN TERMINAL WORKSPACE
            html.Div(
                id="main-workspace-container",
                style={
                    "display": "flex",
                    "flexDirection": "row",
                    "flex": "1",
                    "height": "calc(100vh - 55px)",
                    "boxSizing": "border-box",
                    "position": "relative",
                    "overflow": "hidden"
                },
                children=[
                    # A. LEFT SIDEBAR: Layers, Overlays, and Event Research
                    html.Div(
                        id="left-sidebar-panel",
                        style={
                            "width": "220px",
                            "minWidth": "220px",
                            "backgroundColor": "#181818",
                            "borderRight": "1px solid #282828",
                            "padding": "12px",
                            "overflowY": "auto",
                            "display": "flex",
                            "flexDirection": "column",
                            "transition": "all 0.2s ease"
                        },
                        children=[
                            # Sidebar Collapse Handle
                            html.Button(
                                "◀ COLLAPSE",
                                id="collapse-left-sidebar",
                                style={
                                    "padding": "4px",
                                    "backgroundColor": "#222",
                                    "border": "1px solid #333",
                                    "color": "#888",
                                    "cursor": "pointer",
                                    "fontSize": "9px",
                                    "marginBottom": "10px"
                                }
                            ),

                            # DATA LAYERS CONFIGURATION
                            html.Div("Data Layers", style=SIDEBAR_HEADER_STYLE),
                            html.Div(
                                style=CHECKBOX_CONTAINER_STYLE,
                                children=[
                                    dcc.Checklist(
                                        id="data-layers-checklist",
                                        options=[
                                            {"label": " Index LTP", "value": "index"},
                                            {"label": " ATM CE", "value": "0_CE"},
                                            {"label": " ATM PE", "value": "0_PE"},
                                            {"label": " ATM-100 CE", "value": "-1_CE"},
                                            {"label": " ATM-100 PE", "value": "-1_PE"},
                                            {"label": " ATM+100 CE", "value": "1_CE"},
                                            {"label": " ATM+100 PE", "value": "1_PE"},
                                            {"label": " ATM-200 CE", "value": "-2_CE"},
                                            {"label": " ATM-200 PE", "value": "-2_PE"},
                                            {"label": " ATM+200 CE", "value": "2_CE"},
                                            {"label": " ATM+200 PE", "value": "2_PE"},
                                            {"label": " ATM-300 CE", "value": "-3_CE"},
                                            {"label": " ATM-300 PE", "value": "-3_PE"},
                                        ],
                                        value=["index", "0_CE", "0_PE", "-1_CE", "-1_PE", "1_CE", "1_PE"],
                                        style={"lineHeight": "1.8", "color": "#ccc"}
                                    )
                                ]
                            ),

                            # ACTIVE INDICATORS & OVERLAYS (Extensibility Reserved)
                            html.Div("Indicators & Overlays", style=SIDEBAR_HEADER_STYLE),
                            html.Div(
                                style=CHECKBOX_CONTAINER_STYLE,
                                children=[
                                    dcc.Checklist(
                                        id="overlays-checklist",
                                        options=[
                                            {"label": " Rolling Mean", "value": "rolling_mean"},
                                            {"label": " Rolling Std", "value": "rolling_std"},
                                            {"label": " Bollinger Bands", "value": "bollinger_bands"},
                                            {"label": " Z-Score", "value": "zscore"},
                                            {"label": " Entry Signals", "value": "entry_signals"},
                                            {"label": " Exit Signals", "value": "exit_signals"},
                                            {"label": " Trade Regions", "value": "trade_regions"}
                                        ],
                                        value=[],
                                        style={"lineHeight": "1.8", "color": "#777"} # Greyed out (Placeholders)
                                    )
                                ]
                            ),

                            # RESEARCH MODULES (Extensibility Reserved)
                            html.Div("Research & Navigation", style=SIDEBAR_HEADER_STYLE),
                            html.Div(
                                style={"fontSize": "10px", "color": "#777", "lineHeight": "1.5"},
                                children=[
                                    html.Div("Events study placeholder"),
                                    html.Div("Signal explorer module"),
                                    html.Div("Backtest review dashboard"),
                                    
                                    # Jump to timestamp trigger
                                    html.Label("Jump to time (HH:MM:SS):", style={"display": "block", "marginTop": "8px", "color": "#888"}),
                                    dcc.Input(
                                        id="jump-time-input",
                                        type="text",
                                        placeholder="09:30:00",
                                        style={"width": "100%", "backgroundColor": "#222", "border": "1px solid #333", "color": "#fff", "padding": "4px", "fontSize": "11px", "fontFamily": "monospace"}
                                    ),
                                    html.Button("JUMP", id="jump-time-btn", style={**BUTTON_STYLE, "marginTop": "6px", "width": "100%"})
                                ]
                            )
                        ]
                    ),
                    
                    # B. CENTER COMPONENT: Chart Canvas Area
                    html.Div(
                        id="charts-canvas-panel",
                        style={
                            "flex": "1",
                            "display": "flex",
                            "flexDirection": "column",
                            "gap": "10px",
                            "padding": "12px",
                            "backgroundColor": "#111111",
                            "overflow": "hidden"
                        },
                        children=[
                            # Index Chart div
                            html.Div(
                                id="index-chart-container",
                                style={
                                    "flex": "1",
                                    "backgroundColor": "#181818",
                                    "borderRadius": "4px",
                                    "border": "1px solid #282828",
                                    "padding": "4px",
                                    "position": "relative"
                                }
                            ),
                            # Options Chart div
                            html.Div(
                                id="options-chart-container",
                                style={
                                    "flex": "1.5",
                                    "backgroundColor": "#181818",
                                    "borderRadius": "4px",
                                    "border": "1px solid #282828",
                                    "padding": "4px",
                                    "position": "relative"
                                }
                            )
                        ]
                    ),
                    
                    # C. RIGHT SIDEBAR: Collapsible Hover Snapshot Table
                    html.Div(
                        id="right-sidebar-panel",
                        style={
                            "width": "280px",
                            "minWidth": "280px",
                            "backgroundColor": "#181818",
                            "borderLeft": "1px solid #282828",
                            "padding": "12px",
                            "overflowY": "auto",
                            "display": "flex",
                            "flexDirection": "column",
                            "transition": "all 0.2s ease"
                        },
                        children=[
                            # Snapshot Collapse Handle
                            html.Button(
                                "COLLAPSE SNAPSHOT ▶",
                                id="collapse-right-sidebar",
                                style={
                                    "padding": "4px",
                                    "backgroundColor": "#222",
                                    "border": "1px solid #333",
                                    "color": "#888",
                                    "cursor": "pointer",
                                    "fontSize": "9px",
                                    "marginBottom": "10px"
                                }
                            ),
                            html.Div(id="hover-details-panel")
                        ]
                    )
                ]
            )
        ]
    )
