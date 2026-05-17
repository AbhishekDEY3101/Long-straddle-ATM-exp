"""
Expiry-Day ATM Long Straddle Backtester — core logic.
Educational framework — not financial advice.
"""

import pandas as pd
import numpy as np
from dataclasses import dataclass, field
from datetime import time
from typing import Optional, List
import warnings
warnings.filterwarnings('ignore')


# =====================================================================
# CONFIG
# =====================================================================
@dataclass
class StrategyConfig:
    entry_start: time = time(9, 45)
    entry_end: time = time(12, 30)
    time_stop: time = time(14, 0)

    dema_period: int = 20
    rsi_period: int = 14
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9

    vwap_proximity_pct: float = 0.15
    dema_slope_threshold: float = 0.05
    dema_slope_lookback: int = 6
    rsi_lower: float = 45
    rsi_upper: float = 55
    macd_hist_threshold: float = 2.0

    profit_target_pct: float = 0.27
    stop_loss_pct: float = 0.33
    no_move_minutes: int = 45
    no_move_threshold_pct: float = 0.30

    brokerage_per_order: float = 20.0
    slippage_pct: float = 0.005
    lot_size: int = 50
    capital: float = 200_000


# =====================================================================
# INDICATORS
# =====================================================================
def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()

def dema(s: pd.Series, n: int) -> pd.Series:
    e1 = ema(s, n)
    return 2 * e1 - ema(e1, n)

def vwap(df: pd.DataFrame) -> pd.Series:
    tp = (df['high'] + df['low'] + df['close']) / 3
    pv = tp * df['volume']
    grp = df.index.date
    cum_pv = pd.Series(pv.values, index=df.index).groupby(grp).cumsum()
    cum_v = pd.Series(df['volume'].values, index=df.index).groupby(grp).cumsum()
    return cum_pv / cum_v

def rsi(s: pd.Series, n: int = 14) -> pd.Series:
    d = s.diff()
    gain = d.clip(lower=0).ewm(alpha=1/n, adjust=False).mean()
    loss = (-d.clip(upper=0)).ewm(alpha=1/n, adjust=False).mean()
    rs = gain / loss
    return 100 - (100 / (1 + rs))

def macd(s: pd.Series, fast=12, slow=26, signal=9):
    line = ema(s, fast) - ema(s, slow)
    sig = ema(line, signal)
    return line, sig, line - sig

def classical_pivots(h, l, c) -> dict:
    pp = (h + l + c) / 3
    return {
        'PP': pp,
        'R1': 2*pp - l, 'S1': 2*pp - h,
        'R2': pp + (h - l), 'S2': pp - (h - l),
        'R3': h + 2*(pp - l), 'S3': l - 2*(h - pp),
    }


# =====================================================================
# DATA PREP
# =====================================================================
def add_indicators(spot_df: pd.DataFrame, cfg: StrategyConfig) -> pd.DataFrame:
    df = spot_df.copy()
    df['vwap'] = vwap(df)
    df['dema'] = dema(df['close'], cfg.dema_period)
    df['dema_slope_pct'] = (df['dema'].pct_change(cfg.dema_slope_lookback) * 100).abs()
    df['rsi'] = rsi(df['close'], cfg.rsi_period)
    line, sig, hist = macd(df['close'], cfg.macd_fast, cfg.macd_slow, cfg.macd_signal)
    df['macd'], df['macd_signal'], df['macd_hist'] = line, sig, hist
    df['vwap_dist_pct'] = ((df['close'] - df['vwap']) / df['vwap']).abs() * 100
    return df

def build_options_lookup(options_df: pd.DataFrame) -> dict:
    return options_df.set_index(['timestamp', 'strike', 'option_type'])['close'].to_dict()

def get_atm_strike(spot: float, step: int = 50) -> int:
    return int(round(spot / step) * step)

def get_opt(lookup: dict, ts, strike: int, otype: str) -> Optional[float]:
    return lookup.get((ts, strike, otype))


# =====================================================================
# TRADE OBJECT
# =====================================================================
@dataclass
class StraddleTrade:
    entry_time: pd.Timestamp
    strike: int
    ce_entry: float
    pe_entry: float
    entry_spot: float
    exit_time: Optional[pd.Timestamp] = None
    ce_exit: Optional[float] = None
    pe_exit: Optional[float] = None
    exit_spot: Optional[float] = None
    exit_reason: Optional[str] = None

    @property
    def entry_prem(self): return self.ce_entry + self.pe_entry

    @property
    def exit_prem(self):
        if self.ce_exit is None: return None
        return self.ce_exit + self.pe_exit

    def pnl(self, lot, slip_pct, brokerage):
        if self.exit_prem is None: return 0
        gross = (self.exit_prem - self.entry_prem) * lot
        slip = (self.entry_prem + self.exit_prem) * slip_pct * lot
        return gross - slip - 4 * brokerage


