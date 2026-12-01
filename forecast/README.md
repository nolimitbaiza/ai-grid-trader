# Price forecasting

The trading agent re-plans every hour on a forecast of the next 24 hours of prices. This folder
trains that forecast from real data and measures it two ways: how close it is to the prices that
happened, and how much money the agent makes when it plans on it.

Until this existed, the demo's forecast was simulated: the actual prices plus a controlled error.
That made the agent look better than it is in markets whose price spikes can't be seen coming.

## Setup

- **Task.** At the start of every hour, forecast the hourly price for each of the next 24 hours.
  Only prices from before that hour may be used, and the market operators' own forecasts of demand,
  wind and solar only once they had been published.
- **Data.** Real wholesale prices in 15-minute steps, averaged to hours: 2023 to 2025 for Texas,
  Germany and South Australia, 2024 and 2025 for California (CAISO's price service only keeps
  about 39 months). 2025 is in `assets/data`, earlier years in `data/history`. The engine adds back
  the usual shape within the hour from the previous week. The operators' forecasts for the same
  years are in `data/outside` (see [Outside information](#outside-information)).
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
| Operators' forecasts (the "+ outside" models) | The latest published forecast of demand, wind and solar for the target hour, demand minus wind and solar, the same for that hour a day earlier, and whether tomorrow's forecast was out yet |

**No peeking.** `tests/test_forecast.py` rewrites every price from the forecast hour onwards, and
every operator forecast published after it, and checks that the forecast's features don't change.

## Models

| Model | What it is |
|---|---|
| Naive | The standard benchmark in price forecasting: the same hour yesterday, or a week ago for Mondays, Saturdays and Sundays |
| LASSO | One linear model per hour of the day, with an AIC-chosen LASSO penalty. This adapts LEAR, the open benchmark of [Lago et al. (2021)](https://doi.org/10.1016/j.apenergy.2021.116983), to a forecast issued every hour |
| LightGBM | Gradient-boosted trees on the same features, with an L1 loss. 15 leaves and 75 rounds, chosen on 2023 (trained on January–October, early-stopped on November–December) in Texas, Germany and South Australia |
| LASSO + outside, LightGBM + outside | The same two models with the operators' forecasts added, trained only on hours those forecasts cover. **LASSO + outside is the demo's model** |

Prices spike and go negative, so both learned models work on a variance-stabilised scale. That scale
is asinh of the price minus its median, divided by its median absolute deviation
([Uniejewski, Weron and Ziel, 2018](https://doi.org/10.1109/TPWRS.2017.2734563)). Its centre and spread
come from the training data only.

## Outside information

Every day, each market operator publishes its own forecasts of tomorrow's demand and, in most
markets, wind and solar output. Price history alone can't see a windless evening or a cold snap
coming; these forecasts can. They are added as features, each used only from the moment it was
published:

| Market | Source | Forecasts | Taken as published at |
|---|---|---|---|
| California | CAISO OASIS | Day-ahead system demand; day-ahead wind and solar (the three trading hubs summed) | 10:00 Pacific the day before, the day-ahead market's bid deadline |
| Texas | EIA-930 (U.S. Energy Information Administration) | ERCOT's day-ahead demand forecast | 10:00 Central the day before, when ERCOT's day-ahead market closes |
| Germany | Energy-Charts (Fraunhofer ISE) | The transmission operators' day-ahead demand, solar, and onshore and offshore wind | 18:00 the day before, when the operators' wind and solar forecasts are due |
| South Australia | AEMO's MMSDM archive | Every hourly run of the pre-dispatch outlook (PDPASA): demand, wind and solar | Each run's own time; runs come out 12–27 minutes before it |

For a forecast issued at hour i, the feature for hour j is the latest forecast of j published by i.
Before tomorrow's day-ahead forecast is out, the latest forecast of the same hour today stands in.
`tools/fetch_outside.py` downloads them and `tools/build_outside.py` turns them into
`data/outside/<market>-<year>.csv.gz` (6 MB in all): every forecast of every hour, with the time it
was published.

Four things needed care:

- **AEMO changed its outlook part-way.** PDPASA has two run types. OUTAGE_LRC, a cautious view with
  about half the wind, is the only one until July 2024; LOR, an expected view, joins it in August
  2024 and replaces it from August 2025. Demand is the same in both. The series stays on OUTAGE_LRC,
  and after the switch LOR's wind and solar are mapped onto its scale by matching quantiles over the
  months both were published, all before the switch. On the last 30 days before it, held out of the
  fit, the mapping cut the gap in wind from 404 MW to 48 MW. Surplus reserve was dropped: it didn't
  map (the mapped values were further off than the raw ones).
- **Texas has demand only.** ERCOT publishes wind and solar forecasts too, but its website and API
  turn automated requests away, and EIA republishes only demand.
- **Gaps.** CAISO has no wind and solar forecast for one day each year (9 March 2024, 8 March 2025).
  A missing value falls back to the same hour a day, or two days, earlier.
- **LASSO needed two guards.** Given demand, wind, solar and their exact sum, it put large opposite
  weights on them, which blew up wherever the parts and the sum disagreed, so it gets the parts
  (the trees get the sum too). And its forecasts are kept within the range of training prices: when
  California's solar forecast beat its record in spring 2025, the unbounded linear model forecast
  −$407/MWh.

## Results: out of sample

Accuracy over all 24 lead times:
- **MAE** is the mean absolute error in each market's currency per MWh.
- **rMAE** is the MAE relative to the naive forecast, so lower is better.
- **Rank** is the average correlation between the forecast's and the actual ordering of the 24
  hours in each forecast.

| Market | Year | Naive | LASSO | LightGBM | LASSO + outside | LightGBM + outside |
|---|---|---|---|---|---|---|
| California | 2025 | 7.45 | 5.56 | 5.67 | **4.79** | 4.88 |
| Texas | 2024 | 20.12 | 13.08 | 13.01 | 13.07 | **12.96** |
| | 2025 | 17.73 | 12.50 | 12.82 | **12.34** | 12.47 |
| Germany | 2024 | 27.33 | 21.13 | 21.53 | **16.99** | 18.19 |
| | 2025 | 27.43 | 21.30 | 21.05 | **15.77** | 15.88 |
| South Australia | 2024 | 118.51 | 75.72 | 74.80 | 68.83 | **65.65** |
| | 2025 | 101.74 | 67.14 | 66.95 | 60.47 | **54.21** |

MAE, in each market's currency per MWh. On prices alone the learned models cut the naive error by
21–37%; with the operators' forecasts, by 30–47%. Germany gains most: its error falls by a fifth to a quarter,
because its operators forecast what sets its prices, solar and wind. Texas, with a demand forecast
only, barely moves. Ranking the hours improves everywhere: LASSO's average rank correlation rises
from 0.907 to 0.923 in California, 0.873 to 0.892 in Germany and 0.731 to 0.762 in South Australia
(2025).

The table below is what each forecast is worth. The full-year agent plans on it every hour, with the
demo's default battery, and earns this share of the perfect-hindsight maximum (trading alone, after
battery wear):

| Market | Year | Naive | LASSO | LightGBM | LASSO + outside | LightGBM + outside | Simulated ±20% (old default) |
|---|---|---|---|---|---|---|---|
| California | 2025 | 90.6% | 94.9% | 91.6% | **96.5%** | 95.2% | 94.9% |
| Texas | 2024 | 40.4% | 52.6% | 34.2% | **59.4%** | 36.7% | 93.5% |
| | 2025 | 53.2% | 60.6% | 44.3% | **62.5%** | 52.0% | 93.3% |
| Germany | 2024 | 83.8% | 91.2% | 84.4% | **92.7%** | 90.4% | 94.4% |
| | 2025 | 86.5% | 92.7% | 86.7% | **94.8%** | 93.2% | 94.9% |
| South Australia | 2024 | 44.5% | 58.5% | 47.9% | **62.5%** | 61.1% | 93.4% |
| | 2025 | 46.1% | 65.1% | 54.3% | **69.0%** | 56.3% | 93.4% |

## What it shows

1. **Outside information pays in every market.** LASSO with the operators' forecasts earned the
   most in all seven market-years: 1.5 to 2 points more than LASSO alone in California and Germany,
   4 in South Australia, 2 to 7 in Texas. In Germany 2025 it reaches 94.8%, level with the simulated
   forecast, which knows the real prices plus noise. It is the demo's model.
2. **The most accurate forecast still isn't the most profitable.** On prices alone LightGBM had the
   lower error in four of the seven market-years; with the operators' forecasts it is the most
   accurate in South Australia by a wide margin (54 against 60 A$/MWh in 2025). Yet the agent earned
   more on LASSO in every market-year: 13 points more there in 2025, 18 to 23 in Texas 2024. The
   reason is the shape of the forecast, not its level. A battery earns from the gap between a day's
   cheap and dear hours, and the trees' forecasts flatten that gap more:

   | Average 24-hour range of the forecast, as a share of the actual range | Naive | LASSO | LightGBM | LASSO + outside |
   |---|---|---|---|---|
   | California 2025 | 1.02 | 0.99 | 0.87 | 1.14 |
   | Texas 2024 / 2025 | 1.08 / 1.01 | 0.32 / 0.46 | 0.18 / 0.29 | 0.35 / 0.51 |
   | Germany 2024 / 2025 | 1.06 / 1.06 | 0.76 / 0.75 | 0.57 / 0.59 | 0.89 / 0.88 |
   | South Australia 2024 / 2025 | 1.15 / 1.03 | 0.33 / 0.41 | 0.26 / 0.35 | 0.40 / 0.55 |

   An L1 loss forecasts the median, and averaging over many similar hours pulls extremes in; MAE
   rewards that, a battery doesn't. The operators' forecasts let LASSO commit to wider days
   (Germany 0.75 → 0.88), which is where its extra profit comes from. Ranking the hours well tracks
   profit better than MAE, but isn't a reliable guide either. The only test that settles it is
   trading on the forecast, so that's how the demo's model was chosen.
3. **Spikes are still the hard part.** With outside information the agent captures 59–63% of the
   maximum in Texas and 63–69% in South Australia, against 93% on the simulated forecast. Demand and
   wind forecasts say when supply will be tight, not whether the price will reach $1,000 or $10,000.
4. **Texas's gain depends partly on when its forecast is known.** EIA republishes ERCOT's day-ahead
   demand forecast only on the morning of the day itself (by 07:00 Eastern); ERCOT has it the day
   before. Assuming it is only known from EIA's posting, LASSO + outside earns 58.0% in 2024 (most of
   the gain over 52.6% holds) and 60.4% in 2025 (the gain is gone). The other markets' times are the
   operators' own publication times.
5. **The result holds across years.** The ordering of the models is the same in 2024 and 2025.
6. **More history isn't automatically better.** On prices alone, adding 2023 to the training data
   (LASSO has no tuned settings, so nothing else changed) moved the agent's 2025 result by +1.4
   points in Germany, −1.6 in Texas and −0.7 in South Australia. Markets change from year to year,
   and an old year can teach the wrong spikes. A 50/50 blend of LASSO and LightGBM also earned less
   than LASSO alone in all seven market-years, as a flatter forecast would predict.

## Limits, and what would come next

- **Outside information is partial.** Texas has a demand forecast but no wind or solar forecast,
  and no market has the operators' own pre-dispatch prices: AEMO's archive keeps only the latest
  version of each, not the forecasts as they stood at the time. Weather forecasts as they stood at
  the time would add more, but the free archives of them start in 2024.
- **Publication times come from each market's rules** (bid deadlines, the operators' due times),
  not from each file's own timestamp, except in South Australia. Finding 4 shows what a later time
  does in Texas.
- **Point forecasts.** The agent plans on one forecast. Forecasting a range of outcomes and planning
  for all of them would make it more careful before spikes.
- **Training window.** Every model trains on all history. Weighting recent months more, or a rolling
  window chosen on an earlier year, may suit markets that change, as finding 4 suggests.
- **Market timing is simplified.** For day-ahead markets, a real trader bids once a day before the
  auction. Here the agent re-plans every hour as if prices settled in real time, for every market.

## Reproduce

```bash
pip install -r forecast/requirements.txt
python tools/fetch_outside.py raw-outside/2025 --year 2025   # the operators' forecasts, each year
python tools/build_outside.py raw-outside/2025 --year 2025   # (about 1.3 GB, mostly AEMO's) -> data/outside
python -m pytest tests/test_forecast.py          # features never see the future
python -m forecast.backtest --tune               # settings, chosen on the earliest year only
python -m forecast.backtest                      # walk-forward over every test year, writes
                                                 # forecast/results.json and the demo's
                                                 # assets/data/forecast-<market>.js (a few minutes)
node forecast/evaluate.js                        # what each forecast earns when traded on
```

CAISO keeps only about 39 months of forecasts, so California's 2024 can't be fetched for much
longer; the files in `data/outside` keep it. Earlier years of prices go in `data/history/<year>/`,
built with
`python tools/build_markets.py <downloads> data/history/2023 --year 2023 --all-days`. A market whose
downloads cover less than 99% of the year is left out of that year rather than filled in.
