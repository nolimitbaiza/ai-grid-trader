"""A reinforcement-learning trader, to compare with the demo's exact dynamic programming.

The demo's agent predicts, then optimises: a model forecasts the next 24 hours of prices
(forecast/), and dynamic programming finds the best plan for that forecast exactly. This agent
skips the forecast. It learns a trading policy directly from the same information, the price
history and the calendar, by batch reinforcement learning:

    Fitted Q-iteration (Ernst, Geurts and Wehenkel, 2005), with gradient-boosted trees (LightGBM)
    as the Q-function. Q(state, action) is the money an action earns now plus, discounted, what
    the best actions earn afterwards. Each iteration fits Q to  reward + gamma * max_a' Q(next).

Prices don't depend on what the battery does, and the battery's physics are known (rl/battery.py),
so every hour of history is replayed from every charge level on a grid and with every action: one
year of prices becomes about 400,000 experiences, without a simulator or exploration.

    python -m rl.agent --tune     choose gamma on 2023 -> 2024 (Texas, Germany, South Australia)
    python -m rl.agent            train on every year before the demo's year, test on that year

State (at the start of hour i, from hours before i only):
  charge level; hour, weekday, holiday, time of year, height of the sun; last hour, last 3 hours,
  last 24 hours' mean, spread, low and high, last week's mean and spread; and the price of each of
  the next 24 hours a day and a week earlier (relative to last week's mean): what a trader sees.
Actions: hold one of five power levels for the hour (full or half discharge, idle, half or full
charge), stopping at the charge limits.
Writes rl/output/<market>-<year>.f32 (the year's 15-minute moves then charge levels, MWh) and
rl/results.json; node rl/evaluate.js then scores them with the engine's own ledger.
"""
import argparse
import json
import time
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

from forecast import data
from forecast.features import calendar
from rl.battery import ACTIONS, STEPS_PER_HOUR, Battery, hour_step, hourly_optimum, settle

HERE = Path(__file__).resolve().parent
OUT = HERE / "output"
HISTORY = 168
LEVELS = 9                    # charge levels each hour is replayed from (interpolated in between)
ITERATIONS = 40               # Bellman backups: value travels at most 40 hours (most of two days)
# Discount per hour, chosen by --tune: trained on 2023, traded on 2024, the most profitable of
# 0.95, 0.98 and 0.99. California has no 2023 to validate on, so it takes 0.99, best in two of
# the three markets and on average.
GAMMAS = {"ercot": 0.99, "de": 0.99, "sa": 0.98, "caiso": 0.99}
GAMMA = 0.99
PARAMS = dict(objective="regression", learning_rate=0.1, num_leaves=63, min_child_samples=100,
              subsample=0.8, subsample_freq=1, colsample_bytree=0.8, verbose=-1, num_threads=0)
ROUNDS = 150


def state_features(hp, market):
    """One row per hour of `hp` (hourly prices): what is known at the start of that hour."""
    s = pd.Series(hp.to_numpy(dtype=float))
    past = lambda x: x.shift(1)                    # statistics ending at the hour before
    mean168 = past(s.rolling(168).mean())
    cols = {
        "last1": past(s), "last3": past(s.rolling(3).mean()),
        "mean24": past(s.rolling(24).mean()), "std24": past(s.rolling(24).std()),
        "min24": past(s.rolling(24).min()), "max24": past(s.rolling(24).max()),
        "mean168": mean168, "std168": past(s.rolling(168).std()),
    }
    for k in range(24):                            # hour i + k, a day and a week earlier: p[i+k-24], p[i+k-168]
        cols[f"d1_{k}"] = s.shift(24 - k) - mean168
        cols[f"d7_{k}"] = s.shift(168 - k) - mean168
    X = pd.DataFrame(cols)
    cal = calendar(hp.index, market)
    return pd.concat([cal, X], axis=1).to_numpy(dtype=np.float32)


