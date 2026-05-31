# =============================================================================
# SENSEX ATM±1 DATA COLLECTOR
# =============================================================================
#
# Collects:
#   - Index 1-second LTP
#   - ATM-1 / ATM / ATM+1 CE
#   - ATM-1 / ATM / ATM+1 PE
#
# Stores:
#   data/YYYY-MM-DD/index.parquet
#   data/YYYY-MM-DD/options.parquet
#   data/YYYY-MM-DD/atm_switches.parquet
#
# No signals.
# No features.
# No strategy logic.
# Pure market-state collection.
# =============================================================================

import os
import sys
import time
import threading
import logging
from datetime import datetime
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from openalgo import api

# =============================================================================
# CONFIG
# =============================================================================

load_dotenv()

API_KEY = os.getenv("OPENALGO_API_KEY")

HOST = os.getenv(
    "OPENALGO_HOST",
    "http://127.0.0.1:5000"
)

WS_URL = os.getenv(
    "OPENALGO_WS_URL",
    "ws://127.0.0.1:8765"
)

INDEX_EXCHANGE = "BSE_INDEX"
OPTION_EXCHANGE = "BFO"

INDEX_SYMBOL = "SENSEX"
EXPIRY = "27MAY26"

BASE_DIR = Path("data")

MAX_ROWS_IN_MEMORY = 5000

# =============================================================================
# LOGGING
# =============================================================================

logger = logging.getLogger("DATA_COLLECTOR")
logger.setLevel(logging.INFO)

handler = logging.StreamHandler(sys.stdout)

formatter = logging.Formatter(
    "%(asctime)s | %(levelname)-8s | %(message)s",
    datefmt="%H:%M:%S"
)

handler.setFormatter(formatter)
logger.handlers.clear()
logger.addHandler(handler)
logger.propagate = False


# =============================================================================
# COLLECTOR
# =============================================================================

