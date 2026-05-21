# =============================================================================
# SENSEX DATA ENGINE V1
# =============================================================================
#
# PURPOSE:
# --------
# Single-file lightweight realtime market data engine for:
#
# 1. Streaming live market data using OpenAlgo
# 2. Aggregating into 1-second candles
# 3. Storing research-ready data
# 4. Optional realtime visualization
# 5. Providing clean data for future strategy engine
#
# CURRENT SCOPE:
# --------------
# - NO trading
# - NO regime filtering
# - NO signals
# - NO ML
#
# ONLY:
# - data streaming
# - aggregation
# - storage
# - visualization
#
# =============================================================================

import os
import time
import logging
import threading
from datetime import datetime

import pandas as pd
import plotly.graph_objects as go

from dash import Dash, dcc, html
from dash.dependencies import Input, Output
from dotenv import load_dotenv
from openalgo import api

# =============================================================================
# CONFIG
# =============================================================================

load_dotenv()  # Load environment variables from .env file

API_KEY = os.getenv("OPENALGO_API_KEY")

HOST = os.getenv(
    "OPENALGO_HOST",
    "http://127.0.0.1:5000"
)

WS_URL = os.getenv(
    "OPENALGO_WS_URL",
    "ws://127.0.0.1:8765"
)

# =============================================================================
# SYMBOLS
# =============================================================================

INDEX_EXCHANGE = "BSE_INDEX"

OPTION_EXCHANGE = "BFO"

INDEX_SYMBOL = "SENSEX"

# -----------------------------------------------------------------------------
# FIX ATM INITIALLY
# -----------------------------------------------------------------------------

EXPIRY = "21MAY26"

ATM_STRIKE = 74900

CE_SYMBOL = f"SENSEX{EXPIRY}{ATM_STRIKE}CE"

PE_SYMBOL = f"SENSEX{EXPIRY}{ATM_STRIKE}PE"

# =============================================================================
# SETTINGS
# =============================================================================

ENABLE_CHARTS = True

MAX_ROWS = 5000

SAVE_INTERVAL_SECONDS = 60

CHART_WINDOW = 300

DATA_DIR = r"C:\Users\Jenish\Desktop\Trading Bot\Sensex Bot\data"

# =============================================================================
# CREATE DATA DIR
# =============================================================================

os.makedirs(DATA_DIR, exist_ok=True)

# =============================================================================
# MARKET DATA ENGINE
# =============================================================================