class FittedQ:
    """Q(state, charge level, action) as one LightGBM model, fitted by fitted Q-iteration."""

    def __init__(self, battery, gamma=GAMMA, iterations=ITERATIONS, rounds=ROUNDS, seed=None, log=print):
        self.params = PARAMS if seed is None else {**PARAMS, "seed": seed}   # None: LightGBM's default seeds
        self.battery, self.grid = battery, battery.grid()
        self.gamma, self.iterations, self.rounds, self.log = gamma, iterations, rounds, log
        self.levels = np.unique(np.rint(np.linspace(self.grid.lo, self.grid.hi, LEVELS)).astype(int))
        self.steps = self.grid.steps(ACTIONS)

    def _design(self, S, levels):
        """Rows for every (hour, level, action): state, charge level as a share, action."""
        H, K, A = len(S), len(levels), len(ACTIONS)
        X = np.empty((H, K, A, S.shape[1] + 2), dtype=np.float32)
        X[..., :-2] = S[:, None, None, :]
        X[..., -2] = (levels * self.grid.delta / self.battery.cap)[None, :, None]
        X[..., -1] = ACTIONS[None, None, :]
        return X.reshape(H * K * A, -1)

    def fit(self, S, prices4):
        """S: state rows for consecutive hours; prices4: their 15-minute prices (hours x 4)."""
        H, K, A = len(S), len(self.levels), len(ACTIONS)
        reward, nxt = hour_step(self.battery, self.grid, self.levels[None, :, None], self.steps[None, None, :],
                                prices4[:, None, None, :])
        X = self._design(S, self.levels)
        # Linear interpolation of next hour's value between the replayed levels.
        idx = np.clip(np.searchsorted(self.levels, nxt, side="right") - 1, 0, K - 2)
        w = (nxt - self.levels[idx]) / (self.levels[idx + 1] - self.levels[idx])
        n = (H - 1) * K * A                       # the last hour has no next hour in the data
        ds = lgb.Dataset(X[:n], reward.ravel()[:n], free_raw_data=False)   # binned once, relabelled
        at = lambda V, i: np.take_along_axis(V, i.reshape(H - 1, K * A), axis=1).reshape(H - 1, K, A)
        for it in range(self.iterations):
            t0 = time.time()
            self.model = lgb.train(self.params, ds, num_boost_round=self.rounds)
            V = self.model.predict(X).reshape(H, K, A).max(axis=2)          # V(hour, level)
            Vn = (1 - w[:-1]) * at(V[1:], idx[:-1]) + w[:-1] * at(V[1:], idx[:-1] + 1)
            ds.set_label((reward[:-1] + self.gamma * Vn).ravel())
            if it % 10 == 9 or it == self.iterations - 1:
                self.log(f"    iteration {it + 1}: mean V {V.mean():,.0f}  ({time.time() - t0:.1f} s)")
        return self

    def q_table(self, S):
        """Q for every hour of S, every charge level of the grid and every action."""
        levels = np.arange(self.grid.lo, self.grid.hi + 1)
        parts = [self.model.predict(self._design(S[i:i + 500], levels)) for i in range(0, len(S), 500)]
        return np.concatenate(parts).reshape(len(S), len(levels), len(ACTIONS))

    def run(self, S, prices15):
        """Trade hour by hour on 15-minute prices: the greedy action of the learned Q, from the
        starting level. Returns moves and charge levels (MWh per 15-minute step)."""
        Q = self.q_table(S)
        g, s = self.grid, self.grid.s0
        T = len(prices15)
        moves, soc = np.zeros(T), np.zeros(T)
        for h in range(T // STEPS_PER_HOUR):
            j = self.steps[int(np.argmax(Q[h, s - g.lo]))]
            for q in range(STEPS_PER_HOUR):
                t = h * STEPS_PER_HOUR + q
                move = int(np.clip(j, g.lo - s, g.hi - s))
                s += move
                moves[t], soc[t] = move * g.delta, s * g.delta
        return moves, soc


def years_of(market):
    """Calendar years of prices available for a market, oldest first."""
    return sorted(int(data._js_value(d / "markets.js", "= {")[market]["year"]) for d in data.year_dirs()
                  if (d / f"prices-{market}.js").exists())


def split(series15, market, train_years, test_year):
    """State rows, 15-minute prices and positions for training hours and the test year."""
    hp = data.hourly(series15)
    S = state_features(hp, market)
    p15 = series15.to_numpy(dtype=float).reshape(-1, STEPS_PER_HOUR)
    years = hp.index.year.to_numpy()
    ok = np.arange(len(hp)) >= HISTORY
    train = ok & np.isin(years, train_years)
    test = years == test_year
    return S[train], p15[train], S[test], p15[test].ravel()


def evaluate(agent, S, prices15):
    moves, soc = agent.run(S, prices15)
    net, cycles = settle(prices15, moves, soc, agent.battery, agent.grid)
    return net, cycles, moves, soc


def tune(markets, gammas):
    """gamma chosen on the earliest year: train on 2023, trade 2024, compare net profit."""
    out = {}
    for m in markets:
        ys = years_of(m)
        if len(ys) < 3:
            continue
        series = data.load(m)
        S_tr, p_tr, S_te, p_te = split(series, m, [ys[0]], ys[1])
        out[m] = {}
        for gamma in gammas:
            agent = FittedQ(Battery.for_market(m), gamma=gamma).fit(S_tr, p_tr)
            net, cycles, _, _ = evaluate(agent, S_te, p_te)
            out[m][str(gamma)] = {"net": net, "cycles": cycles}
            print(f"  {m}: gamma {gamma}: trained on {ys[0]}, {ys[1]} net {net:,.0f}, {cycles:.0f} cycles", flush=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--markets", default=",".join(data.MARKETS))
    ap.add_argument("--tune", action="store_true")
    ap.add_argument("--gammas", default="0.95,0.98,0.99", help="values --tune compares")
    ap.add_argument("--seeds", help="retrain with these LightGBM seeds (e.g. 1,2) to see how much the result varies")
    a = ap.parse_args()
    markets = a.markets.split(",")
    path = HERE / "results.json"
    results = json.loads(path.read_text()) if path.exists() else {}
    if a.tune:
        gammas = [float(g) for g in a.gammas.split(",")]
        for m, r in tune(markets, gammas).items():
            results.setdefault("tuning", {}).setdefault(m, {}).update(r)
        path.write_text(json.dumps(results, indent=1))
        return
    if a.seeds:
        for m in markets:
            ys = years_of(m)
            S_tr, p_tr, S_te, p_te = split(data.load(m), m, ys[:-1], ys[-1])
            for seed in a.seeds.split(","):
                agent = FittedQ(Battery.for_market(m), gamma=GAMMAS.get(m, GAMMA), seed=int(seed), log=lambda *_: None)
                net = evaluate(agent.fit(S_tr, p_tr), S_te, p_te)[0]
                results[m].setdefault("seeds", {})[seed] = net
                print(f"  {m}: seed {seed}: {ys[-1]} net {net:,.0f}", flush=True)
                path.write_text(json.dumps(results, indent=1))
        return
    OUT.mkdir(exist_ok=True)
    for m in markets:
        ys = years_of(m)
        test_year, train_years = ys[-1], ys[:-1]
        series = data.load(m)
        S_tr, p_tr, S_te, p_te = split(series, m, train_years, test_year)
        t0 = time.time()
        print(f"  {m}: training on {train_years} ({len(S_tr):,} hours)", flush=True)
        agent = FittedQ(Battery.for_market(m), gamma=GAMMAS.get(m, GAMMA)).fit(S_tr, p_tr)
        net, cycles, moves, soc = evaluate(agent, S_te, p_te)
        np.concatenate([moves, soc]).astype(np.float32).tofile(OUT / f"{m}-{test_year}.f32")
        r = {"train_years": train_years, "test_year": test_year, "gamma": agent.gamma, "seed": "default", "net": net, "cycles": cycles,
             "seconds": round(time.time() - t0)}
        # The same policy on its own last training year: how much of its skill is memorised.
        _, _, S_in, p_in = split(series, m, [], train_years[-1])
        r["in_sample"] = {"year": train_years[-1], "net": evaluate(agent, S_in, p_in)[0]}
        # Perfect hindsight with the same hourly choices: what the action set allows, before learning.
        r["hourly_ceiling"] = hourly_optimum(agent.battery, agent.grid, p_te, ACTIONS)
        print(f"  {m}: {test_year} net {net:,.0f} ({cycles:.0f} cycles); in sample {train_years[-1]} "
              f"{r['in_sample']['net']:,.0f}  [{r['seconds']} s]", flush=True)
        results[m] = r
        path.write_text(json.dumps(results, indent=1))
    print("wrote", path)


if __name__ == "__main__":
    main()