class SensexCollector:

    def __init__(self):

        self.client = api(
            api_key=API_KEY,
            host=HOST,
            ws_url=WS_URL
        )

        self.stop_event = threading.Event()
        self.lock = threading.Lock()

        self.current_second = None

        self.latest_index_price = None
        self.current_atm = None

        self.subscribed_symbols = set()

        self.option_tick_buffers = {}
        self.prev_mid_close = {}

        self.index_ticks = []
        self.prev_index_close = None

        self.index_buffer = []
        self.options_buffer = []
        self.atm_switch_buffer = []

        self.current_date = datetime.now().date()

        self._ensure_day_folder()

    # -------------------------------------------------------------------------

    def _ensure_day_folder(self):

        self.day_folder = BASE_DIR / str(self.current_date)
        self.day_folder.mkdir(parents=True, exist_ok=True)

        self.index_file = self.day_folder / "index.parquet"
        self.options_file = self.day_folder / "options.parquet"
        self.atm_file = self.day_folder / "atm_switches.parquet"

    # -------------------------------------------------------------------------

    def build_symbol(self, strike, option_type):

        return f"SENSEX{EXPIRY}{strike}{option_type}"

    # -------------------------------------------------------------------------

    def calculate_atm(self):

        if self.latest_index_price is None:
            return None

        new_atm = int(round(self.latest_index_price / 100)) * 100

        if self.current_atm is None:
            return new_atm

        if abs(self.latest_index_price - self.current_atm) < 50:
            return self.current_atm

        return new_atm

    # -------------------------------------------------------------------------

    def get_target_symbols(self, atm):

        strikes = [atm - 100, atm, atm + 100]

        symbols = {}

        for strike in strikes:
            symbols[self.build_symbol(strike, "CE")] = (strike, "CE", strike - atm)
            symbols[self.build_symbol(strike, "PE")] = (strike, "PE", strike - atm)

        return symbols

    # -------------------------------------------------------------------------

    def start(self):

        logger.info("Connecting...")

        self.client.connect()

        self.client.subscribe_ltp(
            [
                {
                    "exchange": INDEX_EXCHANGE,
                    "symbol": INDEX_SYMBOL
                }
            ],
            on_data_received=self.on_tick
        )

        threading.Thread(
            target=self.aggregation_loop,
            daemon=True
        ).start()

        logger.info("Collector started")

        while not self.stop_event.is_set():
            time.sleep(1)

    # -------------------------------------------------------------------------

    def on_tick(self, message):

        try:

            symbol = message.get("symbol")
            payload = message.get("data", {})

            exchange_ts = payload.get("timestamp")

            if exchange_ts is None:
                return

            ts = pd.to_datetime(exchange_ts)

            if ts.date() != self.current_date:
                self.flush_all()
                self.current_date = ts.date()
                self._ensure_day_folder()

            if symbol == INDEX_SYMBOL:

                ltp = float(payload.get("ltp", 0))

                self.latest_index_price = ltp

                self.index_ticks.append(
                    {
                        "timestamp": ts,
                        "ltp": ltp
                    }
                )

                return

            depth = payload.get("depth", {})

            bids = depth.get("buy", [])
            asks = depth.get("sell", [])

            if not bids or not asks:
                return

            best_bid = float(bids[0]["price"])
            best_ask = float(asks[0]["price"])

            tick = {
                "timestamp": ts,
                "mid": (best_bid + best_ask) / 2,
                "spread": best_ask - best_bid,
                "best_bid": best_bid,
                "best_ask": best_ask,
                "best_bid_qty": int(bids[0]["quantity"]),
                "best_ask_qty": int(asks[0]["quantity"]),
                "ltp": float(payload.get("ltp", 0))
            }

            self.option_tick_buffers.setdefault(symbol, []).append(tick)

        except Exception:
            logger.exception("Tick processing failed")

    # -------------------------------------------------------------------------

    def aggregation_loop(self):

        while not self.stop_event.is_set():

            now = datetime.now().replace(microsecond=0)

            if self.current_second is None:
                self.current_second = now

            elif now > self.current_second:

                self.update_subscriptions()
                self.aggregate_index()
                self.aggregate_options()

                self.current_second = now

            time.sleep(0.05)

    # -------------------------------------------------------------------------

    def update_subscriptions(self):

        atm = self.calculate_atm()

        if atm is None:
            return

        target_symbols = self.get_target_symbols(atm)

        if self.current_atm is None:

            self.current_atm = atm

            instruments = [
                {
                    "exchange": OPTION_EXCHANGE,
                    "symbol": s
                }
                for s in target_symbols.keys()
            ]

            self.client.subscribe_depth(
                instruments,
                on_data_received=self.on_tick
            )

            self.subscribed_symbols = set(target_symbols.keys())

            logger.info(f"Initial ATM = {atm}")
            return

        if atm == self.current_atm:
            return

        old_atm = self.current_atm

        old_symbols = self.subscribed_symbols
        new_symbols = set(target_symbols.keys())

        to_unsub = old_symbols - new_symbols
        to_sub = new_symbols - old_symbols

        if to_unsub:
            self.client.unsubscribe_depth(
                [
                    {
                        "exchange": OPTION_EXCHANGE,
                        "symbol": s
                    }
                    for s in to_unsub
                ]
            )

        if to_sub:
            self.client.subscribe_depth(
                [
                    {
                        "exchange": OPTION_EXCHANGE,
                        "symbol": s
                    }
                    for s in to_sub
                ],
                on_data_received=self.on_tick
            )

        self.atm_switch_buffer.append(
            {
                "timestamp": datetime.now(),
                "old_atm": old_atm,
                "new_atm": atm,
                "index_price": self.latest_index_price
            }
        )

        self.current_atm = atm
        self.subscribed_symbols = new_symbols

        logger.info(f"ATM SWITCH {old_atm} -> {atm}")

    # -------------------------------------------------------------------------

    def aggregate_index(self):

        if len(self.index_ticks) == 0:

            if self.prev_index_close is None:
                return

            close = self.prev_index_close

        else:

            close = self.index_ticks[-1]["ltp"]

            self.prev_index_close = close

            self.index_ticks.clear()

        self.index_buffer.append(
            {
                "timestamp": self.current_second,
                "index_ltp": close,
                "atm_strike": self.current_atm
            }
        )

        if len(self.index_buffer) >= MAX_ROWS_IN_MEMORY:
            self.flush_index()

    # -------------------------------------------------------------------------

    def aggregate_options(self):

        if self.current_atm is None:
            return

        targets = self.get_target_symbols(self.current_atm)

        for symbol, (strike, opt_type, distance) in targets.items():

            ticks = self.option_tick_buffers.get(symbol, [])

            prev_close = self.prev_mid_close.get(symbol)

            if len(ticks) == 0:

                if prev_close is None:
                    continue

                row = {
                    "timestamp": self.current_second,
                    "contract_symbol": symbol,
                    "strike": strike,
                    "option_type": opt_type,
                    "distance_from_atm": distance,
                    "mid_open": prev_close,
                    "mid_high": prev_close,
                    "mid_low": prev_close,
                    "mid_close": prev_close,
                    "spread_avg": 0,
                    "best_bid": prev_close,
                    "best_ask": prev_close,
                    "best_bid_qty": 0,
                    "best_ask_qty": 0,
                    "ltp_close": prev_close,
                    "tick_count": 0
                }

            else:

                mids = [x["mid"] for x in ticks]
                spreads = [x["spread"] for x in ticks]

                row = {
                    "timestamp": self.current_second,
                    "contract_symbol": symbol,
                    "strike": strike,
                    "option_type": opt_type,
                    "distance_from_atm": distance,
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

                self.prev_mid_close[symbol] = mids[-1]

                self.option_tick_buffers[symbol] = []

            self.options_buffer.append(row)

        if len(self.options_buffer) >= MAX_ROWS_IN_MEMORY:
            self.flush_options()

        if len(self.atm_switch_buffer) >= 100:
            self.flush_atm()

    # -------------------------------------------------------------------------

    def _append_parquet(self, file_path, rows):

        if not rows:
            return

        df_new = pd.DataFrame(rows)

        if file_path.exists():
            df_old = pd.read_parquet(file_path)
            df_new = pd.concat([df_old, df_new], ignore_index=True)

        df_new.to_parquet(file_path, index=False)

    # -------------------------------------------------------------------------

    def flush_index(self):

        self._append_parquet(self.index_file, self.index_buffer)
        self.index_buffer.clear()

    def flush_options(self):

        self._append_parquet(self.options_file, self.options_buffer)
        self.options_buffer.clear()

    def flush_atm(self):

        self._append_parquet(self.atm_file, self.atm_switch_buffer)
        self.atm_switch_buffer.clear()

    def flush_all(self):

        self.flush_index()
        self.flush_options()
        self.flush_atm()

    # -------------------------------------------------------------------------

    def shutdown(self):

        logger.warning("Shutting down...")

        self.stop_event.set()

        self.flush_all()

        try:
            self.client.unsubscribe_ltp(
                [
                    {
                        "exchange": INDEX_EXCHANGE,
                        "symbol": INDEX_SYMBOL
                    }
                ]
            )
        except Exception:
            pass

        try:
            if self.subscribed_symbols:

                self.client.unsubscribe_depth(
                    [
                        {
                            "exchange": OPTION_EXCHANGE,
                            "symbol": s
                        }
                        for s in self.subscribed_symbols
                    ]
                )
        except Exception:
            pass

        try:
            self.client.disconnect()
        except Exception:
            pass

        logger.info("Shutdown complete")


if __name__ == "__main__":

    collector = SensexCollector()

    try:

        collector.start()

    except KeyboardInterrupt:

        logger.warning("CTRL+C received")

    finally:

        collector.shutdown()