class MarketDataEngine:

    def __init__(self):

        # =====================================================================
        # OPENALGO CLIENT
        # =====================================================================

        self.client = api(
            api_key=API_KEY,
            host=HOST,
            ws_url=WS_URL
        )

        # =====================================================================
        # STREAM CONTROL
        # =====================================================================

        self.streaming_enabled = True

        self.stop_event = threading.Event()

        # =====================================================================
        # CURRENT SECOND
        # =====================================================================

        self.current_second = None

        # =====================================================================
        # TICK BUFFERS
        # =====================================================================

        self.index_ticks = []

        self.ce_ticks = []

        self.pe_ticks = []

        # =====================================================================
        # INDEX DATAFRAME
        # =====================================================================

        self.index_df = pd.DataFrame(columns=[

            "timestamp",

            "open",
            "high",
            "low",
            "close"
        ])

        # =====================================================================
        # OPTION DATAFRAME SCHEMA
        # =====================================================================

        option_columns = [

            "timestamp",

            "mid_open",
            "mid_high",
            "mid_low",
            "mid_close",

            "spread_avg",

            "best_bid",
            "best_ask",

            "best_bid_qty",
            "best_ask_qty",

            "ltp_close",

            "tick_count"
        ]

        self.ce_df = pd.DataFrame(columns=option_columns)

        self.pe_df = pd.DataFrame(columns=option_columns)

    # =========================================================================
    # STREAM CONTROL
    # =========================================================================

    def enable_streaming(self):

        self.streaming_enabled = True

        print("[INFO] Streaming ENABLED")

    def disable_streaming(self):

        self.streaming_enabled = False

        print("[INFO] Streaming DISABLED")

    # =========================================================================
    # START
    # =========================================================================

    def start(self):

        print("[INFO] Connecting websocket...")

        self.client.connect()

        # ==============================================================
        # INDEX SUBSCRIPTION
        # ==============================================================

        index_instruments = [

            {
                "exchange": INDEX_EXCHANGE,
                "symbol": INDEX_SYMBOL
            }
        ]

        self.client.subscribe_ltp(
            index_instruments,
            on_data_received=self.on_tick
        )

        print("[INFO] Index LTP subscribed")

        # ==============================================================
        # OPTION SUBSCRIPTION
        # ==============================================================

        option_instruments = [

            {
                "exchange": OPTION_EXCHANGE,
                "symbol": CE_SYMBOL
            },

            {
                "exchange": OPTION_EXCHANGE,
                "symbol": PE_SYMBOL
            }
        ]

        self.client.subscribe_depth(
            option_instruments,
            on_data_received=self.on_tick
        )

        print("[INFO] Option Depth subscribed")

        # ==============================================================
        # THREADS
        # ==============================================================

        threading.Thread(
            target=self.aggregation_loop,
            daemon=True
        ).start()

        threading.Thread(
            target=self.save_loop,
            daemon=True
        ).start()

        while not self.stop_event.is_set():

            time.sleep(1)
    # =========================================================================
    # TICK CALLBACK
    # =========================================================================

    def on_tick(self, message):

        if not self.streaming_enabled:
            return

        try:

            symbol = message.get("symbol")

            payload = message.get("data", {})

            timestamp = datetime.now()

            # =================================================================
            # INDEX
            # =================================================================

            if symbol == INDEX_SYMBOL:

                ltp = float(payload.get("ltp", 0))

                tick = {

                    "timestamp": timestamp,

                    "ltp": ltp
                }

                self.index_ticks.append(tick)

                return

            # =================================================================
            # OPTION CONTRACTS
            # =================================================================

            depth = payload.get("depth", {})

            bids = depth.get("buy", [])

            asks = depth.get("sell", [])

            if len(bids) == 0 or len(asks) == 0:
                return

            best_bid = float(bids[0]["price"])

            best_ask = float(asks[0]["price"])

            best_bid_qty = int(bids[0]["quantity"])

            best_ask_qty = int(asks[0]["quantity"])

            ltp = float(payload.get("ltp", 0))

            mid = (best_bid + best_ask) / 2

            spread = best_ask - best_bid

            tick = {

                "timestamp": timestamp,

                "mid": mid,

                "spread": spread,

                "best_bid": best_bid,
                "best_ask": best_ask,

                "best_bid_qty": best_bid_qty,
                "best_ask_qty": best_ask_qty,

                "ltp": ltp
            }

            # =================================================================
            # ROUTING
            # =================================================================

            if symbol == CE_SYMBOL:

                self.ce_ticks.append(tick)

            elif symbol == PE_SYMBOL:

                self.pe_ticks.append(tick)

        except Exception as e:

            print(f"[ERROR] Tick Processing: {e}")

    # =========================================================================
    # AGGREGATION LOOP
    # =========================================================================

    def aggregation_loop(self):

        while not self.stop_event.is_set():

            now = datetime.now().replace(microsecond=0)

            if self.current_second is None:

                self.current_second = now

            elif now > self.current_second:

                self.aggregate_all()

                self.current_second = now

            time.sleep(0.05)

    # =========================================================================
    # AGGREGATE ALL
    # =========================================================================

    def aggregate_all(self):

        self.aggregate_index()

        self.aggregate_option(
            self.ce_ticks,
            "ce_df",
            "CE"
        )

        self.aggregate_option(
            self.pe_ticks,
            "pe_df",
            "PE"
        )

    # =========================================================================
    # INDEX AGGREGATION
    # =========================================================================

    def aggregate_index(self):

        if len(self.index_ticks) == 0:
            return

        ticks = self.index_ticks.copy()

        self.index_ticks.clear()

        prices = [t["ltp"] for t in ticks]

        row = {

            "timestamp": self.current_second,

            "open": prices[0],

            "high": max(prices),

            "low": min(prices),

            "close": prices[-1]
        }

        self.index_df = pd.concat([

            self.index_df,

            pd.DataFrame([row])

        ], ignore_index=True)

        self.index_df = self.index_df.iloc[-MAX_ROWS:]

    # =========================================================================
    # OPTION AGGREGATION
    # =========================================================================

    def aggregate_option(
        self,
        tick_buffer,
        df_name,
        label
    ):

        if len(tick_buffer) == 0:
            return

        ticks = tick_buffer.copy()

        tick_buffer.clear()

        mids = [t["mid"] for t in ticks]

        spreads = [t["spread"] for t in ticks]

        row = {

            "timestamp": self.current_second,

            "mid_open": mids[0],

            "mid_high": max(mids),

            "mid_low": min(mids),

            "mid_close": mids[-1],

            "spread_avg": sum(spreads) / len(spreads),

            "best_bid": ticks[-1]["best_bid"],

            "best_ask": ticks[-1]["best_ask"],

            "best_bid_qty": ticks[-1]["best_bid_qty"],

            "best_ask_qty": ticks[-1]["best_ask_qty"],

            "ltp_close": ticks[-1]["ltp"],

            "tick_count": len(ticks)
        }

        current_df = getattr(self, df_name)

        current_df = pd.concat([

            current_df,

            pd.DataFrame([row])

        ], ignore_index=True)

        current_df = current_df.iloc[-MAX_ROWS:]

        setattr(self, df_name, current_df)

        print(
            f"[{label}] "
            f"Mid={row['mid_close']:.2f} | "
            f"Spread={row['spread_avg']:.2f} | "
            f"Ticks={row['tick_count']}"
        )

    # =========================================================================
    # SAVE LOOP
    # =========================================================================

    def save_loop(self):

        while not self.stop_event.is_set():

            try:

                self.save_data()

            except Exception as e:

                print(f"[SAVE ERROR] {e}")

            time.sleep(SAVE_INTERVAL_SECONDS)

    # =========================================================================
    # SAVE DATA
    # =========================================================================

    def save_data(self):

        today = datetime.now().strftime("%Y-%m-%d")

        base_path = os.path.join(
            DATA_DIR,
            today
        )

        os.makedirs(base_path, exist_ok=True)

        self.index_df.to_parquet(
            f"{base_path}/index.parquet",
            index=False
        )

        self.ce_df.to_parquet(
            f"{base_path}/ce.parquet",
            index=False
        )

        self.pe_df.to_parquet(
            f"{base_path}/pe.parquet",
            index=False
        )

        print("[INFO] Data Saved")

