"""Loads the price files tools/build_markets.py writes (markets.js + prices-<market>.js) into pandas.

Every year sits in its own folder in the same format as the demo's data: assets/data for the year
the demo shows, data/history/<year> for earlier years. Times are each market's standard time all
year, in 15-minute steps, so consecutive years join without gaps or daylight-saving jumps.
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
MARKETS = ["caiso", "ercot", "de", "sa"]


def year_dirs():
    """Every folder with a year of prices: data/history/<year>/ and assets/data/, oldest first."""
    dirs = sorted(p for p in (ROOT / "data" / "history").glob("*") if (p / "markets.js").exists())
    return dirs + [ROOT / "assets" / "data"]


def _js_value(path, token):
    """The JSON value after `token` ("= {" or "= [") in one of the generated .js files."""
    text = Path(path).read_text(encoding="utf-8")
    i = text.index(token) + len(token) - 1
    closer = "]" if text[i] == "[" else "}"
    return json.loads(text[i:text.rindex(closer) + 1])


def load_year(folder, market):
    """15-minute prices of one market for the year in `folder`, or None if it isn't there."""
    folder = Path(folder)
    prices_file = folder / f"prices-{market}.js"
    if not prices_file.exists():
        return None
    meta = _js_value(folder / "markets.js", "= {")[market]
    prices = _js_value(prices_file, "= [")
    index = pd.date_range(meta["start"], periods=len(prices), freq="15min")
    return pd.Series(np.asarray(prices, dtype=float), index=index, name=market)


def load(market):
    """All years available for a market, joined into one 15-minute series."""
    parts = [s for s in (load_year(d, market) for d in year_dirs()) if s is not None]
    series = pd.concat(parts).sort_index()
    series = series[~series.index.duplicated(keep="last")]
    full = pd.date_range(series.index[0], series.index[-1], freq="15min")
    if len(full) != len(series):
        raise ValueError(f"{market}: {len(full) - len(series)} quarter-hours missing between years")
    return series


def hourly(series):
    """Hourly averages (the model forecasts hours; the engine spreads them over quarter-hours)."""
    return series.resample("1h").mean()
