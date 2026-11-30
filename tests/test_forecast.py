"""Tests for the price forecasting pipeline (python -m pytest tests/test_forecast.py).

The most important one: a forecast must not see the future. Changing every price from the issue
hour onwards must leave that forecast's features unchanged.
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
