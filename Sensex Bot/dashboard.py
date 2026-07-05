# =============================================================================
# SENSEX ATM OPTIONS RESEARCH TERMINAL (VERSION 2)
# =============================================================================
#
# A high-performance quantitative research terminal built with:
#   - Dash (Python host framework & Polars data provider)
#   - TradingView Lightweight Charts (pure JS rendering engine)
#   - Modular assets (charts.js, sync.js, hover.js)
#
# Core Design:
#   - Dynamic ATM Window: 6 active contracts mapped onto TV Lightweight lines.
#   - Structured DOM Hover snapshot panel rendered 100% client-side.
#   - Windowed Loading: Initially loads 09:15 – 09:30, pulls more data
#     asynchronously from Python via Polars as the user pans/zooms boundaries.
#
# =============================================================================

import sys
import json
from datetime import datetime, timedelta
from pathlib import Path
import polars as pl

import dash
from dash import dcc, html, Input, Output, State, ClientsideFunction


# =============================================================================
# CONFIG & PATHS
# =============================================================================

TARGET_DATE = "2026-06-04"
DEBUG_MODE  = False

DATA_ROOT = Path(__file__).parent / "processed" / "canonical"
CANONICAL_FILE = DATA_ROOT / f"canonical_{TARGET_DATE}.parquet"


# =============================================================================
# GLOBAL DATA ENGINE
# =============================================================================

def load_dataset():
    """Loads the canonical dataset once at startup and pre-sorts/processes columns."""
    if not CANONICAL_FILE.exists():
        print(f"[ERROR] Canonical dataset not found at: {CANONICAL_FILE}")
        print("Please run build_canonical.py first to generate the dataset.")
        sys.exit(1)

    print(f"Loading canonical dataset from {CANONICAL_FILE}...")
    df = pl.read_parquet(CANONICAL_FILE).sort("timestamp")

    # Add a cached Unix epoch column for fast O(1) integer queries & charting
    df = df.with_columns(
        pl.col("timestamp").dt.epoch("s").alias("time")
    )
    return df


# Load dataset globally in memory
df_global = load_dataset()


# =============================================================================
# DASH APPLICATION SETUP
# =============================================================================

app = dash.Dash(
    __name__,
    # Load TradingView Lightweight Charts library from CDN
    external_scripts=[
        "https://unpkg.com/lightweight-charts@4.1.1/dist/lightweight-charts.standalone.production.js"
    ]
)
app.title = f"SENSEX ATM Options Terminal - {TARGET_DATE}"

