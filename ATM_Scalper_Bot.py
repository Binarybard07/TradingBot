"""
===============================================================================
                ATM SCALPING OPTION BUYING BOT
                    OpenAlgo Python Strategy
===============================================================================
"""

import os
import kand
import time
import dotenv
import threading
import numpy as np
import pandas as pd
from openalgo import api
from collections import deque
from datetime import datetime, timedelta

dotenv.load_dotenv()

# ==============================================================================
# LOGGER
# ==============================================================================

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")  # DEBUG, INFO, WARN, ERROR, RISK, SIGNAL, ENTRY, EXIT

_LOG_LEVELS = {
    "DEBUG": 10,
    "INFO": 20,
    "SIGNAL": 25,
    "ENTRY": 25,
    "EXIT": 25,
    "RISK": 30,
    "WARN": 30,
    "ERROR": 40,
}

def log(level, msg):
    if _LOG_LEVELS.get(level, 20) < _LOG_LEVELS.get(LOG_LEVEL, 20):
        return
    print(f"[{datetime.now().strftime('%H:%M:%S')}] [{level}] {msg}")

# ==============================================================================
# CONFIG
# ==============================================================================

API_KEY = os.getenv("API_KEY")
API_HOST = os.getenv("API_HOST")
WS_URL = os.getenv("WS_URL")

STRATEGY = "ATM_SCALPING"

UNDERLYING = "NIFTY"
IDX_EXCH = "NSE_INDEX"
OPT_EXCH = "NFO"

LOT_SIZE = 65
QTY = LOT_SIZE * 3

STOPLOSS_POINTS = 5
TARGET_POINTS = 1

FAST_EMA_PERIOD = 5
SLOW_EMA_PERIOD = 15
RECENT_HIGH_LOOKBACK = 2      # number of completed 1m candles
HIGH_BUFFER_ATR_MULT = 0.5    # buffer = ATR * this multiplier
ATR_PERIOD = 14

MAX_ENTRY_WAIT = 30 # 30 seconds
MAX_TRADE_TIME = 600 # 10 minutes
MAX_LOSSES = 20000
TRADEBOOK_REFRESH_INTERVAL = 30 * 60 # 30 minutes
TRADE_COOLDOWN = 50 # 50 seconds cooldown between trades after an exit
MIN_ENTRY_PRICE = 20 # Minimum entry price to avoid illiquid options
LOSS_COOLDOWN = 10 * 60  # 10 minutes after a losing trade


# ==============================================================================
# BOT
# ==============================================================================

