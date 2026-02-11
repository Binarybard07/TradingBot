import pandas as pd


def calculate_single_order_charges(row):
    """
    Calculates charges for a single NSE options order.
    """
    turnover = row["Trade Value"]
    side = row["Action"].upper()

    brokerage = 20.0

    exchange_txn = 0.0003503 * turnover
    sebi = 0.000001 * turnover

    stt = 0.0
    stamp = 0.0

    if side == "BUY":
        stamp = 0.00003 * turnover          # 0.003%
    elif side == "SELL":
        stt = 0.001 * turnover              # 0.1%

    gst = 0.18 * (brokerage + exchange_txn + sebi)

    total = brokerage + exchange_txn + sebi + stt + stamp + gst

    return total


def process_csv(input_file, output_file):
    df = pd.read_csv(input_file)

    # --- Calculate per-order charges ---
    df["charges"] = df.apply(calculate_single_order_charges, axis=1)

    # --- Gross PnL ---
    total_sell = df[df["Action"] == "SELL"]["Trade Value"].sum()
    total_buy = df[df["Action"] == "BUY"]["Trade Value"].sum()
    gross_pnl = total_sell - total_buy

    # --- Total Charges ---
    total_charges = df["charges"].sum()

    # --- Net PnL ---
    net_pnl = gross_pnl - total_charges

    # --- Append summary rows ---
    summary_rows = pd.DataFrame([
        {col: "" for col in df.columns},
        {"Symbol": "GROSSPNL", "charges": gross_pnl},
        {"Symbol": "TOTALCHARGES", "charges": total_charges},
        {"Symbol": "NETPNL", "charges": net_pnl},
    ])

    df_final = pd.concat([df, summary_rows], ignore_index=True)

    df_final.to_csv(output_file, index=False)


# -------- RUN --------
if __name__ == "__main__":
    input_csv_path = "C:\\Users\\Jenish\\Desktop\\Trading Bot\\TradeBooks\\tradebook_2026-02-11.csv"
    output_csv = f"{input_csv_path.split('.')[0]}_with_charges.csv"
    process_csv(input_csv_path, output_csv)