# Layout conforming to Version 2 requirements:
# Clean dark theme, index chart (320px), options chart (480px), side hover panel (20%)
app.layout = html.Div(
    style={
        "backgroundColor": "#111111",
        "color": "#e0e0e0",
        "fontFamily": "monospace",
        "minHeight": "100vh",
        "margin": "0",
        "padding": "0"
    },
    children=[
        # Hidden inputs and data stores for client-side JS communication
        dcc.Store(id="chart-data-store"),
        dcc.Store(id="hover-lookup-store"),
        dcc.Input(
            id="requested-range-trigger",
            type="text",
            style={"display": "none"},
            value=""
        ),
        
        # 1. Header Toolbar
        html.Div(
            style={
                "display": "flex",
                "justifyContent": "space-between",
                "alignItems": "center",
                "padding": "10px 20px",
                "backgroundColor": "#181818",
                "borderBottom": "1px solid #282828",
                "boxShadow": "0 2px 4px rgba(0,0,0,0.5)"
            },
            children=[
                html.H2(
                    f"SENSEX Options Research Terminal — {TARGET_DATE}",
                    style={"margin": "0", "fontSize": "16px", "fontWeight": "bold", "color": "#00ffd0"}
                ),
                html.Div(
                    style={"display": "flex", "gap": "15px", "alignItems": "center"},
                    children=[
                        # Static Date Dropdown
                        html.Div(
                            children=[
                                html.Label("Date", style={"fontSize": "10px", "color": "#666", "display": "block", "marginBottom": "2px"}),
                                dcc.Dropdown(
                                    id="date-select",
                                    options=[{"label": TARGET_DATE, "value": TARGET_DATE}],
                                    value=TARGET_DATE,
                                    disabled=True,
                                    clearable=False,
                                    style={"width": "110px", "backgroundColor": "#222", "border": "1px solid #333", "color": "#fff"}
                                )
                            ]
                        ),
                        # Price Source Selector
                        html.Div(
                            children=[
                                html.Label("Price Source", style={"fontSize": "10px", "color": "#666", "display": "block", "marginBottom": "2px"}),
                                dcc.Dropdown(
                                    id="price-metric-select",
                                    options=[
                                        {"label": "mid_close", "value": "mid_close"},
                                        {"label": "ltp_close", "value": "ltp_close"}
                                    ],
                                    value="mid_close",
                                    clearable=False,
                                    style={"width": "160px", "backgroundColor": "#222", "border": "1px solid #333", "color": "#fff"}
                                )
                            ]
                        ),
                        # Reset View Button
                        html.Button(
                            "Reset View",
                            id="reset-view-btn",
                            n_clicks=0,
                            style={
                                "marginTop": "14px",
                                "padding": "6px 12px",
                                "backgroundColor": "#222",
                                "border": "1px solid #333",
                                "color": "#e0e0e0",
                                "borderRadius": "3px",
                                "cursor": "pointer"
                            }
                        )
                    ]
                )
            ]
        ),
        
        # 2. Main Terminal Grid
        html.Div(
            style={
                "display": "flex",
                "flexDirection": "row",
                "padding": "12px",
                "gap": "12px",
                "height": "calc(100vh - 65px)",
                "boxSizing": "border-box"
            },
            children=[
                # Charting Workspace (Left 80% width)
                html.Div(
                    style={
                        "flex": "4",
                        "display": "flex",
                        "flexDirection": "column",
                        "gap": "12px"
                    },
                    children=[
                        # Index Chart container
                        html.Div(
                            id="index-chart-container",
                            style={
                                "flex": "1",
                                "backgroundColor": "#181818",
                                "borderRadius": "4px",
                                "border": "1px solid #282828",
                                "padding": "8px",
                                "position": "relative"
                            }
                        ),
                        # Options Chart container
                        html.Div(
                            id="options-chart-container",
                            style={
                                "flex": "1.5",
                                "backgroundColor": "#181818",
                                "borderRadius": "4px",
                                "border": "1px solid #282828",
                                "padding": "8px",
                                "position": "relative"
                            }
                        )
                    ]
                ),
                
                # Market Snapshot Panel (Right 20% width)
                html.Div(
                    style={
                        "flex": "1.1",
                        "backgroundColor": "#181818",
                        "borderRadius": "4px",
                        "border": "1px solid #282828",
                        "padding": "16px",
                        "display": "flex",
                        "flexDirection": "column",
                        "overflowY": "auto"
                    },
                    children=[
                        html.H4(
                            "Market Snapshot",
                            style={"margin": "0 0 12px 0", "fontSize": "13px", "borderBottom": "1px solid #282828", "paddingBottom": "6px", "color": "#00ffd0"}
                        ),
                        html.Div(id="hover-details-panel")
                    ]
                )
            ]
        )
    ]
)


# =============================================================================
# DATA WINDOW MANAGER (PYTHON BACKEND CALLBACK)
# =============================================================================

