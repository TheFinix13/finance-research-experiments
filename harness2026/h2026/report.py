"""Report object: trades, R, intervals, drawdown, costs, validation figures, N."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .engine import Trade
from .stats import block_bootstrap_mean, max_drawdown


def trades_frame(trades: list[Trade]) -> pd.DataFrame:
    cols = [f for f in Trade.__dataclass_fields__]
    if not trades:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame([{c: getattr(t, c) for c in cols} for t in trades])
    df["exit_dt"] = pd.to_datetime(df["exit_time"], unit="s", utc=True)
    df["entry_dt"] = pd.to_datetime(df["entry_time"], unit="s", utc=True)
    return df.sort_values(["exit_time", "symbol"]).reset_index(drop=True)


@dataclass
class Report:
    study_id: str
    strategy_id: str
    params: dict
    instruments: list[str]
    timeframe: str
    n_trials_study: int
    n_trials_all: int
    n_trades: int
    gross_mean_R: float
    net_mean_R: float
    net_ci: tuple[float, float]
    gross_ci: tuple[float, float]
    sd_R: float
    t_stat: float
    hit_rate: float
    breakeven_win_rate_net: float
    breakeven_win_rate_gross: float
    avg_win_R: float
    avg_loss_R: float
    profit_factor: float
    max_dd_R: float
    max_dd_usd: float
    years_positive: int
    years_total: int
    cost_R_per_trade: dict
    cost_usd_total: dict
    refusals: dict
    deflated_sharpe: dict
    pbo: dict
    gate: dict
    controls: list[dict]
    cost_source: str
    spans: list[dict]
    touched_sealed: bool
    risk_usd: float
    per_symbol: dict
    net_mean_R_swap_lo: float = float('nan')
    notes: list[str] = field(default_factory=list)
    trades: pd.DataFrame | None = field(default=None, repr=False)

    # ------------------------------------------------------------------ text
    def to_text(self) -> str:
        f = lambda x, d=3: "n/a" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{x:.{d}f}"
        L = []
        L.append("=" * 78)
        L.append(f"REPORT  study={self.study_id}  strategy={self.strategy_id}  tf={self.timeframe}")
        L.append(f"params={json.dumps(self.params, sort_keys=True)}  instruments={','.join(self.instruments)}")
        L.append("-" * 78)
        ng = self.deflated_sharpe.get("n_trials")
        L.append(f"N TRIALS (this study) = {self.n_trials_study}   "
                 f"N TRIALS (whole ledger) = {self.n_trials_all}   "
                 f"N TRIALS (comparable group used for deflation) = {ng}")
        L.append(self.gate.get("summary", f"gate: {self.gate}"))
        L.append("sealed bars touched: " + ("YES" if self.touched_sealed else "no"))
        for s in self.spans:
            L.append(f"  data {s['symbol']}: {s['first'][:10]} to {s['last'][:10]} "
                     f"({s['n_bars']} bars, sha256 {s['sha256'][:10]})")
        L.append(self.cost_source)
        L.append("-" * 78)
        L.append(f"trades: {self.n_trades}   risk per trade: {self.risk_usd:g} USD   "
                 f"refused: {self.refusals or 'none'}")
        L.append(f"GROSS mean R {f(self.gross_mean_R)}  [{f(self.gross_ci[0])}, {f(self.gross_ci[1])}] (95% block bootstrap)")
        L.append(f"NET   mean R {f(self.net_mean_R)}  [{f(self.net_ci[0])}, {f(self.net_ci[1])}]   "
                 f"sd {f(self.sd_R)}   t {f(self.t_stat, 2)}")
        L.append(f"swap timing bound: net mean R {f(self.net_mean_R)} with in-bar exits at bar close; "
                 f"{f(self.net_mean_R_swap_lo)} with them at bar open (true value lies between)")
        c = self.cost_R_per_trade
        L.append(f"cost per trade in R: spread {f(c.get('spread'))}  slippage {f(c.get('slippage'))}  "
                 f"swap {f(c.get('swap'))}  commission {f(c.get('commission'))}  "
                 f"total {f(c.get('total'))}")
        u = self.cost_usd_total
        L.append(f"cost in USD (sum): spread {f(u.get('spread'), 2)}  slippage {f(u.get('slippage'), 2)}  "
                 f"swap {f(u.get('swap'), 2)}  commission {f(u.get('commission'), 2)}")
        L.append(f"hit rate {f(self.hit_rate * 100 if np.isfinite(self.hit_rate) else self.hit_rate, 1)}%   "
                 f"break-even win rate: gross {f(self.breakeven_win_rate_gross * 100, 1)}%  "
                 f"net of costs {f(self.breakeven_win_rate_net * 100, 1)}%   "
                 f"avg win {f(self.avg_win_R)} R  avg loss {f(self.avg_loss_R)} R  PF {f(self.profit_factor, 2)}")
        L.append(f"max drawdown (closed trades): {f(self.max_dd_R, 2)} R = {f(self.max_dd_usd, 2)} USD   "
                 f"years positive: {self.years_positive} of {self.years_total}")
        d = self.deflated_sharpe
        L.append(f"deflated Sharpe, comparable trials only (same timeframe, universe, span, cost "
                 f"contract; N={d.get('n_trials')}): {f(d.get('dsr'))}   "
                 f"per-day Sharpe {f(d.get('sharpe_per_obs'), 4)}   var across trials {f(d.get('var_sharpe'), 6)}"
                 + (f"   [{d['note']}]" if d.get("note") else ""))
        pg = d.get("programme") or {}
        if pg:
            L.append(f"  sensitivity, whole programme pooled (N={pg.get('n_trials')}, not comparable "
                     f"trials): {f(pg.get('dsr'))}")
        p = self.pbo
        L.append(f"probability of backtest overfitting: {f(p.get('pbo'), 2)} over "
                 f"{p.get('n_configs', 0)} configurations" + (f" [{p['note']}]" if p.get("note") else ""))
        L.append("-" * 78)
        L.append("controls (mean net R over runs [2.5%, 97.5%]; p_ge = share of runs >= strategy)")
        for k in self.controls:
            short = k["mean_trades_per_run"] < 0.8 * self.n_trades
            L.append(f"  {k['control']:<28} runs {k['n_runs']:>4}  mean {f(k['mean_R'])} "
                     f"[{f(k['lo'])}, {f(k['hi'])}]   strategy {f(k['strategy_mean_R'])}   "
                     f"p_ge {f(k['p_ge'], 3)}   trades/run {f(k['mean_trades_per_run'], 1)}"
                     + ("  <- TRADE COUNT BELOW THE STRATEGY'S: not like for like" if short else ""))
        if not self.controls:
            L.append("  (not run)")
        L.append("-" * 78)
        for s, v in self.per_symbol.items():
            L.append(f"  {s}: n {v['n']}  net mean R {f(v['net_mean_R'])}  gross {f(v['gross_mean_R'])}")
        for n in self.notes:
            L.append("note: " + n)
        L.append("=" * 78)
        return "\n".join(L)

    def to_dict(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k != "trades"}
        return json.loads(json.dumps(d, default=lambda o: None if (isinstance(o, float)
                                                                    and not np.isfinite(o)) else str(o)))


def build_report(*, study_id: str, strategy_id: str, params: dict, instruments: list[str],
                 timeframe: str, trades: list[Trade], n_trials_study: int, n_trials_all: int,
                 refusals: dict, deflated: dict, pbo: dict, gate: dict, controls: list[dict],
                 cost_source: str, spans: list[dict], touched_sealed: bool, risk_usd: float,
                 block: int = 10, n_boot: int = 5000, seed: int = 0,
                 notes: list[str] | None = None) -> Report:
    df = trades_frame(trades)
    n = len(df)
    nan = float("nan")
    if n == 0:
        return Report(study_id, strategy_id, params, instruments, timeframe, n_trials_study,
                      n_trials_all, 0, nan, nan, (nan, nan), (nan, nan), nan, nan, nan, nan, nan,
                      nan, nan, nan, 0.0, 0.0, 0, 0, {}, {}, refusals, deflated, pbo, gate,
                      controls, cost_source, spans, touched_sealed, risk_usd, {}, nan,
                      (notes or []) + ["no trades"], df)
    net, gross = df["net_R"].to_numpy(), df["gross_R"].to_numpy()
    nm, nlo, nhi = block_bootstrap_mean(net, block, n_boot, seed)
    gm, glo, ghi = block_bootstrap_mean(gross, block, n_boot, seed)
    sd = float(net.std(ddof=1)) if n > 1 else nan
    t = float(nm / (sd / np.sqrt(n))) if n > 1 and sd > 0 else nan
    wins, losses = net[net > 0], -net[net < 0]
    avg_w = float(wins.mean()) if len(wins) else nan
    avg_l = float(losses.mean()) if len(losses) else nan
    be_net = avg_l / (avg_w + avg_l) if len(wins) and len(losses) else nan
    gw, gl = gross[gross > 0], -gross[gross < 0]
    be_gross = float(gl.mean() / (gw.mean() + gl.mean())) if len(gw) and len(gl) else nan
    pf = float(wins.sum() / losses.sum()) if len(losses) and losses.sum() > 0 else nan
    cum_R = np.cumsum(net)
    cum_usd = np.cumsum(df["net_usd"].to_numpy())
    yrs = df.groupby(df["exit_dt"].dt.year)["net_R"].sum()
    cost_R = {
        "spread": float((df["spread_usd"] / df["risk_nominal_usd"]).mean()),
        "slippage": float((df["slippage_usd"] / df["risk_nominal_usd"]).mean()),
        "swap": float((-df["swap_usd"] / df["risk_nominal_usd"]).mean()),
        "commission": float((df["commission_usd"] / df["risk_nominal_usd"]).mean()),
    }
    cost_R["total"] = float(sum(cost_R.values()))
    cost_usd = {"spread": float(df["spread_usd"].sum()), "slippage": float(df["slippage_usd"].sum()),
                "swap": float(-df["swap_usd"].sum()), "commission": float(df["commission_usd"].sum())}
    swap_lo_R = float(((df["net_usd"] - df["swap_usd"] + df["swap_lo_usd"]) / df["risk_nominal_usd"]).mean())
    per = {s: dict(n=int(len(g)), net_mean_R=float(g["net_R"].mean()),
                   gross_mean_R=float(g["gross_R"].mean()))
           for s, g in df.groupby("symbol")}
    return Report(study_id, strategy_id, params, instruments, timeframe, n_trials_study,
                  n_trials_all, n, float(gm), float(nm), (nlo, nhi), (glo, ghi), sd, t,
                  float((net > 0).mean()), be_net, be_gross, avg_w, avg_l, pf,
                  max_drawdown(cum_R), max_drawdown(cum_usd), int((yrs > 0).sum()), int(len(yrs)),
                  cost_R, cost_usd, refusals, deflated, pbo, gate, controls, cost_source, spans,
                  touched_sealed, risk_usd, per, float(swap_lo_R), notes or [], df)
