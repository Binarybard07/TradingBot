import requests
import pandas as pd
import dotenv
import os
import json
import logging

dotenv.load_dotenv()

# ==============================
# CONFIG
# ==============================

API_KEY = os.getenv("BROKER_API_KEY")
CLIENT_CODE = os.getenv("CLIENT_CODE")
PIN = os.getenv("PIN")
TOTP_SECRET = os.getenv("TOTP_SECRET")

LOGIN_URL = "https://apiconnect.angelone.in/rest/auth/angelbroking/user/v1/loginByPassword"
REFRESH_URL = "https://apiconnect.angelone.in/rest/auth/angelbroking/jwt/v1/generateTokens"
BROKERAGE_URL = "https://apiconnect.angelone.in/rest/secure/angelbroking/brokerage/v1/estimateCharges"

CLIENT_LOCAL_IP = "127.0.0.1"
CLIENT_PUBLIC_IP = "YOUR_PUBLIC_IP"
MAC_ADDRESS = "YOUR_MAC"

TOKEN_FILE = "angel_tokens.json"

# ==============================
# LOGGING SETUP
# ==============================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.StreamHandler()
    ]
)

logger = logging.getLogger(__name__)


# ==============================
# AUTH CLASS
# ==============================

class AngelAuth:
    def __init__(self):
        self.jwt_token = None
        self.refresh_token = None
        self.feed_token = None
        self._load_tokens()

    # --------------------------
    # TOKEN STORAGE
    # --------------------------

    def _load_tokens(self):
        if os.path.exists(TOKEN_FILE):
            try:
                with open(TOKEN_FILE, "r") as f:
                    data = json.load(f)
                    self.jwt_token = data.get("jwt_token")
                    self.refresh_token = data.get("refresh_token")
                    self.feed_token = data.get("feed_token")
                logger.info("Loaded existing tokens from file.")
            except Exception as e:
                logger.error(f"Failed to load tokens: {e}")

    def _save_tokens(self):
        try:
            with open(TOKEN_FILE, "w") as f:
                json.dump({
                    "jwt_token": self.jwt_token,
                    "refresh_token": self.refresh_token,
                    "feed_token": self.feed_token
                }, f)
            logger.info("Tokens saved successfully.")
        except Exception as e:
            logger.error(f"Failed to save tokens: {e}")

    # --------------------------
    # AUTH METHODS
    # --------------------------

    def login(self):
        logger.info("Attempting fresh login...")

        payload = {
            "clientcode": CLIENT_CODE,
            "password": PIN,
            "totp": TOTP_SECRET
        }

        response = requests.post(LOGIN_URL, json=payload, headers=self._base_headers())
        data = response.json()

        if not data.get("status"):
            logger.error(f"Login failed: {data.get('message')}")
            raise Exception(data.get("message"))

        self.jwt_token = data["data"]["jwtToken"]
        self.refresh_token = data["data"]["refreshToken"]
        self.feed_token = data["data"]["feedToken"]

        self._save_tokens()
        logger.info("Login successful.")

    def refresh(self):
        logger.info("Attempting token refresh...")

        payload = {"refreshToken": self.refresh_token}

        response = requests.post(REFRESH_URL, json=payload, headers=self._base_headers())
        data = response.json()

        if not data.get("status"):
            logger.error(f"Refresh failed: {data.get('message')}")
            raise Exception(data.get("message"))

        self.jwt_token = data["data"]["jwtToken"]
        self.refresh_token = data["data"]["refreshToken"]
        self.feed_token = data["data"]["feedToken"]

        self._save_tokens()
        logger.info("Token refreshed successfully.")

    # --------------------------
    # HEADERS
    # --------------------------

    def _base_headers(self):
        return {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-UserType": "USER",
            "X-SourceID": "WEB",
            "X-ClientLocalIP": CLIENT_LOCAL_IP,
            "X-ClientPublicIP": CLIENT_PUBLIC_IP,
            "X-MACAddress": MAC_ADDRESS,
            "X-PrivateKey": API_KEY
        }

    def auth_headers(self):
        headers = self._base_headers()
        headers["Authorization"] = f"Bearer {self.jwt_token}"
        return headers


# ==============================
# BROKERAGE CALL
# ==============================

def call_brokerage_api(auth, orders):

    payload = {"orders": orders}

    response = requests.post(
        BROKERAGE_URL,
        json=payload,
        headers=auth.auth_headers()
    )

    # If JWT expired
    if response.status_code in [401, 403]:
        logger.warning("JWT expired. Trying refresh...")
        try:
            auth.refresh()
        except Exception:
            logger.warning("Refresh failed. Performing fresh login...")
            auth.login()

        response = requests.post(
            BROKERAGE_URL,
            json=payload,
            headers=auth.auth_headers()
        )

    logger.info(f"Brokerage API Status Code: {response.status_code}")

    data = response.json()

    if not data.get("status"):
        logger.error(f"Brokerage API error code: {data.get('errorcode')} {data.get('message')}")
        raise Exception(data.get("message"))

    return data["data"]["charges"]


# ==============================
# CSV PROCESSING
# ==============================

def process_trades(input_csv, output_csv):

    auth = AngelAuth()

    if not auth.jwt_token:
        auth.login()

    df = pd.read_csv(input_csv)
    logger.info(f"Loaded {len(df)} trades from CSV.")

    orders = []
    for _, row in df.iterrows():
        orders.append({
            "product_type": row["Product"],
            "transaction_type": row["Action"],
            "quantity": str(row["Qty"]),
            "price": str(row["Price"]),
            "exchange": row["Exchange"],
            "symbol_name": row["Symbol"],
            "token": str(row["Token"])
        })

    charges_data = []

    for order in orders:
        try:
            charge = call_brokerage_api(auth, [order])
            charges_data.append(charge[0])
        except Exception as e:
            logger.error(f"Failed for order {order['symbol_name']}: {e}")
            charges_data.append({"total_charges": 0})

    df["Charges"] = charges_data[0]["total_charges"]
    df["TradeValue"] = df["Qty"] * df["Price"]

    buy_value = df[df["Action"] == "BUY"]["TradeValue"].sum()
    sell_value = df[df["Action"] == "SELL"]["TradeValue"].sum()

    gross_pnl = sell_value - buy_value
    total_charges = df["Charges"].sum()
    net_pnl = gross_pnl - total_charges

    df["GrossPnL"] = gross_pnl
    df["TotalCharges"] = total_charges
    df["NetPnL"] = net_pnl

    df.to_csv(output_csv, index=False)

    logger.info("Processing complete.")
    logger.info(f"Gross PnL     : {gross_pnl}")
    logger.info(f"Total Charges : {total_charges}")
    logger.info(f"Net PnL       : {net_pnl}")


# ==============================
# MAIN
# ==============================

if __name__ == "__main__":

    input_csv = "C:\\Users\\Jenish\\Desktop\\Trading Bot\\TradeBooks\\tradebook_2026-02-11.csv"
    output_csv = f"{input_csv.split('.')[0]}_with_charges.csv"

    process_trades(input_csv=input_csv, output_csv=output_csv)
