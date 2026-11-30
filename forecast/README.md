# Price forecasting

The trading agent re-plans every hour on a forecast of the next 24 hours of prices. This folder
trains that forecast from real data and measures it two ways: how close it is to the prices that
happened, and how much money the agent makes when it plans on it.

Until this existed, the demo's forecast was simulated: the actual prices plus a controlled error.
That made the agent look better than it is in markets whose price spikes can't be seen coming.

## Setup

- **Task.** At the start of every hour, forecast the hourly price for each of the next 24 hours.
  Only prices from before that hour may be used.
- **Data.** Real wholesale prices in 15-minute steps, averaged to hours: 2023 to 2025 for Texas,
  Germany and South Australia, 2024 and 2025 for California (CAISO's price service only keeps
  about 39 months). 2025 is in `assets/data`, earlier years in `data/history`. The engine adds back
  the usual shape within the hour from the previous week.
- **Evaluation.** Walk-forward over every year that has a full year before it: 2024 and 2025
  (2025 only for California). Before each month, every model is retrained on everything known before
  that month starts, then forecasts each hour of it. That gives seven market-years of out-of-sample
  forecasts, a 24-hour forecast for every hour of each.
- **Model settings** were chosen on 2023 alone, the earliest year, so neither test year shaped them.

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
| LightGBM | Gradient-boosted trees on the same features, with an L1 loss. 15 leaves and 75 rounds, chosen on 2023 (trained on January–October, early-stopped on November–December) in Texas, Germany and South Australia |

Prices spike and go negative, so both learned models work on a variance-stabilised scale. That scale
is asinh of the price minus its median, divided by its median absolute deviation
([Uniejewski, Weron and Ziel, 2018](https://doi.org/10.1109/TPWRS.2017.2734563)). Its centre and spread
come from the training data only.

## Results: out of sample

Accuracy over all 24 lead times:
- **MAE** is the mean absolute error in each market's currency per MWh.
- **rMAE** is the MAE relative to the naive forecast, so lower is better.
- **Rank** is the average correlation between the forecast's and the actual ordering of the 24
  hours in each forecast.

| Market | Year | Naive MAE | LASSO MAE | LightGBM MAE | LASSO rMAE | LightGBM rMAE | LASSO rank | LightGBM rank |
|---|---|---|---|---|---|---|---|---|
| California | 2025 | 7.45 | **5.56** | 5.67 | **0.75** | 0.76 | **0.907** | 0.896 |
| Texas | 2024 | 20.12 | 13.08 | **13.01** | 0.65 | **0.65** | **0.636** | 0.631 |
| | 2025 | 17.73 | **12.50** | 12.82 | **0.70** | 0.72 | 0.640 | **0.645** |
| Germany | 2024 | 27.33 | **21.13** | 21.53 | **0.77** | 0.79 | **0.847** | 0.818 |
| | 2025 | 27.43 | 21.30 | **21.05** | 0.78 | **0.77** | **0.873** | 0.851 |
| South Australia | 2024 | 118.51 | 75.72 | **74.80** | 0.64 | **0.63** | **0.729** | 0.707 |
| | 2025 | 101.74 | 67.14 | **66.95** | 0.66 | **0.66** | **0.731** | 0.713 |

Both learned models cut the naive error by 21–37% in every market and year, and are close to each
other. The table below is what each forecast is worth. The full-year agent plans on it every hour,
with the demo's default battery, and earns this share of the perfect-hindsight maximum (after
battery wear):

| Market | Year | Naive | LASSO | LightGBM | Simulated ±20% (old default) |
|---|---|---|---|---|---|
| California | 2025 | 90.6% | **94.9%** | 91.6% | 94.9% |
| Texas | 2024 | 40.4% | **52.6%** | 34.2% | 93.5% |
| | 2025 | 53.2% | **60.6%** | 44.3% | 93.3% |
| Germany | 2024 | 83.8% | **91.2%** | 84.4% | 94.4% |
| | 2025 | 86.5% | **92.7%** | 86.7% | 94.9% |
| South Australia | 2024 | 44.5% | **58.5%** | 47.9% | 93.4% |
| | 2025 | 46.1% | **65.1%** | 54.3% | 93.4% |

## What it shows

1. **The most accurate forecast isn't the most profitable one.** LightGBM had the lower error in four
   of the seven market-years, yet the agent earned more on the LASSO forecast in all seven: 6 points
   more in Germany 2025, 11 in South Australia, 18 in Texas 2024. The reason is the shape of the
   forecast, not its level. A battery earns from the gap between a day's cheap and dear hours, and
   the trees' forecasts flatten that gap more:

   | Average 24-hour range of the forecast, as a share of the actual range | Naive | LASSO | LightGBM |
   |---|---|---|---|
   | California 2025 | 1.02 | 0.99 | 0.87 |
   | Texas 2024 / 2025 | 1.08 / 1.01 | 0.32 / 0.46 | 0.18 / 0.29 |
   | Germany 2024 / 2025 | 1.06 / 1.06 | 0.76 / 0.75 | 0.57 / 0.59 |
   | South Australia 2024 / 2025 | 1.15 / 1.03 | 0.33 / 0.41 | 0.26 / 0.35 |

   An L1 loss forecasts the median, and averaging over many similar hours pulls extremes in; MAE
   rewards that, a battery doesn't. Ranking the hours well tracks profit better than MAE (LASSO ranks
   better in six of seven), but isn't a reliable guide either. The only test that settles it is
   trading on the forecast, so that's how the demo's model was chosen.
