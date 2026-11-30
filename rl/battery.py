"""The battery the reinforcement-learning agent trades, with the same physics and books as the demo.

Mirrors assets/engine.js: socGrid() (charge levels on a grid where full power for one 15-minute
step is a whole number of levels) and settle() (cash at the actual price, round-trip losses split
evenly between charging and discharging, wear per MWh moved, and energy left over at the end valued
at the year's average price). rl/evaluate.js re-scores every policy with the engine's own settle()
and checks the two agree, so the RL agent and the dynamic-programming agent are judged identically.

The agent decides once an hour (when the DP agent re-plans) and holds that power for the hour's
four 15-minute steps, stopping at the charge limits.
"""
import math
from dataclasses import dataclass

import numpy as np

STEPS_PER_HOUR = 4
DT = 1 / STEPS_PER_HOUR

# The demo's default battery for each market (assets/app.js; as in forecast/evaluate.js): 100 MWh,
# 25 MW of which 20% is held back for grid services except in South Australia, 88% round trip,
# 10-90% charge window, and a wear price set by the cost of replacement cells.
MARKETS = {
    "caiso": dict(aug=150, res=20), "ercot": dict(aug=150, res=20),
    "de": dict(aug=120, res=20), "sa": dict(aug=265, res=0),
}

# Actions: share of full power, from full discharge to full charge.
ACTIONS = np.array([-1.0, -0.5, 0.0, 0.5, 1.0])


@dataclass
class Battery:
    cap: float = 100.0        # MWh
    pw: float = 25.0          # MW
    eff: float = 88.0         # round trip, %
    lo: float = 10.0          # charge window, % of capacity
    hi: float = 90.0
    wear: float = 500.0       # cost of one full cycle per MWh of capacity; each MWh moved pays wear / (2 x cap)

    @classmethod
    def for_market(cls, market):
        m = MARKETS[market]
        wear = round((0.2 * 100 * 1000 * m["aug"]) / 6000 / 50) * 50      # wearFor() in the demo
        return cls(pw=25 * (1 - m["res"] / 100), wear=wear)

    def grid(self):
        """socGrid() in assets/engine.js: level size, levels per step at full power, window, start."""
        e_max = min(self.pw * DT, self.cap)
        J = max(1, js_round(e_max / (self.cap / 100)))
        delta = e_max / J
        S = math.floor(self.cap / delta + 1e-9) + 1
        lo = max(0, math.ceil(self.lo / 100 * self.cap / delta - 1e-9))
        hi = min(S - 1, math.floor(self.hi / 100 * self.cap / delta + 1e-9))
        if hi <= lo:
            hi = min(S - 1, lo + 1)
        start = min(max(50, self.lo), self.hi)
        s0 = min(hi, max(lo, js_round(start / 100 * self.cap / delta)))
        return Grid(delta=delta, J=J, lo=lo, hi=hi, s0=s0)

    @property
    def eta(self):
        return math.sqrt(self.eff / 100)

    @property
    def wear_per_mwh(self):
        return self.wear / (2 * self.cap)


@dataclass
class Grid:
    delta: float              # MWh per level
    J: int                    # levels per 15-minute step at full power
    lo: int
    hi: int
    s0: int                   # starting level

    def steps(self, action):
        """Levels per 15-minute step for an action (share of full power)."""
        return np.rint(np.asarray(action) * self.J).astype(int)


def js_round(x):
    """JavaScript's Math.round (halves round up), so the grid matches the engine exactly."""
    return int(math.floor(x + 0.5))


