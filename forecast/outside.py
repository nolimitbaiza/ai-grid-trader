"""Outside information for the price forecast: the market operators' own forecasts of demand, wind and
solar, as they stood when each price forecast was issued.

data/outside/<market>-<year>.csv.gz (made by tools/build_outside.py) holds every forecast of every
hour with the time it was published. For a price forecast issued at the start of hour i, the feature
for target hour j is the latest forecast of j published at or before i. Where none had been published
yet (the day-ahead forecasts of tomorrow come out the afternoon or morning before), it is the latest
forecast of the same hour a day earlier, j - 24, and x_fresh says which it was. A value missing from
the forecast (CAISO has no wind and solar forecast for one day in 2024 and one in 2025) falls back the
same way, on its own, and to two days earlier if the day before is missing too.

  x_load, x_wind, x_solar   forecast demand, wind and solar, MW (Texas: demand only)
  x_net                     demand left for other plants: load - wind - solar (not for Texas, where it
                            would just repeat x_load)
  x_net_d1                  the same for hour j - 24, so the change from yesterday can be learned
  x_fresh                   1 if a forecast of hour j itself was out, 0 if it fell back to j - 24
"""
import numpy as np
import pandas as pd

from .data import ROOT

DIR = ROOT / "data" / "outside"
VALUES = ["load", "wind", "solar"]
_SPAN = 4096        # issue times are coded relative to the target, within +-2048 hours


def years(market):
    return sorted(int(p.name[len(market) + 1:len(market) + 5]) for p in DIR.glob(f"{market}-*.csv.gz"))


def load(market):
    """Every forecast published for a market, all years together, or None if there are none."""
    parts = [pd.read_csv(p, parse_dates=["hour", "issued"]) for p in sorted(DIR.glob(f"{market}-*.csv.gz"))]
    if not parts:
        return None
    v = pd.concat(parts, ignore_index=True).drop_duplicates(["hour", "issued"], keep="last")
    return v.dropna(axis=1, how="all")          # Texas: no wind or solar forecasts


class Table:
    """The forecasts on the hourly positions of a price series that starts at `start`."""

    def __init__(self, vintages, start):
        hour = pd.Timedelta(hours=1)
        target = ((vintages["hour"] - start) / hour).to_numpy()
        # A forecast published part-way through an hour is only usable from the next hour.
        issued = np.ceil(((vintages["issued"] - start) / hour).to_numpy())
        if not (np.allclose(target, np.round(target)) and (np.abs(issued - target) < _SPAN // 2).all()):
            raise ValueError("forecast times must be whole hours, issued within 2048 hours of the hour")
        self.target = np.round(target).astype(np.int64)
        rel = (issued - self.target + _SPAN // 2).astype(np.int64)
        order = np.lexsort((rel, self.target))
        self.key = (self.target * _SPAN + rel)[order]
        self.target = self.target[order]
        self.values = {c: vintages[c].to_numpy(dtype=float)[order] for c in VALUES if c in vintages}

    def latest(self, issue, target):
        """Row of the latest forecast of `target` published by `issue` (arrays), and whether there is one."""
        query = target * _SPAN + np.clip(issue - target + _SPAN // 2, 0, _SPAN - 1)
        p = np.searchsorted(self.key, query, side="right") - 1
        ok = (p >= 0) & (self.target[np.maximum(p, 0)] == target)
        return np.maximum(p, 0), ok

    def known(self, issue, target):
        """{name: values} for each target as known at its issue hour, falling back to target - 24
        (and target - 48), value by value; "_d1" the same for target - 24."""
        found = [self.latest(issue, target - 24 * k) for k in range(3)]
        fresh = found[0][1]

        def first(c, ks):
            out = np.full(len(issue), np.nan)
            for k in ks:
                p, ok = found[k]
                v = np.where(ok, self.values[c][p], np.nan)
                out = np.where(np.isfinite(out), out, v)
            return out
        out = {c: first(c, (0, 1, 2)) for c in self.values}
        out["_fresh"] = fresh
        out["_d1"] = {c: first(c, (1, 2)) for c in self.values}
        return out


def features(table, issue, target):
    """The x_ feature columns for rows (issue, target), as a DataFrame."""
    k = table.known(issue, target)
    net = lambda d: d["load"] - d.get("wind", 0.0) - d.get("solar", 0.0)
    X = pd.DataFrame({"x_" + c: k[c] for c in VALUES if c in k})
    if "wind" in k or "solar" in k:
        X["x_net"] = net(k)
    X["x_net_d1"] = net(k["_d1"])
    X["x_fresh"] = k["_fresh"].astype(np.int8)
    return X
