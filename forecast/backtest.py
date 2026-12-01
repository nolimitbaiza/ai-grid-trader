"""Walk-forward backtest of the price forecasters, on every year that has a year of history before it.

    python -m forecast.backtest                  all markets, all test years
    python -m forecast.backtest --markets de,sa  some of them
    python -m forecast.backtest --tune           choose LightGBM's settings on the earliest year only
    python -m forecast.backtest --publish        only rewrite the demo's forecasts from forecast/output

For every month of a test year, each model is trained on everything known before that month
starts (all earlier years plus the test year so far) and forecasts every hour of the month,
24 hours ahead, as the agent would have seen it. Nothing from the month being forecast, or later,
is used to train. The earliest year of each market is only ever training data (and where the
model settings were chosen). The models with outside information (lasso_x, boosted_x) run in the
years the operators' forecasts in data/outside cover, back to the first year trained on. Writes:
  forecast/output/<market>-<year>-<model>.f32  every model's forecasts: (hours in year x 24) float32
  assets/data/forecast-<market>.js             the demo model's forecasts for the year the demo
                                               shows, which the page loads
  forecast/results.json                        accuracy per market, year and model (node
                                               forecast/evaluate.js then adds what each forecast
                                               earns when traded on)
"""
import argparse
import base64
import json
import time
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from . import data, features, outside
from .models import MODELS, Asinh, Boosted, Lasso, LassoX, scaled

HERE = Path(__file__).resolve().parent
OUT = HERE / "output"
# The model the demo plans on: the one whose forecasts earned the most in the 2025 backtest
# (node forecast/evaluate.js), not the one with the lowest error. FALLBACK is used in a year the
# operators' forecasts (data/outside) don't cover yet.
DEMO_MODEL = LassoX
FALLBACK = Lasso


def demo_year(market):
    meta = data._js_value(data.ROOT / "assets" / "data" / "markets.js", "= {")[market]
    return int(meta["year"])


def test_years(market):
    """Every year of prices for this market except the first, which is only trained on."""
    years = [int(data._js_value(d / "markets.js", "= {")[market]["year"]) for d in data.year_dirs()
             if (d / f"prices-{market}.js").exists()]
    return sorted(years)[1:]


def accuracy(F, A):
    """MAE, RMSE, within-window rank correlation and MAE by lead time, on (issue x 24) arrays."""
    ok = np.isfinite(A)
    err = F - A
    rank = [spearmanr(f, a).statistic for f, a in zip(F, A) if np.isfinite(a).all() and np.ptp(a) > 0]
    by_h = [float(np.mean(np.abs(err[:, k][ok[:, k]]))) for k in range(features.HORIZON)]
    return dict(mae=float(np.mean(np.abs(err[ok]))), rmse=float(np.sqrt(np.mean(err[ok] ** 2))),
                rank=float(np.nanmean(rank)), mae_by_hour_ahead=by_h)


def has_outside(market, year, hp):
    """Whether the operators' forecasts cover this year and every earlier year the models train on."""
    have = set(outside.years(market))
    return all(y in have for y in range(hp.index[0].year, year + 1))


def run(market, year, hp=None):
    hp = data.hourly(data.load(market)) if hp is None else hp
    first = hp.index.get_loc(pd.Timestamp(year, 1, 1))
    last = hp.index.get_loc(pd.Timestamp(year, 12, 31, 23)) + 1
    if first < features.HISTORY + 24 * 60:
        raise SystemExit(f"{market}: not enough history before {year} to train on")
    use_outside = has_outside(market, year, hp)
    X, y, issue, target = features.build(hp, market, np.arange(features.HISTORY, last),
                                         outside.load(market) if use_outside else None)
    covered = X["x_load"].notna().to_numpy() if use_outside else None
    months = [hp.index.get_loc(pd.Timestamp(year, m, 1)) for m in range(1, 13)] + [last]

    n_hours = last - first
    actual = np.full((n_hours, features.HORIZON), np.nan)
    rows = issue >= first
    actual[issue[rows] - first, X["h"].to_numpy()[rows]] = np.where(target[rows] < last, y[rows], np.nan)

    forecasts = {}
    for Model in MODELS:
        if getattr(Model, "outside", False) and not use_outside:
            continue
        t0 = time.time()
        F = np.full((n_hours, features.HORIZON), np.nan)
        for a, b in zip(months[:-1], months[1:]):
            train = (target < a) & np.isfinite(y)
            if getattr(Model, "outside", False):
                train &= covered
            test = (issue >= a) & (issue < b)
            model = Model().fit(X[train], y[train])
            F[issue[test] - first, X["h"].to_numpy()[test]] = model.predict(X[test])
        forecasts[Model.name] = F
        print(f"  {market} {year} {Model.name}: {time.time() - t0:.0f} s", flush=True)

    # Rounded to the precision the demo stores them in (16-bit integers, `scale` steps per unit),
    # so the numbers scored here are exactly the ones the page uses.
    top = max(np.nanmax(np.abs(F)) for F in forecasts.values())
    scale = next(s for s in (10, 5, 2, 1, 0.5) if top * s < 32000)
    OUT.mkdir(exist_ok=True)
    result = {"year": year, "hours": n_hours, "scale": scale, "models": {}}
    for name, F in forecasts.items():
        F = np.round(F * scale) / scale
        forecasts[name] = F
        F.astype(np.float32).tofile(OUT / f"{market}-{year}-{name}.f32")
        result["models"][name] = accuracy(F, actual)
    naive = result["models"]["naive"]["mae"]
    for name, r in result["models"].items():
        r["rmae"] = r["mae"] / naive
        print(f"  {market} {year} {name:8s} MAE {r['mae']:8.2f}  rMAE {r['rmae']:.3f}  RMSE {r['rmse']:8.2f}  "
              f"rank {r['rank']:.3f}", flush=True)
    if year == demo_year(market):
        Model = demo_model(market, year, forecasts)
        publish(market, forecasts[Model.name], scale, year, Model)
    return result