class ATMScalpingBot:

    def __init__(self):

        self.client = api(api_key=API_KEY, host=API_HOST, ws_url=WS_URL)

        # EMA state
        self.last_processed_minute = None
        self.fast_ema = None
        self.slow_ema = None
        self.cached_direction = None
        self.ema_initialized = False

        # ATR state
        self.atr_value = None
        self.prev_close = None
        self.atr_symbol = None
        self.atr_initialized = False
        self.recent_highs = deque(maxlen=RECENT_HIGH_LOOKBACK)

        # Position state
        self.position_live = False
        self.entry_filled = False
        self.exit_in_progress = False

        self.symbol = None
        self.entry_price = None
        self.stoploss_price = None
        self.target_price = None
        self.entry_time = None

        self.entry_order_id = None
        self.tp_order_id = None

        # Risk cache
        self.cached_loss_count = 0
        self.last_tradebook_check = None
        self.last_exit_time = None
        self.last_loss_time = None

        self.underlying_ltp = None
        self.stop_event = threading.Event()

        self.index_instrument = [{"exchange": IDX_EXCH, "symbol": UNDERLYING}]

        self.refresh_loss_cache(force=True)
        self.recover_open_position()
        self.initialize_ema()

        log("INFO", "Bot initialized")

    # ==========================================================================
    # UTILITIES
    # ==========================================================================

    def initialize_atr(self, symbol):
        """
        Bootstrap ATR for new symbol using kand.atr.
        Resets state if symbol changes.
        """

        try:
            # Reset if symbol changed
            if symbol != self.atr_symbol:
                self.atr_value = None
                self.prev_close = None
                self.recent_highs.clear()
                self.atr_initialized = False
                self.atr_symbol = symbol

            resp = self.client.history(
                symbol=symbol,
                exchange=OPT_EXCH,
                interval="1m",
                start_date=(datetime.now() - timedelta(minutes=50)).strftime("%Y-%m-%d"),
                end_date=datetime.now().strftime("%Y-%m-%d")
            )

            if not isinstance(resp, pd.DataFrame) or resp.empty:
                log("ERROR", f"ATR initialization failed for {symbol}: No historical data")
                return False

            df = pd.DataFrame(resp)

            if len(df) < ATR_PERIOD + 5:
                log("ERROR", f"ATR initialization failed for {symbol}: Not enough data")
                return False

            df = df.iloc[:-1]  # completed candles only

            high = df["high"].astype(float).to_numpy(dtype=np.float64)
            low = df["low"].astype(float).to_numpy(dtype=np.float64)
            close = df["close"].astype(float).to_numpy(dtype=np.float64)

            atr_arr = kand.atr(high, low, close, ATR_PERIOD)
            valid_atr = atr_arr[~np.isnan(atr_arr)]

            if len(valid_atr) == 0:
                log("ERROR", f"ATR initialization failed for {symbol}: No valid ATR values")
                return False

            self.atr_value = valid_atr[-1]
            self.prev_close = close[-1]

            self.recent_highs.extend(high[-RECENT_HIGH_LOOKBACK:])

            self.atr_initialized = True

            log("INFO", f"ATR initialized for {symbol}: {self.atr_value}")

            return True

        except Exception as e:
            log("ERROR", f"ATR initialization failed: {e}")
            return False

    def update_atr_incremental(self, symbol):
        """
        Incrementally update ATR using kand.atr_inc.
        Called once per new completed candle.
        """

        try:
            if symbol != self.atr_symbol or not self.atr_initialized:
                log("DEBUG", f"ATR incremental update skipped for {symbol} (not initialized or symbol changed)")
                self.initialize_atr(symbol)
                return

            resp = self.client.history(
                symbol=symbol,
                exchange=OPT_EXCH,
                interval="1m",
                start_date=(datetime.now() - timedelta(minutes=3)).strftime("%Y-%m-%d"),
                end_date=datetime.now().strftime("%Y-%m-%d")
            )

            if not isinstance(resp, pd.DataFrame) or resp.empty:
                log("ERROR", f"ATR incremental update failed for {symbol}: No historical data")
                return

            df = pd.DataFrame(resp)
            df = df.iloc[:-1]  # completed candles only

            if len(df) < 1:
                log("ERROR", f"ATR incremental update skipped for {symbol}: Not enough data")
                return

            latest = df.iloc[-1]

            high = float(latest["high"])
            low = float(latest["low"])
            close = float(latest["close"])

            # ---- Incremental ATR ----
            self.atr_value = kand.atr_inc(
                high,
                low,
                self.prev_close,
                self.atr_value,
                ATR_PERIOD
            )

            self.prev_close = close
            self.recent_highs.append(high)

            log("DEBUG", f"ATR updated for {symbol}: {self.atr_value}")

        except Exception as e:
            log("ERROR", f"ATR incremental update failed: {e}")

    def is_near_recent_high(self, entry_price):
        """
        Uses cached ATR and rolling highs.
        No history calls.
        """

        if not self.atr_initialized:
            log("DEBUG", "ATR not initialized; skipping recent high check")
            return False

        if len(self.recent_highs) < RECENT_HIGH_LOOKBACK:
            log("DEBUG", "Not enough recent highs; skipping recent high check")
            return False

        rolling_high = max(self.recent_highs)
        buffer = self.atr_value * HIGH_BUFFER_ATR_MULT

        if entry_price >= (rolling_high - buffer):
            log("RISK", "Entry blocked -> Too close to dynamic rolling high")
            return True

        return False

    def update_loss_cooldown(self, prev_loss_count):
        """
        If loss count increased after exit, start loss cooldown.
        """
        self.refresh_loss_cache(force=True)

        if self.cached_loss_count > prev_loss_count:
            self.last_loss_time = time.time()
            log("RISK", f"Loss detected -> {LOSS_COOLDOWN/60} minute cooldown activated")

    def cancel_all_orders(self):
        """
        Cancels all open orders for this strategy using broker-side atomic API.
        """
        try:
            log("WARN", "Cancelling all open orders for strategy")
            resp = self.client.cancelallorder(strategy=STRATEGY)

            if resp.get("status") != "success":
                log("ERROR", f"CancelAllOrder failed: {resp}")
                return

            canceled = resp.get("canceled_orders", [])
            failed = resp.get("failed_cancellations", [])

            log("INFO", f"Orders cancelled: {len(canceled)}")
            if failed:
                log("WARN", f"Failed cancellations: {failed}")

        except Exception as e:
            log("ERROR", f"CancelAllOrder exception: {e}")

    def get_expiry(self):
        log("DEBUG", "Calculating weekly expiry")
        today = datetime.now()
        for i in range(7):
            d = today + timedelta(days=i)
            if d.weekday() == 1:  # Tuesday
                log("DEBUG", f"Expiry found: {d.strftime('%d%b%y').upper()}")
                return d.strftime("%d%b%y").upper()
        raise Exception("Expiry not found")

    def atm_strike(self, ltp, step=50):
        log("DEBUG", f"Calculating ATM strike from LTP {ltp} with step {step}")
        return round(ltp / step) * step

    def check_tp_filled(self):
        """
        Checks if TP order is filled.
        Returns True if filled, False otherwise.
        """
        if not self.tp_order_id or not self.position_live:
            log("DEBUG", "TP check skipped (no TP order or no live position)")
            return False

        try:
            resp = self.client.orderstatus(order_id=self.tp_order_id, strategy=STRATEGY)
            if resp.get("status") != "success":
                log("ERROR", f"TP status check failed response: {resp}")
                return False

            status = resp["data"]["order_status"].lower()
            log("DEBUG", f"TP order status: {status}")
            return status == "complete"

        except Exception as e:
            log("ERROR", f"TP status check failed: {e}")
            return False

    def recover_open_position(self):
        """
        Recover live position from broker PositionBook.
        Resumes SL, TP, and time-based exit management.
        """
        log("INFO", "Checking PositionBook for open positions...")

        try:
            resp = self.client.positionbook()
            if resp.get("status") != "success":
                log("ERROR", "PositionBook fetch failed")
                log("ERROR", f"Response: {resp}")
                return

            positions = resp.get("data", [])
            log("DEBUG", f"PositionBook entries: {len(positions)}")

            for p in positions:
                qty = int(p["quantity"])
                symbol = p["symbol"]
                exchange = p["exchange"]

                # We only care about LONG option positions of our size
                if (
                    exchange == OPT_EXCH and
                    qty == QTY and
                    symbol.startswith(UNDERLYING)
                ):
                    self.symbol = symbol
                    self.entry_price = float(p["average_price"])
                    self.entry_time = datetime.now()  # conservative
                    self.entry_filled = True
                    self.position_live = True
                    self.exit_in_progress = False

                    self.stoploss_price = self.entry_price - STOPLOSS_POINTS
                    self.target_price = self.entry_price + TARGET_POINTS

                    log("WARN", f"Recovered live position: {symbol} @ {self.entry_price}")

                    # Subscribe to option LTP
                    self.client.subscribe_ltp(
                        [{"exchange": OPT_EXCH, "symbol": self.symbol}],
                        self.on_ltp
                    )

                    # Attempt TP recovery (optional but safe)
                    self.detect_existing_tp_order()

                    return  # Only ONE position allowed

            log("INFO", "No open positions to recover")

        except Exception as e:
            log("ERROR", f"Position recovery failed: {e}")

    def detect_existing_tp_order(self):
        """
        Best-effort detection of existing TP LIMIT order.
        """
        try:
            log("DEBUG", "Detecting existing TP order from tradebook")
            resp = self.client.tradebook()
            if resp.get("status") != "success":
                log("ERROR", f"Tradebook fetch failed: {resp}")
                return

            for t in resp["data"]:
                if (
                    t["symbol"] == self.symbol and
                    t["action"] == "SELL" and
                    abs(float(t["average_price"]) - self.target_price) < 0.1
                ):
                    self.tp_order_id = t["orderid"]
                    log("INFO", f"Recovered TP order {self.tp_order_id}")
                    return

            log("INFO", "No TP order found; SL/time exit will handle")

        except Exception as e:
            log("ERROR", f"TP recovery failed: {e}")


    # ==========================================================================
    # LOSS COUNT (BROKER TRUTH)
    # ==========================================================================

    def todays_loss_count(self):
        log("DEBUG", "Fetching tradebook for loss count")
        resp = self.client.tradebook()
        if resp.get("status") != "success":
            log("ERROR", f"Tradebook fetch failed: {resp}")
            return 0

        trades = resp.get("data", [])
        log("DEBUG", f"Trades fetched: {len(trades)}")
        today = datetime.now().date()
        symbol_trades = {}

        for t in trades:
            ts_raw = t["timestamp"]

            try:
                # Full timestamp (09-Dec-2024 11:31:02)
                ts = datetime.strptime(ts_raw, "%d-%b-%Y %H:%M:%S")

            except ValueError:
                try:
                    # ISO style (2024-12-09 11:31:02)
                    ts = datetime.strptime(ts_raw, "%Y-%m-%d %H:%M:%S")

                except ValueError:
                    try:
                        # Time-only (11:31:02) -> assume today
                        today_str = datetime.now().strftime("%Y-%m-%d")
                        ts = datetime.strptime(
                            f"{today_str} {ts_raw}",
                            "%Y-%m-%d %H:%M:%S"
                        )
                    except ValueError:
                        log("WARN", f"Skipping trade with unknown timestamp format: {ts_raw}")
                        continue

            if ts.date() != today:
                continue

            symbol_trades.setdefault(t["symbol"], []).append({
                "action": t["action"],
                "price": float(t["average_price"]),
                "qty": int(t["quantity"]),
                "time": ts
            })

        losses = 0
        for executions in symbol_trades.values():
            executions.sort(key=lambda x: x["time"])
            buy = None
            for e in executions:
                if e["action"] == "BUY":
                    buy = e
                elif e["action"] == "SELL" and buy:
                    pnl = (e["price"] - buy["price"]) * buy["qty"]
                    if pnl < 0:
                        losses += 1
                    buy = None

        return losses

    def refresh_loss_cache(self, force=False):
        now = time.time()
        if force or self.last_tradebook_check is None or now - self.last_tradebook_check >= TRADEBOOK_REFRESH_INTERVAL:
            log("DEBUG", "Refreshing loss cache from broker")
            self.cached_loss_count = self.todays_loss_count()
            self.last_tradebook_check = now
            log("RISK", f"Loss cache -> {self.cached_loss_count}")

    def compute_entry_price(self, ltp):
        """
        Entry price logic:
        - Decimal ∈ [0, 0.3] → floor - 1
        - Decimal > 0.3 → floor
        - If computed price < 20 → skip trade (return None)
        """
        floor_price = int(ltp)
        decimal = ltp - floor_price

        if decimal <= 0.3:
            price = floor_price - 1
        else:
            price = floor_price

        if price < MIN_ENTRY_PRICE:
            return None

        return price

    def confirm_prev_candle_color(self, direction, df):
        """
        Reverse candle logic (pullback confirmation):

        CE -> previous candle must be RED
        PE -> previous candle must be GREEN
        """

        if df is None or len(df) < 1:
            log("DEBUG", "Previous candle color check skipped (no data)")
            return False

        prev_candle = df.iloc[-1]  # last completed candle

        is_green = prev_candle["close"] > prev_candle["open"]
        is_red = prev_candle["close"] < prev_candle["open"]

        if direction == "CE" and not is_red:
            log("RISK", "CE blocked -> Previous candle not red (no pullback)")
            return False

        if direction == "PE" and not is_green:
            log("RISK", "PE blocked -> Previous candle not green (no pullback)")
            return False

        return True

    # ==========================================================================
    # EMA SIGNAL
    # ==========================================================================

    def initialize_ema(self):
        """
        One-time EMA bootstrap using kand.ema
        """

        try:
            resp = self.client.history(
                symbol=UNDERLYING,
                exchange=IDX_EXCH,
                interval="1m",
                start_date=(datetime.now() - timedelta(minutes=600)).strftime("%Y-%m-%d"),
                end_date=datetime.now().strftime("%Y-%m-%d")
            )

            if not isinstance(resp, pd.DataFrame) or resp.empty:
                log("ERROR", "EMA initialization failed: No historical data")
                return False

            df = pd.DataFrame(resp)

            log("DEBUG", f"EMA initialization data points: {len(df)}")

            if len(df) < SLOW_EMA_PERIOD + 5:
                return False

            df = df.iloc[:-1]  # completed candles only

            log("DEBUG", f"DF in initialization after dropping last candle: {df}")

            close = df["close"].astype(float).to_numpy(dtype=np.float64)

            fast_arr = kand.ema(close, FAST_EMA_PERIOD)
            slow_arr = kand.ema(close, SLOW_EMA_PERIOD)

            self.fast_ema = fast_arr[~np.isnan(fast_arr)][-1]
            self.slow_ema = slow_arr[~np.isnan(slow_arr)][-1]

            log("DEBUG", f"Initial EMA values -> Fast: {self.fast_ema}, Slow: {self.slow_ema}")

            self.cached_direction = (
                "CE" if self.fast_ema > self.slow_ema else
                "PE" if self.fast_ema < self.slow_ema else
                None
            )

            self.last_processed_minute = datetime.now().replace(second=0, microsecond=0)
            self.ema_initialized = True

            log("INFO", f"EMA initialized. Direction: {self.cached_direction}")

            return True

        except Exception as e:
            log("ERROR", f"EMA initialization failed: {e}")
            return False


    def check_ema_state(self):
        """
        Incremental EMA update using kand.ema_inc
        History fetched ONLY when new candle appears.
        """

        try:
            current_minute = datetime.now().replace(second=0, microsecond=0)

            # Not a new candle → return cached direction
            if self.last_processed_minute == current_minute:
                return self.cached_direction, None

            # If EMA not initialized → initialize
            if not self.ema_initialized:
                log("DEBUG", "EMA not initialized; initializing now")
                if not self.initialize_ema():
                    log("ERROR", "EMA initialization failed during check; returning None")
                    return None, None

            # New minute detected
            self.last_processed_minute = current_minute

            # Fetch only last 2 candles
            resp = self.client.history(
                symbol=UNDERLYING,
                exchange=IDX_EXCH,
                interval="1m",
                start_date=(datetime.now() - timedelta(minutes=3)).strftime("%Y-%m-%d"),
                end_date=datetime.now().strftime("%Y-%m-%d")
            )

            if not isinstance(resp, pd.DataFrame) or resp.empty:
                log("ERROR", "EMA incremental update failed: No historical data")
                return None, None

            df = pd.DataFrame(resp)

            # Completed candle only
            df = df.iloc[:-1]

            if len(df) < 1:
                log("ERROR", "EMA incremental update failed: No completed candles")
                return None, None

            latest_close = float(df["close"].iloc[-1])

            # ---- Incremental EMA Update ----
            self.fast_ema = kand.ema_inc(
                latest_close,
                self.fast_ema,
                FAST_EMA_PERIOD
            )

            self.slow_ema = kand.ema_inc(
                latest_close,
                self.slow_ema,
                SLOW_EMA_PERIOD
            )

            if self.fast_ema > self.slow_ema:
                self.cached_direction = "CE"
            elif self.fast_ema < self.slow_ema:
                self.cached_direction = "PE"
            else:
                self.cached_direction = None

            if self.symbol:
                self.update_atr_incremental(self.symbol)

            log("DEBUG", f"EMA updated incrementally. Direction: {self.cached_direction}")

            return self.cached_direction, df

        except Exception as e:
            log("ERROR", f"EMA incremental update failed: {e}")
            return None, None

    # ==========================================================================
    # ENTRY FILL
    # ==========================================================================

    def wait_for_entry_fill(self):
        log("INFO", f"Waiting for entry fill: {self.entry_order_id}")
        start = time.time()
        while time.time() - start < MAX_ENTRY_WAIT:
            status = self.client.orderstatus(order_id=self.entry_order_id, strategy=STRATEGY)["data"]["order_status"].lower()
            log("DEBUG", f"Entry order status: {status}")
            if status == "complete":
                self.entry_filled = True
                self.entry_time = datetime.now()
                log("INFO", "Entry order filled")
                return True
            if status in ("cancelled", "rejected"):
                log("WARN", f"Entry order {status}")
                return False
            time.sleep(0.5)

        self.client.cancelorder(order_id=self.entry_order_id, strategy=STRATEGY)
        log("WARN", "Entry order timed out and was cancelled")
        return False

    # ==========================================================================
    # ENTRY
    # ==========================================================================

    def place_entry(self):

        self.refresh_loss_cache()

        if self.cached_loss_count >= MAX_LOSSES or self.position_live:
            log("DEBUG", "Entry skipped (risk limit or position already live)")
            return
        
        # Enforce LOSS cooldown
        if self.last_loss_time:
            elapsed = time.time() - self.last_loss_time
            if elapsed < LOSS_COOLDOWN:
                mins = int((LOSS_COOLDOWN - elapsed) / 60)
                log("RISK", f"Loss cooldown active ({mins} min remaining)")
                time.sleep(60)  # brief sleep to avoid log spamming
                return

        # Enforce trade cooldown
        if self.last_exit_time:
            elapsed = time.time() - self.last_exit_time
            if elapsed < TRADE_COOLDOWN:
                log("DEBUG", f"Cooldown active ({int(TRADE_COOLDOWN - elapsed)}s remaining)")
                time.sleep(5)  # brief sleep to avoid log spamming
                return

        direction, df = self.check_ema_state()

        if direction is None or not self.underlying_ltp:
            log("DEBUG", "Entry skipped (no direction or missing index LTP)")
            return
        
        # Confirm previous candle color
        if direction and not self.confirm_prev_candle_color(direction, df):
            log("DEBUG", "Entry skipped (previous candle color mismatch)")
            return

        log("SIGNAL", f"EMA crossover detected -> {direction} signal")

        expiry = self.get_expiry()
        strike = self.atm_strike(self.underlying_ltp)
        self.symbol = f"{UNDERLYING}{expiry}{strike}{direction}"
        log("DEBUG", f"Selected option symbol: {self.symbol}")

        # Initialize ATR if needed for this symbol
        if not self.atr_initialized or self.symbol != self.atr_symbol:
            self.initialize_atr(self.symbol)

        q = self.client.quotes(symbol=self.symbol, exchange=OPT_EXCH)["data"]

        raw_ltp = float(q["ltp"])
        entry_price = self.compute_entry_price(raw_ltp)

        if entry_price is None:
            log("INFO",f"Entry skipped → Computed price < {MIN_ENTRY_PRICE} (LTP: {raw_ltp})")
            return

        self.entry_price = entry_price

        # Block trade if near recent high
        if self.is_near_recent_high(self.symbol, self.entry_price):
            return

        log("ENTRY", f"Placing entry -> {self.symbol} @ {self.entry_price} ({UNDERLYING} LTP: {self.underlying_ltp})")

        resp = self.client.placeorder(
            strategy=STRATEGY,
            symbol=self.symbol,
            exchange=OPT_EXCH,
            action="BUY",
            quantity=QTY,
            price_type="LIMIT",
            price=self.entry_price,
            product="MIS"
        )

        if resp["status"] != "success":
            log("ERROR", f"Entry order failed: {resp}")
            return

        self.entry_order_id = resp["orderid"]
        log("INFO", f"Entry order placed: {self.entry_order_id}")

        self.client.subscribe_ltp(
            [{"exchange": OPT_EXCH, "symbol": self.symbol}],
            self.on_ltp
        )

        if not self.wait_for_entry_fill():
            log("WARN", "Entry not filled; resetting trade state")
            self.reset_trade()
            return

        self.stoploss_price = self.entry_price - STOPLOSS_POINTS
        self.target_price = self.entry_price + TARGET_POINTS

        tp = self.client.placeorder(
            strategy=STRATEGY,
            symbol=self.symbol,
            exchange=OPT_EXCH,
            action="SELL",
            quantity=QTY,
            price_type="LIMIT",
            price=self.target_price,
            product="MIS"
        )

        self.tp_order_id = tp["orderid"]
        log("INFO", f"TP order placed: {self.tp_order_id} @ {self.target_price}")
        self.position_live = True

    # ==========================================================================
    # EXIT
    # ==========================================================================

    def place_exit(self, reason):
        if self.exit_in_progress:
            log("DEBUG", "Exit already in progress; skipping")
            return

        self.exit_in_progress = True
        log("EXIT", reason)

        if self.tp_order_id:
            try:
                self.client.cancelorder(order_id=self.tp_order_id, strategy=STRATEGY)
                log("INFO", f"TP order cancelled: {self.tp_order_id}")
            except:
                log("WARN", "Failed to cancel TP order")
                pass

        self.client.placeorder(
            strategy=STRATEGY,
            symbol=self.symbol,
            exchange=OPT_EXCH,
            action="SELL",
            quantity=QTY,
            price_type="MARKET",
            product="MIS"
        )
        log("INFO", "Exit MARKET order placed")

        prev_losses = self.cached_loss_count
        self.last_exit_time = time.time()
        self.update_loss_cooldown(prev_losses)
        self.reset_trade()

    def handle_tp_exit(self):
        log("EXIT", "TARGET HIT (TP FILLED)")

        # TP already exited position at exchange
        # Just reset internal state
        prev_losses = self.cached_loss_count
        self.last_exit_time = time.time()
        self.update_loss_cooldown(prev_losses)
        self.reset_trade()

    # ==========================================================================
    # RESET
    # ==========================================================================

    def reset_trade(self):
        log("INFO", "Resetting trade state")
        self.position_live = False
        self.entry_filled = False
        self.exit_in_progress = False
        self.symbol = None
        self.entry_order_id = None
        self.tp_order_id = None
        self.entry_time = None

    # ==========================================================================
    # WEBSOCKET
    # ==========================================================================

    def on_ltp(self, data):
        symbol = data.get("symbol")
        ltp = data.get("data", {}).get("ltp")

        # log("DEBUG", f"LTP Update -> {symbol}: {ltp}")

        if symbol == UNDERLYING:
            self.underlying_ltp = ltp
            # log("DEBUG", f"Index LTP update: {self.underlying_ltp}")
            return

        if not self.entry_filled or self.exit_in_progress:
            return

        if symbol == self.symbol:
            if ltp <= self.stoploss_price:
                log("INFO", f"Stoploss condition met: LTP {ltp} <= SL {self.stoploss_price}")
                self.place_exit("STOPLOSS HIT")
            elif (datetime.now() - self.entry_time).total_seconds() >= MAX_TRADE_TIME:
                log("INFO", f"Time-based exit condition met: Trade duration exceeded {MAX_TRADE_TIME} seconds")
                self.place_exit("TIME EXIT")

    # ==========================================================================
    # THREADS
    # ==========================================================================

    def websocket_thread(self):
        log("INFO", "Starting websocket thread")
        self.client.connect()
        self.client.subscribe_ltp(self.index_instrument, self.on_ltp)
        log("INFO", "Subscribed to index LTP")
        while not self.stop_event.is_set():
            time.sleep(1)

    def strategy_thread(self):
        log("INFO", "Starting strategy thread")
        while not self.stop_event.is_set():
            try:
                if self.position_live and not self.exit_in_progress:
                    if self.check_tp_filled():
                        self.handle_tp_exit()
                        time.sleep(1)
                        continue

                self.place_entry()
                time.sleep(1)

            except Exception as e:
                log("ERROR", f"Strategy thread error: {e}")
                time.sleep(2)


    # ==========================================================================
    # SHUTDOWN
    # ==========================================================================
    def shutdown(self):
        """
        Gracefully shuts down the bot.
        - Stops new entries
        - Cancels ALL open orders for the strategy
        - Exits live position if any
        - Disconnects websocket
        """
        log("WARN", "Graceful shutdown initiated")

        # Stop all threads
        self.stop_event.set()
        log("INFO", "Stop event set")

        # Cancel all open orders FIRST
        self.cancel_all_orders()

        # Exit live position if present
        if self.position_live and not self.exit_in_progress:
            log("WARN", "Open position detected during shutdown -> exiting")

            try:
                self.client.placeorder(
                    strategy=STRATEGY,
                    symbol=self.symbol,
                    exchange=OPT_EXCH,
                    action="SELL",
                    quantity=QTY,
                    price_type="MARKET",
                    product="MIS"
                )
                log("INFO", "Shutdown exit MARKET order placed")
            except Exception as e:
                log("ERROR", f"Shutdown exit failed: {e}")

        # Disconnect websocket
        try:
            self.client.disconnect()
            log("INFO", "Websocket disconnected")
        except Exception:
            pass

        log("WARN", "Bot shutdown complete")


    # ==========================================================================
    # RUN
    # ==========================================================================

    def run(self):
        log("INFO", "Bot run started")

        threading.Thread(target=self.websocket_thread, daemon=True).start()
        time.sleep(2)
        threading.Thread(target=self.strategy_thread, daemon=True).start()

        try:
            while not self.stop_event.is_set():
                time.sleep(1)

        except KeyboardInterrupt:
            log("WARN", "KeyboardInterrupt received")
            self.shutdown()


# ==============================================================================
# START
# ==============================================================================

if __name__ == "__main__":
    ATMScalpingBot().run()
