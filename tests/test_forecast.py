"""Tests for the price forecasting pipeline (python -m pytest tests/test_forecast.py).

The most important ones: a forecast must not see the future. Changing every price from the issue
hour onwards must leave that forecast's features unchanged, and so must changing every operator
forecast published after the issue hour.
"""
import numpy as np
import pandas as pd
import pytest

from forecast import features
from forecast.models import Asinh, Boosted, Lasso, Naive


def series(hours=24 * 30, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(hours)
    p = 60 + 25 * np.sin(2 * np.pi * (t % 24) / 24) + rng.normal(0, 8, hours)
    return pd.Series(p, index=pd.date_range("2024-01-01", periods=hours, freq="1h"))


def test_features_use_only_the_past():
    s = series()
    issue = 24 * 20 + 7
    X, _, iss, _ = features.build(s, "de", [issue])
    changed = s.copy()
    changed.iloc[issue:] = changed.iloc[issue:] * -5 + 999       # rewrite the present and future
    X2, _, _, _ = features.build(changed, "de", [issue])
    pd.testing.assert_frame_equal(X, X2)
    assert (iss == issue).all() and len(X) == features.HORIZON


def operator_forecasts(s, leads=(30, 6), seed=1):
    """Fake operator forecasts of every hour of s, each published `leads` hours before the hour."""
    rng = np.random.default_rng(seed)
    rows = [(t, t - pd.Timedelta(hours=lead), *rng.uniform(100, 900, 3)) for t in s.index for lead in leads]
    return pd.DataFrame(rows, columns=["hour", "issued", "load", "wind", "solar"])


def test_outside_features_use_only_forecasts_already_published():
    s = series()
    v = operator_forecasts(s)
    issue = 24 * 20 + 7
    X, _, _, _ = features.build(s, "de", [issue], outside=v)
    later = v["issued"] > s.index[issue]
    changed = v.copy()
    changed.loc[later, ["load", "wind", "solar"]] = -1.0          # rewrite every later forecast
    X2, _, _, _ = features.build(s, "de", [issue], outside=changed)
    pd.testing.assert_frame_equal(X, X2)
    assert later.any() and X["x_load"].notna().all()


def test_outside_features_take_the_latest_published_forecast():
    s = series()
    issue = 24 * 20
    v = operator_forecasts(s)
    X, _, _, target = features.build(s, "de", [issue], outside=v)
    at = lambda v, j, lead: v[(v["hour"] == s.index[j]) & (v["issued"] == s.index[j] - pd.Timedelta(hours=lead))]
    for h in (0, 6, 7, 23):                                       # 6 hours ahead: the later one is out
        expect = at(v, target[h], 6 if h <= 6 else 30)
        assert X["x_load"][h] == pytest.approx(expect["load"].item())
        assert X["x_net"][h] == pytest.approx((expect["load"] - expect["wind"] - expect["solar"]).item())
    assert X["x_fresh"].all()
    # Published only 6 hours ahead: further out, the same hour yesterday stands in.
    v = operator_forecasts(s, leads=(6,))
    X, _, _, target = features.build(s, "de", [issue], outside=v)
    assert list(X["x_fresh"]) == [1] * 7 + [0] * 17
    assert X["x_load"][10] == pytest.approx(at(v, target[10] - 24, 6)["load"].item())


def test_a_missing_value_falls_back_to_the_day_before_on_its_own():
    s = series()
    issue = 24 * 20
    v = operator_forecasts(s, leads=(6,))
    target = s.index[issue + 2]
    v.loc[v["hour"] == target, "wind"] = np.nan                   # no wind forecast for that hour
    X, _, _, _ = features.build(s, "de", [issue], outside=v)
    day_before = v[v["hour"] == target - pd.Timedelta(hours=24)]
    assert X["x_wind"][2] == pytest.approx(day_before["wind"].item())
    assert X["x_load"][2] == pytest.approx(v[v["hour"] == target]["load"].item())
    assert np.isfinite(X.filter(like="x_").to_numpy()).all()


def test_targets_line_up_with_horizons():
    s = series()
    issue = 24 * 10
    X, y, _, target = features.build(s, "sa", [issue])
    assert list(X["h"]) == list(range(24))
    assert np.allclose(y, s.to_numpy()[issue:issue + 24])
    assert np.allclose(X["d1"], s.to_numpy()[target - 24])
    assert list(X["hour"]) == [(issue + k) % 24 for k in range(24)]


def test_too_little_history_is_refused():
    with pytest.raises(ValueError):
        features.build(series(), "caiso", [features.HISTORY - 1])


def test_naive_uses_last_week_for_monday_and_weekend():
    s = series()
    X, _, _, _ = features.build(s, "caiso", [24 * 14])            # 15 Jan 2024, a Monday
    f = Naive().predict(X)
    week = X["dow"].isin([0, 5, 6]).to_numpy()
    assert np.allclose(f[week], X["d7"][week]) and np.allclose(f[~week], X["d1"][~week])


def test_asinh_scale_round_trips_spikes_and_negative_prices():
    y = np.array([-500.0, -20, 0, 35, 80, 300, 15000])
    t = Asinh().fit(y)
    assert np.allclose(t.back(t.forward(y)), y)


@pytest.mark.parametrize("Model", [Lasso, Boosted])
def test_models_learn_a_daily_pattern(Model):
    s = series(hours=24 * 420)                                   # a year, so time of year is covered
    X, y, _, _ = features.build(s, "de", np.arange(features.HISTORY, 24 * 400))
    model = Model().fit(X, y) if Model is Lasso else Model(rounds=200).fit(X, y)
    Xt, yt, _, _ = features.build(s, "de", np.arange(24 * 400, 24 * 419))
    mae = np.mean(np.abs(model.predict(Xt) - yt))
    naive = np.mean(np.abs(Naive().predict(Xt) - yt))
    assert mae < naive                                           # noise is i.i.d.: averaging beats yesterday