def demo_model(market, year, available):
    """DEMO_MODEL, or the price-only FALLBACK where the operators' forecasts don't cover the year."""
    if DEMO_MODEL.name in available:
        return DEMO_MODEL
    print(f"  {market} {year}: no {DEMO_MODEL.name} forecasts (no outside information); the demo uses {FALLBACK.name}")
    return FALLBACK


def publish(market, F, scale, year, Model):
    """The demo's forecasts: assets/data/forecast-<market>.js, base64 of little-endian int16."""
    meta = data._js_value(data.ROOT / "assets" / "data" / "markets.js", "= {")[market]
    ints = np.round(np.nan_to_num(F) * scale).astype("<i2")
    info = {"model": Model.name, "label": Model.label, "year": year, "hours": len(F),
            "scale": scale, "data": base64.b64encode(ints.tobytes()).decode("ascii")}
    known = ("earlier prices and the market operator's published demand, wind and solar forecasts"
             if getattr(Model, "outside", False) else "earlier prices only")
    path = data.ROOT / "assets" / "data" / f"forecast-{market}.js"
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"/* {meta['name']}, {year}: the trained model's price forecasts ({Model.label}).\n")
        f.write("   For every hour of the year, 24 hourly prices issued at the start of that hour from\n")
        f.write(f"   {known} (walk-forward: retrained each month on everything before it). data: base64 of\n")
        f.write("   little-endian 16-bit integers, price x scale, hour by hour. Generated by forecast/backtest.py. */\n")
        f.write("window.GRID_FORECASTS = window.GRID_FORECASTS || {};\n")
        f.write(f"window.GRID_FORECASTS.{market} = " + json.dumps(info, separators=(",", ":")) + ";\n")
    print(f"  wrote {path.name} ({path.stat().st_size // 1024} KB)")


def tune(market):
    """LightGBM settings chosen on the earliest year: train Jan-Oct, early-stop on Nov-Dec."""
    hp = data.hourly(data.load(market))
    year = hp.index[0].year
    split = hp.index.get_loc(pd.Timestamp(year, 11, 1))
    end = hp.index.get_loc(pd.Timestamp(year, 12, 31, 23)) + 1
    X, y, issue, target = features.build(hp, market, np.arange(features.HISTORY, end - 24))
    train, val = target < split, issue >= split
    t = Asinh().fit(y[train])
    best = None
    for leaves in (15, 31, 63, 127):
        params = {**Boosted.params, "num_leaves": leaves}
        model = lgb.train(params, lgb.Dataset(scaled(X[train], t), t.forward(y[train])), 3000,
                          valid_sets=[lgb.Dataset(scaled(X[val], t), t.forward(y[val]))],
                          callbacks=[lgb.early_stopping(100, verbose=False)])
        mae = float(np.mean(np.abs(t.back(model.predict(scaled(X[val], t), num_iteration=model.best_iteration)) - y[val])))
        print(f"  {market} leaves {leaves:3d}: best round {model.best_iteration:4d}, validation MAE {mae:.2f}")
        if best is None or mae < best[0]:
            best = (mae, leaves, model.best_iteration)
    print(f"  {market}: best num_leaves {best[1]}, rounds {best[2]}")
    return {"num_leaves": best[1], "rounds": best[2], "validation_mae": best[0]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--markets", default=",".join(data.MARKETS))
    ap.add_argument("--tune", action="store_true")
    ap.add_argument("--publish", action="store_true")
    a = ap.parse_args()
    markets = a.markets.split(",")
    if a.tune:
        for m in markets:
            tune(m)
        return
    path = HERE / "results.json"
    results = json.loads(path.read_text()) if path.exists() else {}
    if a.publish:
        for m in markets:
            year = demo_year(m)
            r = results[m][str(year)]
            Model = demo_model(m, year, r["models"])
            F = np.fromfile(OUT / f"{m}-{year}-{Model.name}.f32", dtype=np.float32).reshape(r["hours"], features.HORIZON)
            publish(m, F.astype(float), r["scale"], year, Model)
        return
    for m in markets:
        hp = data.hourly(data.load(m))
        results[m] = {str(y): run(m, y, hp) for y in test_years(m)}   # evaluate.js re-scores them
        path.write_text(json.dumps(results, indent=1))
    print("wrote", path)


if __name__ == "__main__":
    main()
