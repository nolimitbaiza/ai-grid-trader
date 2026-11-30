"""Three price forecasters, from simple to strong, with the same interface: fit(X, y), predict(X).

  Naive      the standard benchmark in electricity price forecasting: the same hour a day earlier,
             or a week earlier for Mondays, Saturdays and Sundays (whose day before looks different).
  Lasso      a linear model with a LASSO penalty, one per hour of the day, the penalty chosen by AIC.
             This follows LEAR, the open benchmark of Lago et al. (2021), "Forecasting day-ahead
             electricity prices: a review of state-of-the-art algorithms, best practices and an
             open-access benchmark", adapted to a forecast issued every hour.
  Boosted    gradient-boosted trees (LightGBM) over the same features, which can pick up
             interactions such as "evening hours after a hot week".

Prices have spikes and negative values, so the learned models work on a variance-stabilised scale
(asinh of the price minus its median, over its median absolute deviation, as in Uniejewski, Weron
and Ziel, 2018), with the scale's centre and spread taken from the training data only.
"""
import lightgbm as lgb
import numpy as np
from sklearn.linear_model import LassoLarsIC
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .features import PRICE_FEATURES


class Asinh:
    """y -> asinh((y - median) / MAD), fitted on training prices."""

    def fit(self, y):
        y = y[np.isfinite(y)]
        self.mid = float(np.median(y))
        self.spread = float(np.median(np.abs(y - self.mid))) or 1.0
        return self

    def forward(self, y):
        return np.arcsinh((np.asarray(y, dtype=float) - self.mid) / self.spread)

    def back(self, z):
        return np.sinh(z) * self.spread + self.mid


def scaled(X, t):
    """Copy of X with every price column on the asinh scale."""
    X = X.copy()
    for c in PRICE_FEATURES:
        X[c] = t.forward(X[c].to_numpy())
    return X


class Naive:
    name = "naive"
    label = "Same hour yesterday (last week for Mon, Sat, Sun)"

    def fit(self, X, y):
        return self

    def predict(self, X):
        week = X["dow"].isin([0, 5, 6]).to_numpy()
        return np.where(week, X["d7"].to_numpy(), X["d1"].to_numpy())


class Lasso:
    name = "lasso"
    label = "LASSO linear model, one per hour of day (LEAR-style)"

    def _design(self, X):
        Z = scaled(X, self.t)
        cols = [Z[c].to_numpy() for c in PRICE_FEATURES]
        cols += [Z[c].to_numpy() for c in ("holiday", "doy_sin", "doy_cos", "sun")]
        cols += [(Z["dow"].to_numpy() == d).astype(float) for d in range(7)]
        cols += [(Z["h"].to_numpy() == k).astype(float) for k in range(24)]
        return np.column_stack(cols)

    def fit(self, X, y):
        self.t = Asinh().fit(y)
        D, z, hour = self._design(X), self.t.forward(y), X["hour"].to_numpy()
        self.models = {}
        for hr in range(24):
            m = hour == hr
            self.models[hr] = make_pipeline(StandardScaler(), LassoLarsIC(criterion="aic")).fit(D[m], z[m])
        return self

    def predict(self, X):
        D, hour, out = self._design(X), X["hour"].to_numpy(), np.empty(len(X))
        for hr, model in self.models.items():
            m = hour == hr
            if m.any():
                out[m] = model.predict(D[m])
        return self.t.back(out)


class Boosted:
    name = "boosted"
    label = "Gradient-boosted trees (LightGBM)"
    # Chosen on 2023 only, the earliest year, so that neither test year (2024, 2025) shaped them
    # (python -m forecast.backtest --tune: trained on Jan-Oct, early-stopped on Nov-Dec 2023, in
    # Texas, Germany and South Australia). 15 leaves were best in two markets of three and the best
    # round was 58-88; the validation error barely moved between 15 and 31 leaves.
    params = dict(objective="l1", learning_rate=0.05, num_leaves=15, min_child_samples=100,
                  subsample=0.8, subsample_freq=1, colsample_bytree=0.8, verbose=-1)
    rounds = 75

    def __init__(self, rounds=None, **params):
        self.params = {**Boosted.params, **params}
        self.rounds = rounds or Boosted.rounds

    def fit(self, X, y):
        self.t = Asinh().fit(y)
        self.model = lgb.train(self.params, lgb.Dataset(scaled(X, self.t), self.t.forward(y)),
                               num_boost_round=self.rounds)
        return self

    def predict(self, X):
        return self.t.back(self.model.predict(scaled(X, self.t)))


MODELS = [Naive, Lasso, Boosted]