# =====================================================================
# BACKTESTER
# =====================================================================
class StraddleBacktester:
    def __init__(self, spot_df, options_df, expiry_dates, cfg: StrategyConfig):
        self.cfg = cfg
        self.spot = add_indicators(spot_df, cfg)
        self.opt_lookup = build_options_lookup(options_df)
        if not isinstance(expiry_dates[0], (pd.Timestamp,)):
            self.expiry_dates = pd.to_datetime(expiry_dates).date.tolist()
        else:
            self.expiry_dates = [d.date() for d in expiry_dates]
        self.trades: List[StraddleTrade] = []

    def _entry_ok(self, row) -> bool:
        if not (self.cfg.entry_start <= row.name.time() <= self.cfg.entry_end):
            return False
        if pd.isna(row['vwap']) or pd.isna(row['rsi']) or pd.isna(row['dema_slope_pct']):
            return False
        return (
            row['vwap_dist_pct'] <= self.cfg.vwap_proximity_pct
            and row['dema_slope_pct'] <= self.cfg.dema_slope_threshold
            and self.cfg.rsi_lower <= row['rsi'] <= self.cfg.rsi_upper
            and abs(row['macd_hist']) <= self.cfg.macd_hist_threshold
        )

    def _check_exit(self, trade, ts, row, ce, pe) -> Optional[str]:
        if ce is None or pe is None: return None
        cur = ce + pe
        chg = (cur - trade.entry_prem) / trade.entry_prem
        if chg >= self.cfg.profit_target_pct: return 'profit_target'
        if chg <= -self.cfg.stop_loss_pct: return 'stop_loss'
        if ts.time() >= self.cfg.time_stop: return 'time_stop'
        mins = (ts - trade.entry_time).total_seconds() / 60
        if mins >= self.cfg.no_move_minutes:
            move = abs((row['close'] - trade.entry_spot) / trade.entry_spot) * 100
            if move < self.cfg.no_move_threshold_pct:
                return 'no_move'
        return None

    def run(self):
        self.trades = []
        for expiry in self.expiry_dates:
            day = self.spot[self.spot.index.date == expiry]
            if day.empty: continue
            active = None
            for ts, row in day.iterrows():
                if active is not None:
                    ce = get_opt(self.opt_lookup, ts, active.strike, 'CE')
                    pe = get_opt(self.opt_lookup, ts, active.strike, 'PE')
                    reason = self._check_exit(active, ts, row, ce, pe)
                    if reason:
                        active.exit_time, active.exit_reason = ts, reason
                        active.ce_exit, active.pe_exit = ce, pe
                        active.exit_spot = row['close']
                        self.trades.append(active)
                        active = None
                    continue
                if self._entry_ok(row):
                    strike = get_atm_strike(row['close'])
                    ce = get_opt(self.opt_lookup, ts, strike, 'CE')
                    pe = get_opt(self.opt_lookup, ts, strike, 'PE')
                    if ce and pe:
                        active = StraddleTrade(ts, strike, ce, pe, row['close'])
            if active is not None:
                ts, row = day.index[-1], day.iloc[-1]
                active.exit_time = ts
                active.ce_exit = get_opt(self.opt_lookup, ts, active.strike, 'CE') or 0
                active.pe_exit = get_opt(self.opt_lookup, ts, active.strike, 'PE') or 0
                active.exit_spot = row['close']
                active.exit_reason = 'eod'
                self.trades.append(active)
        return self.to_dataframe()

    def to_dataframe(self) -> pd.DataFrame:
        if not self.trades:
            return pd.DataFrame()
        rows = []
        for t in self.trades:
            rows.append({
                'entry_time': t.entry_time,
                'exit_time': t.exit_time,
                'strike': t.strike,
                'entry_prem': round(t.entry_prem, 2),
                'exit_prem': round(t.exit_prem, 2) if t.exit_prem else None,
                'entry_spot': round(t.entry_spot, 2),
                'exit_spot': round(t.exit_spot, 2) if t.exit_spot else None,
                'exit_reason': t.exit_reason,
                'pnl': round(t.pnl(self.cfg.lot_size, self.cfg.slippage_pct, self.cfg.brokerage_per_order), 2),
                'duration_min': round((t.exit_time - t.entry_time).total_seconds() / 60, 1),
            })
        return pd.DataFrame(rows)

    def compute_metrics(self, df: pd.DataFrame) -> dict:
        if df.empty:
            return {}
        wins = df[df['pnl'] > 0]
        losses = df[df['pnl'] <= 0]
        n = len(df)
        wr = len(wins) / n * 100 if n else 0
        pf = (wins['pnl'].sum() / abs(losses['pnl'].sum())
              if len(losses) and losses['pnl'].sum() != 0 else None)
        cum = df.sort_values('entry_time')['pnl'].cumsum()
        dd = (cum - cum.cummax()).min()
        total_pnl = df['pnl'].sum()
        return {
            'total_trades': n,
            'win_rate': round(wr, 1),
            'total_pnl': round(total_pnl, 2),
            'avg_win': round(wins['pnl'].mean(), 2) if len(wins) else 0,
            'avg_loss': round(losses['pnl'].mean(), 2) if len(losses) else 0,
            'profit_factor': round(pf, 2) if pf is not None else None,
            'max_drawdown': round(dd, 2),
            'return_on_capital': round(total_pnl / self.cfg.capital * 100, 2),
            'winning_trades': len(wins),
            'losing_trades': len(losses),
            'avg_duration_min': round(df['duration_min'].mean(), 1),
            'exit_reasons': df['exit_reason'].value_counts().to_dict(),
        }
