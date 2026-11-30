# Price forecasting

The trading agent re-plans every hour on a forecast of the next 24 hours of prices. This folder
trains that forecast from real data and measures it two ways: how close it is to the prices that
happened, and how much money the agent makes when it plans on it.

Until this existed, the demo's forecast was simulated: the actual prices plus a controlled error.
That made the agent look better than it is in markets whose price spikes can't be seen coming.

## Setup

- **Task.** At the start of every hour, forecast the hourly price for each of the next 24 hours.
  Only prices from before that hour may be used.
- **Data.** Real wholesale prices in 15-minute steps (`assets/data` for 2025, `data/history`
  for earlier years), averaged to hours. The engine adds back the usual shape within the hour
  from the previous week.
- **Evaluation.** Walk-forward over 2025. Before each month, every model is retrained on
  everything known before that month starts, then forecasts each hour of it. The test year is
  never used to choose a model's settings.

| Feature | What it is |
|---|---|
| Same hour, 1, 2 and 7 days earlier | The price of the target hour a day, two days and a week before |
| Recent prices | Last hour, last 3 hours, and the last 24 hours' mean, spread, low and high; last week's mean |
| Calendar | Hour of day, weekday, public holiday (country and region), time of year |
| Sun | Clear-sky height of the sun at the target hour, from the date and the site's latitude |
| Lead time | How many hours ahead the target is |

**No peeking.** `tests/test_forecast.py` rewrites every price from the forecast hour onwards and
checks that the forecast's features don't change.

## Models

| Model | What it is |
|---|---|
| Naive | The standard benchmark in price forecasting: the same hour yesterday, or a week ago for Mondays, Saturdays and Sundays |
| LASSO | One linear model per hour of the day, with an AIC-chosen LASSO penalty. This adapts LEAR, the open benchmark of [Lago et al. (2021)](https://doi.org/10.1016/j.apenergy.2021.116983), to a forecast issued every hour |
| LightGBM | Gradient-boosted trees on the same features, with an L1 loss. Settings were chosen on 2024 alone: trained on January–October, early-stopped on November–December |

Prices spike and go negative, so both learned models work on a variance-stabilised scale. That scale
is asinh of the price minus its median, divided by its median absolute deviation
([Uniejewski, Weron and Ziel, 2018](https://doi.org/10.1109/TPWRS.2017.2734563)). Its centre and spread
come from the training data only.

## Results: 2025, out of sample

Accuracy over all 24 lead times:
- **MAE** is the mean absolute error in each market's currency per MWh.
- **rMAE** is the MAE relative to the naive forecast, so lower is better.
- **Rank** is the average correlation between the forecast's and the actual ordering of the 24
  hours in each forecast.

| Market | Model | MAE | rMAE | Rank |
|---|---|---|---|---|
| California | Naive | 7.45 | 1.00 | 0.871 |
| | LASSO | **5.56** | **0.75** | **0.907** |
| | LightGBM | 5.71 | 0.77 | 0.899 |
| Texas | Naive | 17.73 | 1.00 | 0.520 |
| | LASSO | **12.37** | **0.70** | 0.655 |
| | LightGBM | 12.87 | 0.73 | **0.658** |
| Germany | Naive | 27.43 | 1.00 | 0.789 |
| | LASSO | 22.17 | 0.81 | **0.867** |
| | LightGBM | **20.86** | **0.76** | 0.855 |
| South Australia | Naive | 101.74 | 1.00 | 0.558 |
| | LASSO | **67.25** | **0.66** | **0.725** |
| | LightGBM | 67.84 | 0.67 | 0.714 |

The table below is what each forecast is worth. The full-year agent plans on it every hour, with
the demo's default battery, and earns this share of the perfect-hindsight maximum (after battery
wear):

| Market | Naive | LASSO | LightGBM | Simulated ±20% (old default) |
|---|---|---|---|---|
| California | 90.6% | **94.9%** | 91.8% | 94.9% |
| Texas | 53.2% | **62.2%** | 57.6% | 93.3% |
| Germany | 86.5% | **91.3%** | 88.1% | 94.9% |
| South Australia | 46.1% | **65.8%** | 54.1% | 93.4% |

## What it shows

1. **The most accurate forecast isn't the most profitable one.** In Germany, LightGBM has the lower
   error, but the agent earns 3 points more on the LASSO forecast. A battery doesn't need the price
   level; it needs to know which hours are cheap and which are dear. Ranking the hours well tracks
   profit better than MAE, but it isn't a reliable guide either: in Texas the two learned models rank
   hours equally well (0.655 and 0.658), and LASSO still earns 4.6 points more. The only test that
   settles it is trading on the forecast, so that's how the demo's model was chosen: LASSO earned
   the most in all four markets.
2. **The simulated forecast flattered the spiky markets.** With a real forecast the agent captures
   62% of the maximum in Texas and 66% in South Australia, not 93%. Their money is in short price
   spikes, and price history alone can't see them coming. California's daily solar pattern is easy to
   forecast, and there the trained model matches the simulated one.
3. **Averaging the two models didn't help.** A 50/50 blend of LASSO and LightGBM earned 94.8%,
   91.7% and 64.6% in California, Germany and South Australia, no better than LASSO alone, so the
   demo keeps the simpler model.

## Limits, and what would come next

- **No outside information yet.** Load, wind and solar forecasts would help most in Texas, Germany
  and South Australia. So would the market operators' own pre-dispatch and day-ahead prices.
- **Point forecasts.** The agent plans on one forecast. Forecasting a range of outcomes and planning
  for all of them would make it more careful before spikes.
- **Market timing is simplified.** For day-ahead markets, a real trader bids once a day before the
  auction. Here the agent re-plans every hour as if prices settled in real time, for every market.

## Reproduce

```bash
pip install -r forecast/requirements.txt
python -m pytest tests/test_forecast.py          # features never see the future
python -m forecast.backtest --tune               # settings, chosen on the earliest year only
python -m forecast.backtest                      # 2025 walk-forward, writes forecast/results.json
                                                 # and assets/data/forecast-<market>.js (a few minutes)
node forecast/evaluate.js                        # what each forecast earns when traded on
```

Earlier years go in `data/history/<year>/`, built with
`python tools/build_markets.py <downloads> data/history/2024 --year 2024 --all-days`.
