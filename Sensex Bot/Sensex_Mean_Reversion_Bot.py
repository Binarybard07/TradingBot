# =============================================================================
# SENSEX MEAN REVERSION STRATEGY
# =============================================================================

import os
import sys
import time
import logging
import threading
import numpy as np
import pandas as pd
from openalgo import api
from datetime import datetime
from dotenv import load_dotenv

# =============================================================================
# LOGGING
# =============================================================================

logger = logging.getLogger("SENSEX")
logger.setLevel(logging.INFO)

handler = logging.StreamHandler(sys.stdout)

formatter = logging.Formatter(
    fmt="%(asctime)s | %(levelname)-8s | %(message)s",
    datefmt="%H:%M:%S"
)

handler.setFormatter(formatter)

# Remove any old handlers if script is restarted
logger.handlers.clear()

logger.addHandler(handler)

# Prevent messages from bubbling up to root logger
logger.propagate = False

# =============================================================================
# ENV
# =============================================================================

load_dotenv()

# =============================================================================
# CONFIG
# =============================================================================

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

EXPIRY = "04JUN26"

# =============================================================================
# SETTINGS
# =============================================================================
STRATEGY = "SENSEX_MEAN_REVERSION"
MAX_ROWS = 5000

# =============================================================================
# STRATEGY 
# =============================================================================

import time
import numpy as np
import pandas as pd