2. **The result holds across years.** The ordering of the models is the same in 2024 and 2025, and
   the agent's share of the maximum is stable where prices follow a daily pattern (Germany 91% and
   93%). It moves more in the spiky markets, where a few events make the year: Texas 53% and 61%,
   South Australia 59% and 65%.
3. **The simulated forecast flattered the spiky markets.** With a real forecast the agent captures
   53–61% of the maximum in Texas and 59–65% in South Australia, not 93%. Their money is in short price
   spikes, and price history alone can't see them coming. California's daily solar pattern is easy to
   forecast, and there the trained model matches the simulated one.
4. **More history isn't automatically better.** Adding 2023 to the training data (LASSO has no tuned
   settings, so nothing else changed) moved the agent's 2025 result by +1.4 points in Germany, −1.6 in
   Texas and −0.7 in South Australia. Markets change from year to year, and an old year can teach the
   wrong spikes.
5. **Averaging the two models didn't help.** A 50/50 blend of LASSO and LightGBM earned less than LASSO
   alone in all seven market-years (0.4 to 8 points less), as a flatter forecast would predict, so the
   demo keeps the simpler model.

## Limits, and what would come next

- **No outside information yet.** Load, wind and solar forecasts would help most in Texas, Germany
  and South Australia. So would the market operators' own pre-dispatch and day-ahead prices.
- **Point forecasts.** The agent plans on one forecast. Forecasting a range of outcomes and planning
  for all of them would make it more careful before spikes.
- **Training window.** Every model trains on all history. Weighting recent months more, or a rolling
  window chosen on an earlier year, may suit markets that change, as finding 4 suggests.
- **Market timing is simplified.** For day-ahead markets, a real trader bids once a day before the
  auction. Here the agent re-plans every hour as if prices settled in real time, for every market.

## Reproduce

```bash
pip install -r forecast/requirements.txt
python -m pytest tests/test_forecast.py          # features never see the future
python -m forecast.backtest --tune               # settings, chosen on the earliest year only
python -m forecast.backtest                      # walk-forward over every test year, writes
                                                 # forecast/results.json and the demo's
                                                 # assets/data/forecast-<market>.js (a few minutes)
node forecast/evaluate.js                        # what each forecast earns when traded on
```

Earlier years go in `data/history/<year>/`, built with
`python tools/build_markets.py <downloads> data/history/2023 --year 2023 --all-days`. A market whose
downloads cover less than 99% of the year is left out of that year rather than filled in.
