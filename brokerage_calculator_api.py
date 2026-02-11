import ast
from flask import Flask, request, jsonify
import pandas as pd

app = Flask(__name__)

def calculate_single_order_charges(row):

    turnover = row["trade_value"]
    side = row["action"].upper()

    brokerage = 20.0
    exchange_txn = 0.0003503 * turnover
    sebi = 0.000001 * turnover

    stt = 0.0
    stamp = 0.0

    if side == "BUY":
        stamp = 0.00003 * turnover
    elif side == "SELL":
        stt = 0.001 * turnover

    gst = 0.18 * (brokerage + exchange_txn + sebi)

    total = brokerage + exchange_txn + sebi + stt + stamp + gst

    return total


@app.route("/process_tradebook", methods=["POST"])
def process_tradebook():

    data = request.get_json(force=True)
    trades = data.get("trades", [])

    # Convert string → list if needed
    if isinstance(trades, str):
        try:
            trades = ast.literal_eval(trades)
        except:
            trades = []

    # 🔥 Fallback if no trades
    if not trades or len(trades) == 0:
        message = f"""
📊 TODAY'S ({pd.Timestamp.now().strftime('%d-%m-%Y')}) TRADE SUMMARY

No trades executed today.

Net PnL: ₹ 0
Total Charges: ₹ 0
"""
        return jsonify({"message": message})

    # Normal processing
    df = pd.DataFrame.from_records(trades)

    if df.empty:
        message = f"""
📊 TODAY'S ({pd.Timestamp.now().strftime('%d-%m-%Y')}) TRADE SUMMARY

No trades executed today.

Net PnL: ₹ 0
Total Charges: ₹ 0
"""
        return jsonify({"message": message})

    # Calculate charges
    df["charges"] = df.apply(calculate_single_order_charges, axis=1)

    total_sell = df[df["action"] == "SELL"]["trade_value"].sum()
    total_buy = df[df["action"] == "BUY"]["trade_value"].sum()

    gross_pnl = total_sell - total_buy
    total_charges = df["charges"].sum()
    net_pnl = gross_pnl - total_charges

    message = f"""
📊 TODAY'S ({pd.Timestamp.now().strftime('%d-%m-%Y')}) TRADE SUMMARY

Net PnL: ₹ {round(net_pnl,2)}
Gross PnL: ₹ {round(gross_pnl,2)}
Total Charges: ₹ {round(total_charges,2)}

Total Trades: {len(df)}
Total Buy Trades: {len(df[df["action"] == "BUY"])}
Total Sell Trades: {len(df[df["action"] == "SELL"])}
"""

    return jsonify({"message": message})



if __name__ == "__main__":
    print("Brokerage Calculator Bot is running.")
    app.run(port=6000)