class Strategy:

    def __init__(self, engine):

        self.engine = engine

        self.last_strategy_loop_time = time.time()

        self.last_regime_time = time.time()

        self.last_position_monitor_time = time.time()

        self.last_health_summary_time = time.time()

        self.health_thread = threading.Thread(
            target=self.health_monitor_loop,
            daemon=True
        )

        self.health_thread.start()

        # ==========================================================
        # REGIME
        # ==========================================================

        self.regime = "UNKNOWN"

        self.slope = None

        self.rv_short = None

        self.rv_long = None

        # ==========================================================
        # PARAMETERS
        # ==========================================================

        self.Z_WINDOW = 60

        self.Z_THRESHOLD = -2.0

        self.SLOPE_THRESHOLD = 0.4

        self.RV_MULTIPLIER = 1.5

        self.TP_POINTS = 5

        self.SL_POINTS = 10

        self.TIME_EXIT_SECONDS = 120

        # ==================================================
        # EXECUTION
        # ==================================================

        self.ENTRY_TIMEOUT_SECONDS = 15

        self.ORDER_QTY = 100

        # ==================================================
        # DAILY RISK
        # ==================================================

        self.DAILY_PROFIT_TARGET = 1000

        self.DAILY_LOSS_LIMIT = -3000

        # ==================================================
        # STATE MACHINE
        # ==================================================

        self.state = "NO_POSITION"

        self.current_symbol = None

        self.entry_order_id = None

        self.tp_order_id = None

        self.exit_order_id = None

        self.entry_price = None

        self.exit_price = None

        self.stop_price = None

        self.target_price = None

        self.exit_deadline = None

        self.entry_time = None

        self.daily_pnl = 0

        self.last_regime = None

        self.position_symbol = None

        self.NO_LTP_TIMEOUT_SECONDS = 5

        self.no_ltp_start_time = None

    def reset_trade_state(self):

        self.entry_order_id = None

        self.tp_order_id = None

        self.exit_order_id = None

        self.current_symbol = None

        self.position_symbol = None

        self.entry_price = None

        self.exit_price = None

        self.entry_time = None

        self.state = "NO_POSITION"

        self.stop_price = None

        self.target_price = None

        self.exit_deadline = None

        self.entry_request_time = None

    def place_entry_order(self, option_type):

        if self.state != "NO_POSITION":
            return

        if option_type == "CE":

            symbol = self.engine.current_ce_symbol

            df = self.engine.get_ce_df()

        else:

            symbol = self.engine.current_pe_symbol

            df = self.engine.get_pe_df()

        if len(df) == 0:
            return

        entry_price = float(
            df.iloc[-1]["best_ask"]
        )

        if entry_price <= 0:

            logger.warning("Invalid entry price, skipping order")

            return

        try:

            resp = self.engine.client.placeorder(

                strategy=STRATEGY,

                symbol=symbol,

                exchange=OPTION_EXCHANGE,

                action="BUY",

                quantity=self.ORDER_QTY,

                price_type="LIMIT",

                price=entry_price,

                product="MIS"
            )

            if resp.get("status") != "success":

                logger.error(f"[ENTRY FAILED] {resp}")

                return

            self.entry_order_id = resp["orderid"]

            self.current_symbol = option_type

            self.position_symbol = symbol

            self.entry_request_time = time.time()

            self.state = "ENTRY_PENDING"

            logger.info(
                f"[ENTRY SENT] "
                f"{symbol} "
                f"@ {entry_price}"
            )

        except Exception as e:

            logger.error(f"[ENTRY ERROR] {e}")

    def monitor_entry(self):

        if self.state != "ENTRY_PENDING":
            return

        try:

            resp = self.engine.client.orderstatus(

                order_id=self.entry_order_id,

                strategy=STRATEGY
            )

            if resp.get("status") != "success":
                return

            status = (
                resp["data"]["order_status"]
                .lower()
            )

            if status == "complete":

                self.entry_time = time.time()
                self.entry_price = float(resp["data"]["average_price"])
                self.target_price = self.entry_price + self.TP_POINTS
                self.stop_price = self.entry_price - self.SL_POINTS
                self.exit_deadline = time.time() + self.TIME_EXIT_SECONDS
                self.engine.freeze_atm = True
                
                self.state = "POSITION_OPEN"
                
                success = self.place_tp_order()

                if not success:
                    self.market_exit()
                    return

                logger.info(
                    f"[ENTRY ORDER FILLED] "
                    f"{self.current_symbol} | "
                    f"Entry: {self.entry_price} | "
                    f"Target: {self.target_price} | "
                    f"Stop Loss: {self.stop_price}"
                )

                return

            elapsed = time.time()- self.entry_request_time

            if elapsed > self.ENTRY_TIMEOUT_SECONDS:

                resp = self.engine.client.cancelorder(

                    order_id=self.entry_order_id,

                    strategy=STRATEGY
                )

                if resp.get("status") == "success":

                    logger.info("[ENTRY TIMEOUT] Order cancelled successfully")

                    self.engine.freeze_atm = False

                    self.reset_trade_state()

                else:

                    logger.error(f"[ENTRY TIMEOUT] Failed to cancel order {self.entry_order_id}: {resp}")

        except Exception as e:

            logger.error(f"[ENTRY MONITOR ERROR] {e}")

    def place_tp_order(self):
            
        symbol=self.position_symbol

        try:

            resp = self.engine.client.placeorder(

                strategy=STRATEGY,

                symbol=symbol,

                exchange=OPTION_EXCHANGE,

                action="SELL",

                quantity=self.ORDER_QTY,

                price_type="LIMIT",

                price=self.target_price,

                product="MIS"
            )

            if resp.get("status") != "success":

                logger.error(
                    f"[TP ORDER FAILED] {resp}"
                )

                return False

            self.tp_order_id = resp["orderid"]

            logger.info(
                f"[TP ORDER PLACED] @ {self.target_price}"
            )

            return True

        except Exception as e:

            logger.error(f"[TP ORDER ERROR] {e}")

            return False

    def market_exit(self):

        symbol=self.position_symbol

        try:

            resp = self.engine.client.placeorder(

                strategy=STRATEGY,

                symbol=symbol,

                exchange=OPTION_EXCHANGE,

                action="SELL",

                quantity=self.ORDER_QTY,

                price_type="MARKET",

                product="MIS"
            )

            if resp.get("status") != "success":

                logger.error(f"[EXIT FAILED] {resp}")

                return

            self.exit_order_id = resp["orderid"]

            self.state = "EXIT_PENDING"

            logger.info("[MARKET EXIT SENT]")

        except Exception as e:

            logger.error(f"[EXIT ERROR] {e}")

    def monitor_market_exit(self):

        if self.state != "EXIT_PENDING":
            return

        try:

            resp = self.engine.client.orderstatus(

                order_id=self.exit_order_id,

                strategy=STRATEGY
            )

            if resp.get("status") != "success":
                return

            status = resp["data"]["order_status"].lower()

            if status == "complete":

                self.engine.freeze_atm = False

                self.exit_price = float(resp["data"]["average_price"])

                logger.info(f"[MARKET EXIT ORDER FILLED] PNL of Trade : {(self.exit_price - self.entry_price)*self.ORDER_QTY:.2f}")

                self.reset_trade_state()

        except Exception as e:

            logger.error(f"[MARKET EXIT MONITOR ERROR] {e}")
            
            return

    def monitor_position(self):

        self.last_position_monitor_time = time.time()

        if self.state != "POSITION_OPEN":
            return

        try:

            # --------------------
            # TP FILLED ?
            # --------------------

            ltp = self.get_latest_ltp(self.current_symbol)
            
            if ltp is None:

                if self.no_ltp_start_time is None:

                    self.no_ltp_start_time = time.time()

                elapsed = (time.time() - self.no_ltp_start_time)

                logger.warning(f"LTP not available for last {elapsed:.1f}s")

                if elapsed >= self.NO_LTP_TIMEOUT_SECONDS:

                    logger.error(f"No LTP received for last {elapsed:.1f}s. Exiting position.")

                    resp = self.engine.client.cancelorder(order_id=self.tp_order_id, strategy=STRATEGY)

                    if resp.get("status") != "success":

                        if self.check_tp_filled():

                            logger.info("TP already filled")

                            self.engine.freeze_atm = False

                            self.reset_trade_state()

                            return

                    self.market_exit()

                return

            self.no_ltp_start_time = None

            # =====================================================
            # CHECK TP ONLY IF PRICE REACHED NEAR TARGET
            # =====================================================

            if ltp >= self.target_price - 1:

                resp = self.engine.client.orderstatus(order_id=self.tp_order_id, strategy=STRATEGY)

                if (resp.get("status") == "success" and resp["data"]["order_status"].lower() == "complete"):

                    self.engine.freeze_atm = False

                    self.exit_price = float(resp["data"]["average_price"])

                    logger.info(
                        f"[TP HIT] Position closed | "
                        f"PNL: {(self.exit_price-self.entry_price)*self.ORDER_QTY:.2f}"
                    )

                    self.reset_trade_state()

                    return

            # --------------------
            # CHECK SL ONLY IF PRICE REACHED NEAR Stop Loss
            # --------------------

            if ltp <= self.stop_price + 1:

                logger.info("[SL HIT] Cancelling TP order and closing position with market order")

                resp = self.engine.client.cancelorder( order_id=self.tp_order_id, strategy=STRATEGY)

                if resp.get("status") == "success":
                    logger.info(f"[SL HIT] TP order cancelled successfully")
                else:
                    logger.error(f"[SL HIT] Failed to cancel TP order {self.tp_order_id}: {resp}")

                    if self.check_tp_filled():

                        logger.info(
                            f"[TP HIT] Position closed | "
                            f"PNL: {(self.exit_price-self.entry_price)*self.ORDER_QTY:.2f}"
                        )

                        self.engine.freeze_atm = False

                        self.reset_trade_state()

                        return

                self.market_exit()

                return

            # --------------------
            # TIME EXIT
            # --------------------

            if time.time() >= self.exit_deadline:

                logger.info("[TIME EXIT TRIGGERED] Cancelling TP order and closing position with market order")

                resp = self.engine.client.cancelorder( order_id=self.tp_order_id, strategy=STRATEGY)

                if resp.get("status") == "success":
                    logger.info(f"[TIME EXIT] TP order cancelled successfully")
                else:
                    logger.error(f"[TIME EXIT] Failed to cancel TP order {self.tp_order_id}: {resp}")

                    if self.check_tp_filled():

                        logger.info(
                            f"[TP HIT] Position closed | "
                            f"PNL: {(self.exit_price-self.entry_price)*self.ORDER_QTY:.2f}"
                        )

                        self.engine.freeze_atm = False

                        self.reset_trade_state()

                        return

                self.market_exit()

                return

        except Exception as e:

            logger.error(f"[POSITION MONITOR ERROR] {e}")

            return

    def check_tp_filled(self):

        if not self.tp_order_id:
            return False

        try:

            resp = self.engine.client.orderstatus(order_id=self.tp_order_id, strategy=STRATEGY)

            if (resp.get("status") == "success" and resp["data"]["order_status"].lower() == "complete"):

                self.exit_price = float(resp["data"]["average_price"])

                return True
            
            return False

        except Exception:

            logger.exception("TP STATUS CHECK FAILED")

            return False

    def get_latest_ltp(self, symbol):

        if symbol == "CE":
            return self.engine.latest_ce_ltp

        return self.engine.latest_pe_ltp

    # ==============================================================
    # REGIME DETECTION
    # ==============================================================
    
    def detect_regime(self):

        self.last_regime_time = time.time()

        df = self.engine.get_index_df()

        if len(df) < 60:

            return

        closes = df["close"]

        returns = closes.pct_change()

        self.rv_short = returns.tail(10).std()

        self.rv_long = returns.tail(60).std()

        if pd.isna(self.rv_short) or pd.isna(self.rv_long):
            return

        x = np.arange(30)

        y = closes.tail(30).values

        self.slope = np.polyfit(
            x,
            y,
            1
        )[0]

        if (

            abs(self.slope)
            < self.SLOPE_THRESHOLD

            and

            self.rv_short
            < self.rv_long * self.RV_MULTIPLIER

        ):

            self.regime = "RANGE"

        else:

            self.regime = "TREND"

        if self.regime != self.last_regime:

            logger.info(
                f"[REGIME] {self.regime} | "
                f"Slope: {self.slope:.4f} | "
                f"RV Short: {self.rv_short:.6f} | "
                f"RV Long: {self.rv_long:.6f}"
            )

            self.last_regime = self.regime

    # ==============================================================
    # Z SCORE
    # ==============================================================

    def compute_zscore(self, option_df):

        if len(option_df) < self.Z_WINDOW:

            return None

        prices = option_df["mid_close"]

        rolling_mean = (
            prices
            .rolling(self.Z_WINDOW)
            .mean()
        )

        rolling_std = (
            prices
            .rolling(self.Z_WINDOW)
            .std()
        )

        mean = rolling_mean.iloc[-1]

        std = rolling_std.iloc[-1]

        if pd.isna(std):

            return None

        if std == 0:

            return None

        current_price = prices.iloc[-1]

        z = (
            current_price
            - mean
        ) / std

        return float(z)

    # ==============================================================
    # LONG CE SIGNAL
    # ==============================================================

    def evaluate_ce(self):

        ce_df = self.engine.get_ce_df()

        zscore = self.compute_zscore(
            ce_df
        )
        
        if zscore is not None and zscore < self.Z_THRESHOLD:
            return True, zscore
        
        return False, None

    # ==============================================================
    # LONG PE SIGNAL
    # ==============================================================

    def evaluate_pe(self):

        pe_df = self.engine.get_pe_df()

        zscore = self.compute_zscore(
            pe_df
        )

        if zscore is not None and zscore < self.Z_THRESHOLD:
            return True, zscore
        
        return False, None

    # ==============================================================
    # CLOSE ALL POSITIONS/ORDERS for graceful shutdown
    # ==============================================================

    def close_all_strategy_positions(self):

        logger.info("CLOSING STRATEGY ORDERS/POSITIONS")

        try:

            # ==========================================================
            # CANCEL ENTRY ORDER
            # ==========================================================

            if self.state == "ENTRY_PENDING" and self.entry_order_id:

                resp = self.engine.client.cancelorder(

                    order_id=self.entry_order_id,

                    strategy=STRATEGY
                )

                if resp.get("status") == "success":
                    logger.info(f"ENTRY ORDER CANCELLED {self.entry_order_id}")
                else:
                    logger.error(f"Failed to cancel ENTRY order {self.entry_order_id}: {resp}")

        except Exception:

            logger.exception("ENTRY CANCEL FAILED")

        try:

            # ==========================================================
            # CANCEL TP ORDER
            # ==========================================================

            if self.tp_order_id:

                resp = self.engine.client.cancelorder(

                    order_id=self.tp_order_id,

                    strategy=STRATEGY
                )

                if resp.get("status") == "success":
                    logger.info(f"TP ORDER CANCELLED {self.tp_order_id}")
                else:
                    logger.error(f"Failed to cancel TP order {self.tp_order_id}: {resp}")

        except Exception:

            logger.exception("TP CANCEL FAILED")

        try:

            # ==========================================================
            # IF POSITION OPEN -> MARKET EXIT
            # ==========================================================

            if self.state == "POSITION_OPEN":

                logger.warning( "OPEN POSITION FOUND -> MARKET EXIT")

                self.market_exit()

                if self.exit_order_id:

                    for _ in range(10):

                        resp = self.engine.client.orderstatus( order_id=self.exit_order_id, strategy=STRATEGY)

                        if (resp.get("status") == "success" and resp["data"]["order_status"].lower() == "complete"):
                            break

                        time.sleep(1)

        except Exception:

            logger.exception(
                "POSITION CLOSE FAILED"
            )


    # ==============================================================
    # MAIN STRATEGY LOOP
    # ==============================================================

    def strategy_loop(self):

        while not self.engine.stop_event.is_set():

            self.last_strategy_loop_time = time.time()

            try:

                self.detect_regime()

                if self.state == "ENTRY_PENDING":

                    self.monitor_entry()

                elif self.state == "POSITION_OPEN":

                    self.monitor_position()

                elif self.state == "EXIT_PENDING":

                    self.monitor_market_exit()

                elif (

                    self.state == "NO_POSITION"

                    and self.regime == "RANGE"

                ):
                    
                    ce_signal, ce_z = self.evaluate_ce()

                    pe_signal, pe_z = self.evaluate_pe()

                    if ce_signal and pe_signal:

                        index_return = (
                            self.engine.get_index_df()["close"]
                            .pct_change()
                            .tail(30)
                            .sum()
                        )
                        
                        if index_return < 0:
                            logger.info(f"[ENTRY SIGNAL] LONG CE | Z: {ce_z:.2f}")
                            self.place_entry_order("CE")

                        elif index_return > 0:
                            logger.info(f"[ENTRY SIGNAL] LONG PE | Z: {pe_z:.2f}")
                            self.place_entry_order("PE")
                        
                        elif abs(ce_z) < abs(pe_z):

                            logger.info(f"[ENTRY SIGNAL] LONG PE | Z: {pe_z:.2f}")
                            self.place_entry_order("PE")

                        else:

                            logger.info(f"[ENTRY SIGNAL] LONG CE | Z: {ce_z:.2f}")
                            self.place_entry_order("CE")


                    elif pe_signal:

                        logger.info(f"[ENTRY SIGNAL] LONG PE | Z: {pe_z:.2f}")

                        self.place_entry_order("PE")

                    elif ce_signal:

                        logger.info(f"[ENTRY SIGNAL] LONG CE | Z: {ce_z:.2f}")

                        self.place_entry_order("CE")

            except Exception as e:

                logger.error(f"[STRATEGY ERROR] {e}")

            time.sleep(0.2)

    def get_health_context(self):

        return (
            f"ATM: {self.engine.current_atm}\n"
            f"CE: {self.engine.current_ce_symbol}\n"
            f"PE: {self.engine.current_pe_symbol}\n"
            f"State: {self.state}"
        )

    def _log_health_warning(self, message):

        logger.warning(
            f"[HEALTH WARNING]\n{message}\n\n{self.get_health_context()}"
        )

    def _log_health_critical(self, message):

        logger.critical(
            f"[HEALTH CRITICAL]\n{message}\n\n{self.get_health_context()}"
        )

    def _log_health_summary(self, now):

        index_age = now - self.engine.last_index_tick_time

        ce_age = now - self.engine.last_ce_tick_time

        pe_age = now - self.engine.last_pe_tick_time

        agg_age = now - self.engine.last_aggregation_time

        df_age = now - self.engine.last_df_growth_time

        strategy_age = now - self.last_strategy_loop_time

        regime_age = now - self.last_regime_time

        atm_update_age = now - self.engine.last_atm_update_time

        logger.info(
            "[HEALTH OK]\n\n"
            f"Index Tick Age: {index_age:.1f}s\n"
            f"CE Tick Age: {ce_age:.1f}s\n"
            f"PE Tick Age: {pe_age:.1f}s\n\n"
            f"Aggregation Age: {agg_age:.1f}s\n"
            f"DataFrame Growth Age: {df_age:.1f}s\n\n"
            f"Strategy Age: {strategy_age:.1f}s\n"
            f"Regime Age: {regime_age:.1f}s\n\n"
            f"ATM Update Age: {atm_update_age / 60:.1f}m\n\n"
            f"ATM: {self.engine.current_atm}\n\n"
            f"State: {self.state}\n\n"
            f"Index Rows: {len(self.engine.index_df)}\n"
            f"CE Rows: {len(self.engine.ce_df)}\n"
            f"PE Rows: {len(self.engine.pe_df)}"
        )

    # ==============================================================
    # HEALTH MONITOR
    # ==============================================================

    def health_monitor_loop(self):

        while not self.engine.stop_event.wait(60):

            now = time.time()

            index_age = now - self.engine.last_index_tick_time

            ce_age = now - self.engine.last_ce_tick_time

            pe_age = now - self.engine.last_pe_tick_time

            agg_age = now - self.engine.last_aggregation_time

            df_age = now - self.engine.last_df_growth_time

            strategy_age = now - self.last_strategy_loop_time

            regime_age = now - self.last_regime_time

            if self.state == "POSITION_OPEN":

                position_monitor_age = now - self.last_position_monitor_time

                if position_monitor_age > 10:

                    self._log_health_warning(
                        f"Position monitoring appears stalled\n\nPosition Monitor Age: {position_monitor_age:.1f}s"
                    )

            if index_age > 5:

                self._log_health_warning(
                    f"No index tick received for {index_age:.1f} seconds"
                )

            if ce_age > 10:

                self._log_health_warning(
                    f"No CE tick received for {ce_age:.1f} seconds"
                )

            if pe_age > 10:

                self._log_health_warning(
                    f"No PE tick received for {pe_age:.1f} seconds"
                )

            if agg_age > 10:

                self._log_health_critical("Aggregation loop stalled")

            if df_age > 10:

                self._log_health_critical("No new rows added to dataframes")

            if strategy_age > 10:

                self._log_health_critical("Strategy loop stalled")

            if regime_age > 60:

                self._log_health_warning(
                    f"Regime detection has not executed for 60+ seconds\n\nRegime Age: {regime_age:.1f}s"
                )

            if index_age > 5 and ce_age > 10 and pe_age > 10:

                self._log_health_critical(
                    "Market data stalled across all feeds - websocket/connectivity issue suspected"
                )

            elif index_age > 5 and ce_age <= 10 and pe_age <= 10:

                self._log_health_warning(
                    "Index feed stalled while option feeds remain active"
                )

            elif index_age <= 5 and ce_age > 10 and pe_age > 10:

                self._log_health_critical(
                    "Option feeds stalled - subscription issue suspected"
                )

            if now - self.last_health_summary_time >= 1800:

                self._log_health_summary(now)

                self.last_health_summary_time = now

            self._log_frozen_market_data("index", self.engine.index_df, "close")

            self._log_frozen_market_data("CE", self.engine.ce_df, "mid_close")

            self._log_frozen_market_data("PE", self.engine.pe_df, "mid_close")

    def _log_frozen_market_data(self, label, df, column_name):

        try:

            if df is None or len(df) < 30:
                return

            recent = df[column_name].tail(30)

            if recent.nunique(dropna=True) <= 1:

                self._log_health_warning(
                    f"Frozen {label} market data detected: last 30 close values are unchanged"
                )

        except Exception:

            logger.exception(f"[HEALTH WARNING] Failed frozen-data check for {label}")