# =============================================================================
# DASHBOARD
# =============================================================================


class LiveDashboard:

    def __init__(self, engine):

        self.engine = engine

        self.app = Dash(__name__)

        self.app.layout = html.Div([

            html.H1(
                "Sensex Data Engine",
                style={
                    "textAlign": "center"
                }
            ),

            dcc.Interval(
                id="interval",
                interval=1000,
                n_intervals=0
            ),

            dcc.Graph(id="index-chart"),

            dcc.Graph(id="ce-chart"),

            dcc.Graph(id="pe-chart")

        ])

        self.register_callbacks()

    # =========================================================================
    # CALLBACKS
    # =========================================================================

    def register_callbacks(self):

        @self.app.callback(
            Output("index-chart", "figure"),
            Input("interval", "n_intervals")
        )
        def update_index(_):

            return self.create_index_chart()

        @self.app.callback(
            Output("ce-chart", "figure"),
            Input("interval", "n_intervals")
        )
        def update_ce(_):

            return self.create_option_chart(
                self.engine.ce_df,
                "ATM CE"
            )

        @self.app.callback(
            Output("pe-chart", "figure"),
            Input("interval", "n_intervals")
        )
        def update_pe(_):

            return self.create_option_chart(
                self.engine.pe_df,
                "ATM PE"
            )

    # =========================================================================
    # INDEX CHART
    # =========================================================================

    def create_index_chart(self):

        df = self.engine.index_df.tail(CHART_WINDOW)

        if df.empty:

            fig = go.Figure()

            fig.update_layout(
                template="plotly_dark",
                title="SENSEX INDEX (Waiting for data...)"
            )

            return fig

        df["timestamp"] = pd.to_datetime(df["timestamp"])

        fig = go.Figure(data=[

            go.Candlestick(

                x=df["timestamp"],

                open=df["open"],

                high=df["high"],

                low=df["low"],

                close=df["close"]
            )

        ])

        fig.update_layout(

            template="plotly_dark",

            title="SENSEX INDEX",

            xaxis_rangeslider_visible=False
        )

        fig.update_xaxes(

            tickformat="%H:%M:%S",

            nticks=10,

            tickangle=0,

            showgrid=True
        )

        return fig
    # =========================================================================
    # OPTION CHART
    # =========================================================================

    def create_option_chart(
        self,
        df,
        title
    ):

        df = df.tail(CHART_WINDOW).copy()

        if df.empty:

            fig = go.Figure()

            fig.update_layout(
                template="plotly_dark",
                title=f"{title} (Waiting for data...)"
            )

            return fig

        df["timestamp"] = pd.to_datetime(df["timestamp"])

        fig = go.Figure(data=[

            go.Candlestick(

                x=df["timestamp"],

                open=df["mid_open"],

                high=df["mid_high"],

                low=df["mid_low"],

                close=df["mid_close"]
            )

        ])

        fig.update_layout(

            template="plotly_dark",

            title=title,

            xaxis_rangeslider_visible=False,

            height=500
        )

        fig.update_xaxes(

            tickformat="%H:%M:%S",

            nticks=10,

            tickangle=0
        )

        return fig

    # =========================================================================
    # RUN
    # =========================================================================

    def run(self):

        self.app.run(
            host="127.0.0.1",
            port=8050,
            debug=False
        )

# =============================================================================
# MAIN
# =============================================================================

if __name__ == "__main__":

    log = logging.getLogger('werkzeug')
    log.setLevel(logging.ERROR)

    engine = MarketDataEngine()

    threading.Thread(
        target=engine.start,
        daemon=True
    ).start()

    if ENABLE_CHARTS:

        dashboard = LiveDashboard(engine)

        dashboard.run()

    else:

        while True:
            time.sleep(1)