def hour_step(battery, grid, s, j, prices4):
    """Hold `j` levels per step for one hour from level(s) `s`, on that hour's four 15-minute prices.

    s, j and prices4[..., q] broadcast together (e.g. hours x levels x actions, with prices4 of
    shape hours x 1 x 1 x 4). Returns (net cash after wear, next level).
    """
    p4 = np.asarray(prices4, dtype=float)
    s, j, _ = np.broadcast_arrays(np.asarray(s, dtype=int), np.asarray(j, dtype=int), p4[..., 0])
    s = s.copy()
    net = np.zeros(s.shape)
    for q in range(STEPS_PER_HOUR):
        move = np.clip(j, grid.lo - s, grid.hi - s)
        e = move * grid.delta
        p = p4[..., q]
        cash = np.where(e > 0, -p * e / battery.eta, -p * e * battery.eta)
        net += cash - np.abs(e) * battery.wear_per_mwh
        s += move
    return net, s


def hourly_optimum(battery, grid, prices15, actions, frag=300.0):
    """Perfect hindsight restricted to the RL agent's choices (one of `actions` held for each hour):
    exact dynamic programming over the year with the engine's own objective, so its run-start
    penalty `frag` and the rule that the year ends at least as full as it started. Returns the net
    (settle()) of that plan. Compared with the engine's 15-minute optimum, it is what the coarser
    choices cost, before any learning."""
    p15 = np.asarray(prices15, dtype=float)
    p4 = p15.reshape(-1, STEPS_PER_HOUR)
    H, levels, j = len(p4), np.arange(grid.lo, grid.hi + 1), grid.steps(actions)
    L, A = len(levels), len(j)
    mode_of = lambda move: np.where(move > 0, 1, np.where(move < 0, 2, 0))   # idle, charge, discharge
    V = np.full((L, 3), -np.inf)
    end_ok = levels >= grid.s0
    V[end_ok] = ((levels[end_ok] - grid.s0) * grid.delta * p15.mean())[:, None]
    policy = np.zeros((H, L, 3), dtype=np.int8)
    for h in range(H - 1, -1, -1):
        s = np.broadcast_to(levels[:, None], (L, A)).copy()
        net = np.zeros((L, A))
        for q in range(STEPS_PER_HOUR):
            move = np.clip(j[None, :], grid.lo - s, grid.hi - s)
            if q == 0:
                first = mode_of(move)
            e = move * grid.delta
            net += np.where(e > 0, -p4[h, q] * e / battery.eta, -p4[h, q] * e * battery.eta) - np.abs(e) * battery.wear_per_mwh
            s += move
        cont = V[s - grid.lo, mode_of(move)]                  # value after the hour, in the hour's last mode
        Vn = np.empty((L, 3))
        for m in range(3):
            Q = net + cont - frag * ((first != 0) & (first != m))
            policy[h, :, m] = Q.argmax(axis=1)
            Vn[:, m] = Q.max(axis=1)
        V = Vn
    # Follow the plan from the start (idle, starting level) and book it like settle().
    s, m, moves, soc = grid.s0, 0, np.zeros(len(p15)), np.zeros(len(p15))
    for h in range(H):
        a = j[policy[h, s - grid.lo, m]]
        for q in range(STEPS_PER_HOUR):
            move = int(np.clip(a, grid.lo - s, grid.hi - s))
            s += move
            moves[h * STEPS_PER_HOUR + q], soc[h * STEPS_PER_HOUR + q] = move * grid.delta, s * grid.delta
        m = int(mode_of(move))
    return settle(p15, moves, soc, battery, grid)[0]


def settle(prices, moves, soc, battery, grid):
    """settle() in assets/engine.js for a whole run: net after wear, with leftover energy valued at
    the average price. `moves` and `soc` are MWh per 15-minute step."""
    prices = np.asarray(prices, dtype=float)
    e = np.asarray(moves, dtype=float)
    cash = np.where(e > 0, -prices * e / battery.eta, -prices * e * battery.eta).sum()
    wear = np.abs(e).sum() * battery.wear_per_mwh
    inventory = (soc[-1] - grid.s0 * grid.delta) * prices.mean()
    return float(cash + inventory - wear), float(np.abs(e).sum() / (2 * battery.cap))