# =============================================================================
# ENGINE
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
        # THREAD CONTROL
        # =====================================================================

        self.stop_event = threading.Event()

        self.lock = threading.Lock()

        # =====================================================================
        # CLOCK
        # =====================================================================

        self.current_second = None

        self.current_date = datetime.now().date()

        # =====================================================================
        # RAW TICK BUFFERS
        # =====================================================================

        self.index_ticks = []

        self.ce_ticks = []

        self.pe_ticks = []

        # =====================================================================
        # PREVIOUS CLOSES
        # =====================================================================

        self.prev_index_close = None

        self.prev_ce_close = None

        self.prev_pe_close = None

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
        # OPTION DATAFRAME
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

        self.latest_index_price = None

        self.current_atm = None

        self.current_ce_symbol = None
        self.current_pe_symbol = None

        self.freeze_atm = False

        self.last_index_tick_time = time.time()

        self.last_ce_tick_time = time.time()

        self.last_pe_tick_time = time.time()

        self.last_aggregation_time = time.time()

        self.last_df_growth_time = time.time()

        self.last_atm_update_time = time.time()

        # ==========================================================
        # LIVE LTP CACHE
        # ==========================================================

        self.latest_index_ltp = None
        self.latest_ce_ltp = None
        self.latest_pe_ltp = None

        self.strategy = None

    # =========================================================================
    # START ENGINE
    # =========================================================================

    def start(self):

        logger.info("[INFO] Connecting websocket...")

        self.client.connect()

        # =====================================================================
        # INDEX STREAM
        # =====================================================================

        self.client.subscribe_ltp(

            [
                {
                    "exchange": INDEX_EXCHANGE,
                    "symbol": INDEX_SYMBOL
                }
            ],

            on_data_received=self.on_tick
        )

        logger.info("[INFO] Index subscribed")

        # =====================================================================
        # AGGREGATION THREAD
        # =====================================================================

        threading.Thread(
            target=self.aggregation_loop,
            daemon=True
        ).start()

        logger.info("[INFO] Aggregation thread started")

        # =====================================================================
        # KEEP ALIVE
        # =====================================================================

        while not self.stop_event.is_set():

            time.sleep(1)

    # =========================================================================
    # RESET SESSION
    # =========================================================================

    def reset_session(self):

        logger.info("[INFO] Resetting session")

        with self.lock:

            self.index_df = self.index_df.iloc[0:0]

            self.ce_df = self.ce_df.iloc[0:0]

            self.pe_df = self.pe_df.iloc[0:0]

        self.index_ticks.clear()

        self.ce_ticks.clear()

        self.pe_ticks.clear()

    # =========================================================================
    # CALLBACK
    # =========================================================================

    def on_tick(self, message):

        try:

            symbol = message.get("symbol")

            payload = message.get("data", {})

            # =================================================================
            # EXCHANGE TIMESTAMP
            # =================================================================

            exchange_ts = payload.get("timestamp")

            timestamp = pd.to_datetime(exchange_ts)

            # =================================================================
            # SESSION ROLLOVER
            # =================================================================

            if timestamp.date() != self.current_date:

                self.current_date = timestamp.date()

                self.reset_session()

            # =================================================================
            # INDEX
            # =================================================================

            if symbol == INDEX_SYMBOL:

                self.last_index_tick_time = time.time()

                ltp = float(payload.get("ltp", 0))

                self.latest_index_ltp = ltp
                
                tick = {

                    "timestamp": timestamp,

                    "ltp": ltp
                }

                self.index_ticks.append(tick)

                return

            # =================================================================
            # OPTIONS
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

            # =================================================================
            # MID PRICE
            # =================================================================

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

            logger.debug(f"[TICK] {symbol} | Mid: {mid} | Spread: {spread} | LTP: {ltp}")

            if symbol == self.current_ce_symbol:

                self.last_ce_tick_time = time.time()

                self.latest_ce_ltp = ltp
                self.ce_ticks.append(tick)

            elif symbol == self.current_pe_symbol:

                self.last_pe_tick_time = time.time()

                self.latest_pe_ltp = ltp
                self.pe_ticks.append(tick)

        except Exception as e:

            logger.error(f"[ERROR] Tick Processing: {e}")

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

        self.last_aggregation_time = time.time()

        self.update_atm_contracts()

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

        # =====================================================================
        # NO TICKS CASE
        # =====================================================================

        if len(self.index_ticks) == 0:

            if self.prev_index_close is None:
                return

            row = {

                "timestamp": self.current_second,

                "open": self.prev_index_close,

                "high": self.prev_index_close,

                "low": self.prev_index_close,

                "close": self.prev_index_close
            }

        else:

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

            self.prev_index_close = prices[-1]

            self.latest_index_price = prices[-1]

        with self.lock:

            self.index_df.loc[len(self.index_df)] = row

            self.index_df = self.index_df.iloc[-MAX_ROWS:]

        self.last_df_growth_time = time.time()


    # =========================================================================
    # ATM CALCULATION
    # =========================================================================

    def calculate_atm(self):

        if self.latest_index_price is None:
            return None

        new_atm = int(
            round(self.latest_index_price / 100)
        ) * 100

        # First ATM initialization
        if self.current_atm is None:
            return new_atm

        # Hysteresis: don't switch unless >50 points away
        if abs(
            self.latest_index_price
            - self.current_atm
        ) < 50:

            return self.current_atm

        return new_atm

    # =========================================================================
    # OPTION SYMBOL BUILDER 
    # =========================================================================

    def build_option_symbol(
        self,
        strike,
        option_type
    ):

        return (
            f"SENSEX{EXPIRY}"
            f"{strike}"
            f"{option_type}"
        )

    # =========================================================================
    # UPDATE ATM CONTRACTS  
    # =========================================================================

    def update_atm_contracts(self):

        if self.freeze_atm:
            return

        atm = self.calculate_atm()

        if atm is None:
            return

        if self.current_atm is None:

            self.current_atm = atm

            self.current_ce_symbol = self.build_option_symbol(
                atm,
                "CE"
            )

            self.current_pe_symbol = self.build_option_symbol(
                atm,
                "PE"
            )

            self.client.subscribe_depth(
                [
                    {
                        "exchange": OPTION_EXCHANGE,
                        "symbol": self.current_ce_symbol
                    },
                    {
                        "exchange": OPTION_EXCHANGE,
                        "symbol": self.current_pe_symbol
                    }
                ],
                on_data_received=self.on_tick
            )

            self.last_atm_update_time = time.time()

            logger.info(f"[INITIAL ATM] {self.current_ce_symbol}")

            return

        if atm == self.current_atm:
            return

        logger.info(f"[ATM SWITCH] {self.current_atm} -> {atm}")

        old_instruments = [

            {
                "exchange": OPTION_EXCHANGE,
                "symbol": self.current_ce_symbol
            },

            {
                "exchange": OPTION_EXCHANGE,
                "symbol": self.current_pe_symbol
            }
        ]

        self.current_atm = atm

        self.current_ce_symbol = (
            self.build_option_symbol(
                atm,
                "CE"
            )
        )

        self.current_pe_symbol = (
            self.build_option_symbol(
                atm,
                "PE"
            )
        )

        new_instruments = [

            {
                "exchange": OPTION_EXCHANGE,
                "symbol": self.current_ce_symbol
            },

            {
                "exchange": OPTION_EXCHANGE,
                "symbol": self.current_pe_symbol
            }
        ]

        old_keys = {
            (instrument["exchange"], instrument["symbol"])
            for instrument in old_instruments
        }

        new_keys = {
            (instrument["exchange"], instrument["symbol"])
            for instrument in new_instruments
        }

        to_sub = [
            instrument
            for instrument in new_instruments
            if (instrument["exchange"], instrument["symbol"]) not in old_keys
        ]

        to_unsub = [
            instrument
            for instrument in old_instruments
            if (instrument["exchange"], instrument["symbol"]) not in new_keys
        ]

        if to_sub:

            self.client.subscribe_depth(
                to_sub,
                on_data_received=self.on_tick
            )

        if to_unsub:

            logger.debug(f"Unsubscribing from old instruments: {to_unsub}")

            if self.client.unsubscribe_depth(to_unsub):
                logger.debug(f"Successfully unsubscribed from old instruments: {to_unsub}")

            else:
                logger.error(f"Failed to unsubscribe from old instruments: {to_unsub}")

        self.last_atm_update_time = time.time()

        self.ce_ticks.clear()
        self.pe_ticks.clear()

        self.latest_ce_ltp = None
        self.latest_pe_ltp = None

        with self.lock:

            self.ce_df = self.ce_df.iloc[0:0]

            self.pe_df = self.pe_df.iloc[0:0]

        logger.info(f"[NEW ATM] {self.current_ce_symbol}")

    # =========================================================================
    # OPTION AGGREGATION
    # =========================================================================

    def aggregate_option(
        self,
        tick_buffer,
        df_name,
        option_type
    ):

        # =====================================================================
        # PREVIOUS CLOSE
        # =====================================================================

        prev_close_attr = (
            "prev_ce_close"
            if option_type == "CE"
            else "prev_pe_close"
        )

        prev_close = getattr(
            self,
            prev_close_attr
        )

        # =====================================================================
        # NO TICKS CASE
        # =====================================================================

        if len(tick_buffer) == 0:

            if prev_close is None:
                return

            row = {

                "timestamp": self.current_second,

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

            setattr(
                self,
                prev_close_attr,
                mids[-1]
            )

        with self.lock:

            current_df = getattr(self, df_name)

            current_df.loc[len(current_df)] = row

            current_df = current_df.iloc[-MAX_ROWS:]

            setattr(self, df_name, current_df)

        self.last_df_growth_time = time.time()

    # =========================================================================
    # HEALTH MONITOR
    # =========================================================================

    def _log_frozen_market_data(self, label, df, column_name):

        try:

            if df is None or len(df) < 30:
                return

            recent = df[column_name].tail(30)

            if recent.nunique(dropna=True) <= 1:

                logger.warning(
                    f"[HEALTH WARNING] Frozen {label} market data detected: last 30 close values are unchanged"
                )

        except Exception:

            logger.exception(f"[HEALTH WARNING] Failed frozen-data check for {label}")

    # =========================================================================
    # SAFE DATA ACCESS
    # =========================================================================

    def get_index_df(self):

        with self.lock:

            return self.index_df.copy()

    def get_ce_df(self):

        with self.lock:

            return self.ce_df.copy()

    def get_pe_df(self):

        with self.lock:

            return self.pe_df.copy()

    def shutdown(self):

        logger.warning("=" * 80)
        logger.warning("GRACEFUL SHUTDOWN INITIATED")
        logger.warning("=" * 80)

        self.stop_event.set()

        time.sleep(0.5)

        try:

            # ==========================================================
            # CLOSE STRATEGY POSITIONS
            # ==========================================================

            if self.strategy is not None:

                self.strategy.close_all_strategy_positions()
                self.strategy.reset_trade_state()

        except Exception:

            logger.exception(
                "FAILED DURING POSITION CLEANUP"
            )

        try:

            # ==========================================================
            # UNSUBSCRIBE INDEX
            # ==========================================================

            self.client.unsubscribe_ltp(
                [
                    {
                        "exchange": INDEX_EXCHANGE,
                        "symbol": INDEX_SYMBOL
                    }
                ]
            )

        except Exception:

            logger.exception(
                "INDEX UNSUBSCRIBE FAILED"
            )

        try:

            # ==========================================================
            # UNSUBSCRIBE OPTIONS
            # ==========================================================

            instruments = []

            if self.current_ce_symbol:

                instruments.append(
                    {
                        "exchange": OPTION_EXCHANGE,
                        "symbol": self.current_ce_symbol
                    }
                )

            if self.current_pe_symbol:

                instruments.append(
                    {
                        "exchange": OPTION_EXCHANGE,
                        "symbol": self.current_pe_symbol
                    }
                )

            if instruments:

                self.client.unsubscribe_depth(
                    instruments
                )

        except Exception:

            logger.exception(
                "OPTION UNSUBSCRIBE FAILED"
            )

        try:

            self.client.disconnect()

            logger.info(
                "WEBSOCKET DISCONNECTED"
            )

        except Exception:

            logger.exception(
                "DISCONNECT FAILED"
            )

        logger.warning(
            "SHUTDOWN COMPLETE"
        )

# =============================================================================
# MAIN
# =============================================================================

if __name__ == "__main__":

    engine = MarketDataEngine()

    threading.Thread(
        target=engine.start,
        daemon=True
    ).start()

    strategy = Strategy(engine)

    engine.strategy = strategy

    try:

        strategy.strategy_loop()

    except KeyboardInterrupt:

        logger.warning("CTRL+C RECEIVED. Performing graceful shutdown...")

    except Exception:

        logger.exception("FATAL ERROR. Performing graceful shutdown...")

    finally:

        logger.warning("INITIATING GRACEFUL SHUTDOWN...")
        engine.shutdown()