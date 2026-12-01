"""Features for a 24-hour-ahead price forecast, built only from what is known when it is issued.

A forecast is issued at the start of hour i (the moment the agent re-plans) for hours i .. i+23.
One row per (issue hour i, horizon h): the target is the price of hour j = i + h. Every price
feature comes from hours before i, so the model never sees the hour it is forecasting or anything
after it; tests/test_forecast.py checks this by changing future prices and comparing.

  calendar    hour of day, weekday, public holiday, time of year (sine and cosine) of hour j
  sun         clear-sky height of the sun at hour j (known in advance from the date and the site)
  same hour   price of hour j one day, two days and a week earlier (all before i, since h < 24)
  recent      last hour's price, the last 3 hours, and the last 24 hours (mean, spread, low, high)
              and the last week's mean, all ending at hour i - 1
  outside     optional: the market operator's forecasts of demand, wind and solar for hour j, as
              published by hour i (the x_ columns of forecast/outside.py)
"""
import holidays
import numpy as np
import pandas as pd

from . import outside as outside_info

HORIZON = 24
HISTORY = 168          # hours of history the features need (one week)

# Site of each market, matching SOLAR_SITES in assets/engine.js: latitude and solar noon (local
# standard time) for the sun feature. Public holidays of the market's country and region.
SITES = {
    "caiso": dict(lat=34, noon=12.0, country="US", subdiv="CA"),
    "ercot": dict(lat=31, noon=12.5, country="US", subdiv="TX"),
    "de": dict(lat=51, noon=12.3, country="DE", subdiv=None),
    "sa": dict(lat=-35, noon=12.7, country="AU", subdiv="SA"),
}

PRICE_FEATURES = ["d1", "d2", "d7", "last1", "last3", "mean24", "std24", "min24", "max24", "mean168"]
CALENDAR_FEATURES = ["h", "hour", "dow", "holiday", "doy_sin", "doy_cos", "sun"]


def sun_height(times, lat, noon):
    """Sine of the sun's elevation at the middle of each hour, 0 at night (no weather: clear sky)."""
    doy = times.dayofyear.to_numpy()
    solar_hour = times.hour.to_numpy() + 0.5 - (noon - 12.0)
    decl = np.radians(23.44) * np.sin(2 * np.pi * (284 + doy) / 365)
    phi = np.radians(lat)
    omega = np.radians(15.0 * (solar_hour - 12.0))
    return np.clip(np.sin(phi) * np.sin(decl) + np.cos(phi) * np.cos(decl) * np.cos(omega), 0, None)


def calendar(times, market):
    """Calendar columns for a DatetimeIndex of target hours."""
    site = SITES[market]
    years = range(times.year.min(), times.year.max() + 1)
    days_off = holidays.country_holidays(site["country"], subdiv=site["subdiv"], years=years)
    doy = times.dayofyear.to_numpy()
    return pd.DataFrame({
        "hour": times.hour.to_numpy(),
        "dow": times.dayofweek.to_numpy(),
        "holiday": np.array([d in days_off for d in times.date], dtype=np.int8),
        "doy_sin": np.sin(2 * np.pi * doy / 365.25),
        "doy_cos": np.cos(2 * np.pi * doy / 365.25),
        "sun": sun_height(times, site["lat"], site["noon"]),
    })


def build(prices_hourly, market, issues, outside=None):
    """Feature rows for every issue hour in `issues` (positions in prices_hourly) and horizon 0..23.

    Returns (X, y, issue, target): X a DataFrame of features, y the actual price of the target
    hour (NaN where it lies beyond the data), and the positions of the issue and target hours.
    `outside`: the operators' forecasts (forecast.outside.load), which add the x_ columns.
    """
    p = prices_hourly.to_numpy(dtype=float)
    n = len(p)
    issues = np.asarray(issues)
    if issues.min() < HISTORY:
        raise ValueError(f"issue hours need {HISTORY} hours of history")
    issue = np.repeat(issues, HORIZON)
    h = np.tile(np.arange(HORIZON), len(issues))
    target = issue + h

    # Statistics of the hours before each issue hour i: s.rolling(...) ends at the hour itself,
    # so shift by one to end at i - 1.
    s = pd.Series(p)
    before = lambda r: r.shift(1).to_numpy()
    roll24 = s.rolling(24)
    recent = {
        "last1": before(s),
        "last3": before(s.rolling(3).mean()),
        "mean24": before(roll24.mean()),
        "std24": before(roll24.std(ddof=0)),
        "min24": before(roll24.min()),
        "max24": before(roll24.max()),
        "mean168": before(s.rolling(168).mean()),
    }

    X = pd.DataFrame({"h": h})
    X["d1"] = p[target - 24]
    X["d2"] = p[target - 48]
    X["d7"] = p[target - 168]
    for k, v in recent.items():
        X[k] = v[issue]

    # Target hours past the end of the data still get a timestamp (and calendar features).
    start = prices_hourly.index[0]
    times = pd.DatetimeIndex(start + pd.to_timedelta(target, unit="h"))
    X = pd.concat([X, calendar(times, market)], axis=1)
    y = np.where(target < n, p[np.minimum(target, n - 1)], np.nan)
    X = X[CALENDAR_FEATURES + PRICE_FEATURES]
    if outside is not None:
        table = outside_info.Table(outside, start)
        X = pd.concat([X, outside_info.features(table, issue, target)], axis=1)
    return X, y, issue, target
