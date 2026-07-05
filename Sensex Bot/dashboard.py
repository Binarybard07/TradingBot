# =============================================================================
# SENSEX OPTIONS RESEARCH TERMINAL: APPLICATION RUNNER
# =============================================================================

import sys
import json
from pathlib import Path
from datetime import datetime

import dash
from dash import Output, Input, State, ClientsideFunction

import cache
import layout
import window_loader

# =============================================================================
# CONFIG & CACHE INIT
# =============================================================================

TARGET_DATE = "2026-06-04"
DEBUG_MODE  = False

# Initialize the cache once at module import
DATA_ROOT = Path(__file__).parent / "processed" / "canonical"
CANONICAL_FILE = DATA_ROOT / f"canonical_{TARGET_DATE}.parquet"

try:
    cache.initialize_cache(CANONICAL_FILE)
except Exception as e:
    print(f"[ERROR] Failed to initialize data cache: {e}")
    sys.exit(1)


# =============================================================================
# DASH BOOTSTRAP
# =============================================================================

app = dash.Dash(
    __name__,
    external_scripts=[
        "https://unpkg.com/lightweight-charts@4.1.1/dist/lightweight-charts.standalone.production.js"
    ]
)
app.title = f"SENSEX Research Terminal - {TARGET_DATE}"
app.layout = layout.get_layout()


# =============================================================================
# BACKEND CALLBACKS
# =============================================================================

WINDOW_SECS = {
    "30s": 30,
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "day": 22500  # Full trading session (09:15 to 15:30)
}

@app.callback(
    [
        Output("chart-data-store", "data"),
        Output("hover-lookup-store", "data"),
    ],
    [
        Input("requested-range-trigger", "value"),
        Input("price-metric-select", "value"),
        Input("window-size-select", "value")
    ]
)
def handle_data_request(requested_range_json, price_metric, window_size):
    """
    Python data provider. Computes appropriate ranges and returns structured
    data layers and hover snapshots back to the JS charting engine.
    """
    # 1. Determine target range bounds
    if not requested_range_json:
        # Default load window starting at 09:15:00
        start_dt = datetime.strptime(f"{TARGET_DATE} 09:15:00", "%Y-%m-%d %H:%M:%S")
        start_epoch = int(start_dt.timestamp())
        span = WINDOW_SECS.get(window_size, 900)
        end_epoch = start_epoch + span
    else:
        start_epoch, end_epoch = json.loads(requested_range_json)

    print(f"[Python] Slicing range [{start_epoch} - {end_epoch}] for metric: {price_metric}")

    # 2. Query data layers & hover map from window loader
    window_response, hover_lookup = window_loader.get_window_data(
        start_epoch, end_epoch, price_metric
    )

    # Format the payload to include config params for JS
    payload = window_response.to_dict()
    payload["price_metric"] = price_metric
    payload["window_span"] = WINDOW_SECS.get(window_size, 900)

    return payload, hover_lookup


@app.callback(
    Output("jump-timestamp-trigger", "value"),
    Input("jump-time-btn", "n_clicks"),
    State("jump-time-input", "value"),
    prevent_initial_call=True
)
def handle_jump_time(n_clicks, time_str):
    """Parses a user input timestamp (HH:MM:SS) and converts to Unix seconds."""
    if not n_clicks or not time_str:
        return ""
    
    try:
        dt = datetime.strptime(f"{TARGET_DATE} {time_str.strip()}", "%Y-%m-%d %H:%M:%S")
        return str(int(dt.timestamp()))
    except Exception as e:
        print(f"[Python] Failed to parse jump timestamp '{time_str}': {e}")
        return ""


# =============================================================================
# CLIENTSIDE BINDINGS (JS HOOKS)
# =============================================================================

# Mount charts on DOM creation
app.clientside_callback(
    ClientsideFunction(
        namespace="clientside",
        function_name="initCharts"
    ),
    Output("requested-range-trigger", "placeholder"),
    Input("index-chart-container", "id")
)

# Push new data layers to the charting engine
app.clientside_callback(
    ClientsideFunction(
        namespace="clientside",
        function_name="updateCharts"
    ),
    Output("reset-view-btn", "disabled"),
    Input("chart-data-store", "data")
)

# Load hover state snapshot mapping
app.clientside_callback(
    ClientsideFunction(
        namespace="clientside",
        function_name="updateHoverLookup"
    ),
    Output("requested-range-trigger", "disabled"),
    Input("hover-lookup-store", "data")
)

# Collapsible / Resizable UI callbacks registered in Javascript
app.clientside_callback(
    ClientsideFunction(
        namespace="clientside",
        function_name="initLayoutResizers"
    ),
    Output("jump-timestamp-trigger", "placeholder"),
    Input("collapse-left-sidebar", "id")
)

# Handle checklist visibility updates for data layers
app.clientside_callback(
    ClientsideFunction(
        namespace="clientside",
        function_name="updateLayerVisibility"
    ),
    Output("autoscale-btn", "disabled"),
    Input("data-layers-checklist", "value")
)

# Handle timescale jump actions
app.clientside_callback(
    ClientsideFunction(
        namespace="clientside",
        function_name="jumpToTime"
    ),
    Output("screenshot-btn", "disabled"),
    Input("jump-timestamp-trigger", "value")
)


# =============================================================================
# RUN SERVER
# =============================================================================

if __name__ == "__main__":
    app.run_server(host="0.0.0.0", port=8050, debug=DEBUG_MODE)
