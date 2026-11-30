"""Checks for the reinforcement-learning agent (rl/): python -m pytest tests/test_rl.py

The RL agent is only comparable with the demo's dynamic programming if it trades the same battery
and is scored by the same books, so the first tests check rl/battery.py against assets/engine.js
itself (through Node.js). Then: its state only uses the past, and on a price pattern with a known
best answer it learns close to what exact dynamic programming earns.
"""
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from rl.agent import FittedQ, state_features
from rl.battery import MARKETS, Battery, hour_step, hourly_optimum, settle

ROOT = Path(__file__).resolve().parent.parent
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")


def engine(script, payload):
    """Run `script` with E (the engine) and `input` (payload) in Node.js; returns its JSON output."""
    js = (f"const E = require({json.dumps(str(ROOT / 'assets' / 'engine.js'))})();"
          f"const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
          f"process.stdout.write(JSON.stringify((() => {{ {script} }})()));")
    out = subprocess.run(["node", "-e", js], input=json.dumps(payload), capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def engine_battery(b):
    return {"cap": b.cap, "pw": b.pw, "eff": b.eff, "frag": 300, "lo": b.lo, "hi": b.hi, "wear": b.wear}


@needs_node
@pytest.mark.parametrize("market", list(MARKETS))
def test_grid_matches_engine(market):
    b = Battery.for_market(market)
    g = b.grid()
    e = engine("return E.socGrid(input);", engine_battery(b))
    assert (g.J, g.lo, g.hi, g.s0) == (e["J"], e["lo"], e["hi"], e["s0"])
    assert g.delta == pytest.approx(e["delta"])


@needs_node
def test_ledger_matches_engine_settle():
    """Random trading through hour_step, booked by settle() here and by the engine: same net."""
    rng = np.random.default_rng(1)
    b = Battery.for_market("sa")
    g = b.grid()
    prices = rng.normal(80, 60, 4 * 48)
    prices[37] = 9000                                   # a spike
    prices[60:70] = -40                                 # negative prices
    s, moves, soc, net = g.s0, [], [], 0.0
    for h in range(48):
        j = g.steps(rng.choice([-1, -0.5, 0, 0.5, 1]))
        r, s_next = hour_step(b, g, s, j, prices[4 * h:4 * h + 4])
        level = s
        for q in range(4):                              # the same hour, step by step
            move = int(np.clip(j, g.lo - level, g.hi - level))
            level += move
            moves.append(move * g.delta)
            soc.append(level * g.delta)
        assert int(s_next) == level
        net += float(r)
        s = level
    mine, _ = settle(prices, moves, soc, b, g)
    assert mine == pytest.approx(net + (soc[-1] - g.s0 * g.delta) * prices.mean())
    theirs = engine("const g = E.socGrid(input.b);"
                    "const run = { moves: Float64Array.from(input.moves), soc: Float64Array.from(input.soc) };"
                    "const p = Float64Array.from(input.prices);"
                    "return E.settle(p, run, input.b, g, E.mean(p)).net;",
                    {"b": engine_battery(b), "moves": moves, "soc": soc, "prices": prices.tolist()})
    assert mine == pytest.approx(theirs, rel=1e-9)


def hourly_series(prices, start="2024-01-01"):
    return pd.Series(prices, index=pd.date_range(start, periods=len(prices), freq="1h"))


def test_state_uses_only_the_past():
    rng = np.random.default_rng(2)
    p = hourly_series(rng.normal(60, 20, 24 * 30))
    i = 24 * 20
    changed = p.copy()
    changed.iloc[i:] = rng.normal(500, 200, len(p) - i)
    a, b = state_features(p, "de"), state_features(changed, "de")
    assert np.array_equal(a[:i + 1], b[:i + 1], equal_nan=True)   # up to and including hour i's state
    assert not np.array_equal(a[i + 1], b[i + 1], equal_nan=True)


@needs_node
def test_learns_close_to_the_exact_optimum():
    """Cheap nights, dear evenings, plus noise: the learned policy, tested on days it never saw,
    should earn most of what dynamic programming with perfect hindsight earns."""
    rng = np.random.default_rng(3)
    days = 120
    hour = np.tile(np.arange(24), days)
    hourly = 40 + 50 * ((hour >= 17) & (hour < 21)) - 25 * ((hour >= 1) & (hour < 5)) + rng.normal(0, 5, 24 * days)
    p15 = np.repeat(hourly, 4)
    S = state_features(hourly_series(hourly), "de")
    b = Battery.for_market("de")
    train, test = slice(168, 24 * 90), slice(24 * 90, 24 * days)
    agent = FittedQ(b, iterations=24, rounds=60, log=lambda *_: None).fit(S[train], p15.reshape(-1, 4)[train])
    test15 = p15[24 * 90 * 4:]
    moves, soc = agent.run(S[test], test15)
    learned, _ = settle(test15, moves, soc, b, b.grid())
    best = engine("const p = Float64Array.from(input.p);"
                  "return E.annual(p, E.parseNaive('2024-03-31 00:00'), input.b, { mode: 'hindsight' }).hind.net;",
                  {"p": test15.tolist(), "b": engine_battery(b)})
    assert learned > 0.8 * best, (learned, best)


@needs_node
def test_hourly_optimum_matches_engine_on_hourly_prices():
    """When prices only change hourly, holding power for the hour loses nothing: the hourly exact
    DP with every power level earns what the engine's 15-minute optimum earns."""
    rng = np.random.default_rng(4)
    hourly = 50 + 30 * np.sin(np.arange(24 * 10) * 2 * np.pi / 24) + rng.normal(0, 8, 24 * 10)
    p15 = np.repeat(hourly, 4)
    b = Battery.for_market("de")
    g = b.grid()
    mine = hourly_optimum(b, g, p15, np.arange(-g.J, g.J + 1) / g.J)
    theirs = engine("const p = Float64Array.from(input.p);"
                    "return E.annual(p, E.parseNaive('2024-01-01 00:00'), input.b, { mode: 'hindsight' }).hind.net;",
                    {"p": p15.tolist(), "b": engine_battery(b)})
    assert mine == pytest.approx(theirs, rel=1e-6)
