"""
Flask web app for the ATM Long Straddle Backtester.
Educational framework — not financial advice.
"""

import os
import json
import traceback
from datetime import time, datetime

import numpy as np
import pandas as pd
from flask import Flask, render_template, request, jsonify

from backtester import StrategyConfig, StraddleBacktester

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024  # 100 MB


# =====================================================================
# HELPERS
# =====================================================================

def _t(s: str) -> time:
    """Parse 'HH:MM' string to time object."""
    h, m = s.split(':')
    return time(int(h), int(m))


def parse_config(form) -> StrategyConfig:
    return StrategyConfig(
        entry_start=_t(form.get('entry_start', '9:45')),
        entry_end=_t(form.get('entry_end', '12:30')),
        time_stop=_t(form.get('time_stop', '14:00')),
        dema_period=int(form.get('dema_period', 20)),
        rsi_period=int(form.get('rsi_period', 14)),
        macd_fast=int(form.get('macd_fast', 12)),
        macd_slow=int(form.get('macd_slow', 26)),
        macd_signal=int(form.get('macd_signal', 9)),
        vwap_proximity_pct=float(form.get('vwap_proximity_pct', 0.15)),
        dema_slope_threshold=float(form.get('dema_slope_threshold', 0.05)),
        dema_slope_lookback=int(form.get('dema_slope_lookback', 6)),
        rsi_lower=float(form.get('rsi_lower', 45)),
        rsi_upper=float(form.get('rsi_upper', 55)),
        macd_hist_threshold=float(form.get('macd_hist_threshold', 2.0)),
        profit_target_pct=float(form.get('profit_target_pct', 0.27)),
        stop_loss_pct=float(form.get('stop_loss_pct', 0.33)),
        no_move_minutes=int(form.get('no_move_minutes', 45)),
        no_move_threshold_pct=float(form.get('no_move_threshold_pct', 0.30)),
        brokerage_per_order=float(form.get('brokerage_per_order', 20.0)),
        slippage_pct=float(form.get('slippage_pct', 0.005)),
        lot_size=int(form.get('lot_size', 50)),
        capital=float(form.get('capital', 200000)),
    )


class _NpEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, (np.integer,)): return int(obj)
        if isinstance(obj, (np.floating,)): return float(obj)
        if isinstance(obj, np.ndarray): return obj.tolist()
        if isinstance(obj, pd.Timestamp): return obj.isoformat()
        if isinstance(obj, datetime): return obj.isoformat()
        return super().default(obj)


def df_to_records(df: pd.DataFrame) -> list:
    records = []
    for _, row in df.iterrows():
        r = {}
        for k, v in row.items():
            if pd.isna(v) if not isinstance(v, str) else False:
                r[k] = None
            elif isinstance(v, pd.Timestamp):
                r[k] = v.strftime('%Y-%m-%d %H:%M')
            elif isinstance(v, (np.integer,)):
                r[k] = int(v)
            elif isinstance(v, (np.floating,)):
                r[k] = float(v)
            else:
                r[k] = v
        records.append(r)
    return records


# =====================================================================
# ROUTES
# =====================================================================

@app.route('/')
def index():
    return render_template('index.html')


@app.route('/api/run', methods=['POST'])
def run_backtest():
    try:
        spot_file = request.files.get('spot_file')
        options_file = request.files.get('options_file')

        if not spot_file or not options_file:
            return jsonify({'error': 'Both spot and options CSV files are required.'}), 400

        cfg = parse_config(request.form)

        expiry_raw = request.form.get('expiry_dates', '').strip()
        if not expiry_raw:
            return jsonify({'error': 'At least one expiry date is required.'}), 400
        expiry_dates = [pd.Timestamp(d.strip()) for d in expiry_raw.splitlines() if d.strip()]

        spot_df = pd.read_csv(spot_file, parse_dates=['timestamp']).set_index('timestamp')
        options_df = pd.read_csv(options_file, parse_dates=['timestamp'])

        required_spot = {'open', 'high', 'low', 'close', 'volume'}
        required_opt = {'timestamp', 'strike', 'option_type', 'close'}
        missing_spot = required_spot - set(spot_df.columns)
        missing_opt = required_opt - set(options_df.columns)
        if missing_spot:
            return jsonify({'error': f'Spot CSV missing columns: {missing_spot}'}), 400
        if missing_opt:
            return jsonify({'error': f'Options CSV missing columns: {missing_opt}'}), 400

        bt = StraddleBacktester(spot_df, options_df, expiry_dates, cfg)
        results_df = bt.run()

        if results_df.empty:
            return jsonify({'error': 'No trades generated. Relax your entry filters or check data coverage.'}), 400

        metrics = bt.compute_metrics(results_df)
        trades = df_to_records(results_df)

        # Equity curve
        sorted_df = results_df.sort_values('entry_time')
        equity = sorted_df['pnl'].cumsum().tolist()
        eq_labels = sorted_df['entry_time'].dt.strftime('%Y-%m-%d').tolist()

        # Monthly P&L breakdown
        sorted_df['month'] = sorted_df['entry_time'].dt.to_period('M').astype(str)
        monthly = sorted_df.groupby('month')['pnl'].sum().reset_index()
        monthly_labels = monthly['month'].tolist()
        monthly_values = monthly['pnl'].round(2).tolist()

        payload = {
            'metrics': metrics,
            'trades': trades,
            'equity_curve': {'labels': eq_labels, 'values': equity},
            'monthly_pnl': {'labels': monthly_labels, 'values': monthly_values},
        }
        return app.response_class(
            response=json.dumps(payload, cls=_NpEncoder),
            mimetype='application/json'
        )

    except Exception as exc:
        return jsonify({'error': str(exc), 'traceback': traceback.format_exc()}), 500


@app.route('/api/sample-data')
def sample_data():
    """Return sample CSV content strings so users can test without real data."""
    spot_rows = [
        'timestamp,open,high,low,close,volume',
    ]
    opt_rows = [
        'timestamp,strike,option_type,close',
    ]
    rng = pd.date_range('2024-01-18 09:15', periods=78, freq='5min')
    spot = 21800.0
    import random, math
    random.seed(42)
    for ts in rng:
        o = spot
        c = spot + random.gauss(0, 15)
        h = max(o, c) + abs(random.gauss(0, 5))
        l = min(o, c) - abs(random.gauss(0, 5))
        v = random.randint(50000, 200000)
        spot_rows.append(f'{ts},{o:.2f},{h:.2f},{l:.2f},{c:.2f},{v}')
        atm = round(c / 50) * 50
        ce_p = max(1, (atm - c) + abs(random.gauss(80, 10)))
        pe_p = max(1, (c - atm) + abs(random.gauss(80, 10)))
        opt_rows.append(f'{ts},{atm},CE,{ce_p:.2f}')
        opt_rows.append(f'{ts},{atm},PE,{pe_p:.2f}')
        spot = c

    return jsonify({
        'spot_csv': '\n'.join(spot_rows),
        'options_csv': '\n'.join(opt_rows),
        'expiry_dates': '2024-01-18',
    })


# =====================================================================
# ENTRY
# =====================================================================
if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=os.environ.get('FLASK_DEBUG', 'false').lower() == 'true')