@app.callback(
    [
        Output("chart-data-store", "data"),
        Output("hover-lookup-store", "data"),
    ],
    [
        Input("requested-range-trigger", "value"),
        Input("price-metric-select", "value")
    ]
)
def update_data_window(requested_range_json, price_metric):
    """
    Python data provider. Extracts slices of the canonical dataset based on 
    requested boundaries and returns lightweight structures to the browser.
    """
    # 1. Parse or default the requested window range (visible window initially)
    if not requested_range_json:
        # Default to first 15 minutes (09:15:00 to 09:30:00) on TARGET_DATE
        # Convert naive datetime representation to matching epoch timestamp
        start_dt = datetime.strptime(f"{TARGET_DATE} 09:15:00", "%Y-%m-%d %H:%M:%S")
        end_dt   = datetime.strptime(f"{TARGET_DATE} 09:30:00", "%Y-%m-%d %H:%M:%S")
        start_epoch = int(start_dt.timestamp())
        end_epoch   = int(end_dt.timestamp())
    else:
        start_epoch, end_epoch = json.loads(requested_range_json)

    print(f"[Python] Fetching range: {start_epoch} to {end_epoch} for metric: {price_metric}")

    # Slice the global Polars DataFrame using integer comparisons
    df_slice = df_global.filter(
        (pl.col("time") >= start_epoch) & (pl.col("time") <= end_epoch)
    )

    # 2. Extract Index Time-Series (Only timestamp + index_ltp)
    idx_df = (
        df_slice.select("time", "index_ltp")
        .unique(subset=["time"])
        .filter(pl.col("index_ltp").is_not_null())
        .rename({"time": "time", "index_ltp": "value"})
    )
    index_payload = idx_df.to_dicts()

    # 3. Extract Options Time-Series (Only required fields)
    opt_df = (
        df_slice.select("time", price_metric, "distance_steps", "option_type")
        .filter(pl.col(price_metric).is_not_null())
        .rename({price_metric: "value"})
    )
    options_payload = opt_df.to_dicts()

    # 4. Extract Hover Snapshot Lookup
    # Group rows by timestamp (epoch seconds) to aggregate the 6 contracts
    grouped = df_slice.group_by("time", maintain_order=True).all()
    
    hover_payload = {}
    
    times = grouped["time"]
    timestamps = grouped["timestamp"]
    atm_snapshots = grouped["atm_snapshot"]
    index_ltps = grouped["index_ltp"]
    
    contract_symbols = grouped["contract_symbol"]
    strikes = grouped["strike"]
    option_types = grouped["option_type"]
    distance_steps = grouped["distance_steps"]
    expiries = grouped["expiry"]
    mid_opens = grouped["mid_open"]
    mid_highs = grouped["mid_high"]
    mid_lows = grouped["mid_low"]
    mid_closes = grouped["mid_close"]
    ltp_closes = grouped["ltp_close"]
    spread_avgs = grouped["spread_avg"]
    best_bids = grouped["best_bid"]
    best_asks = grouped["best_ask"]
    best_bid_qtys = grouped["best_bid_qty"]
    best_ask_qtys = grouped["best_ask_qty"]
    tick_counts = grouped["tick_count"]

    for i in range(len(grouped)):
        time_sec = times[i]
        ts_str = timestamps[i][0].strftime("%Y-%m-%d %H:%M:%S")

        # Get index values for this second (guaranteed identical across rows)
        atm_val = None
        ltp_val = None
        
        for v in atm_snapshots[i]:
            if v is not None:
                atm_val = v
                break
        for v in index_ltps[i]:
            if v is not None:
                ltp_val = v
                break

        contracts = []
        n_contracts = len(contract_symbols[i])
        for c in range(n_contracts):
            contracts.append({
                "contract_symbol": contract_symbols[i][c],
                "strike": strikes[i][c],
                "option_type": option_types[i][c],
                "distance_steps": distance_steps[i][c],
                "expiry": expiries[i][c],
                "mid_open": mid_opens[i][c],
                "mid_high": mid_highs[i][c],
                "mid_low": mid_lows[i][c],
                "mid_close": mid_closes[i][c],
                "ltp_close": ltp_closes[i][c],
                "spread_avg": spread_avgs[i][c],
                "best_bid": best_bids[i][c],
                "best_ask": best_asks[i][c],
                "best_bid_qty": best_bid_qtys[i][c],
                "best_ask_qty": best_ask_qtys[i][c],
                "tick_count": tick_counts[i][c]
            })

        hover_payload[time_sec] = {
            "timestamp_str": ts_str,
            "index_ltp": ltp_val,
            "atm_snapshot": atm_val,
            "contracts": contracts
        }

    chart_store_data = {
        "index": index_payload,
        "options": options_payload,
        "price_metric": price_metric,
        "loaded_range": [start_epoch, end_epoch]
    }

    return chart_store_data, hover_payload


# =============================================================================
# CLIENT-SIDE BINDINGS (JS BOOTSTRAP CALLBACKS)
# =============================================================================

# Hook page-load mounting to initialize TradingView widgets
app.clientside_callback(
    ClientsideFunction(
        namespace="clientside",
        function_name="initCharts"
    ),
    Output("requested-range-trigger", "placeholder"),  # Dummy output
    Input("index-chart-container", "id")
)

# Hook chart updates when the Store retrieves new data chunks
app.clientside_callback(
    ClientsideFunction(
        namespace="clientside",
        function_name="updateCharts"
    ),
    Output("reset-view-btn", "disabled"),  # Dummy output
    Input("chart-data-store", "data")
)

# Hook hover lookup dictionary updates to store values in browser memory
app.clientside_callback(
    ClientsideFunction(
        namespace="clientside",
        function_name="updateHoverLookup"
    ),
    Output("requested-range-trigger", "disabled"),  # Dummy output
    Input("hover-lookup-store", "data")
)


# =============================================================================
# MAIN RUNNER
# =============================================================================

if __name__ == "__main__":
    app.run_server(host="0.0.0.0", port=8050, debug=DEBUG_MODE)
