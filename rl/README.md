# Reinforcement learning vs. exact dynamic programming

The demo's agent **predicts, then optimises**: a model forecasts the next 24 hours of prices
([forecast/](../forecast/README.md)), and dynamic programming finds the best plan for that forecast
exactly. The obvious alternative is to **learn the trading policy directly** with reinforcement
learning (RL) and skip the forecast. This folder builds that agent and compares the two honestly:
the same information, the same battery, the same books, the same out-of-sample year.

## The comparison

- **Same information.** Both agents see only past prices and the calendar. The DP agent sees them
  through the price-only LASSO forecast; the RL agent sees them directly. (The demo's forecast now
  also uses the grid operators' demand, wind and solar forecasts, which the RL agent doesn't have, so
  the comparison stays on the price-only one: see [forecast/](../forecast/README.md).)
- **Same battery and books.** [battery.py](battery.py) mirrors the engine's charge-level grid and
  ledger (round-trip losses, wear per MWh moved, leftover energy valued at the average price).
  `tests/test_rl.py` checks both against `assets/engine.js` itself, and `evaluate.js` re-scores
  every RL run with the engine's own `settle()` and stops if the two disagree.
- **Same discipline.** Train on every year before 2025 (2023–2024; 2024 only for California),
  choose settings on 2023 → 2024, test once on 2025.

## The RL agent

**Fitted Q-iteration** ([Ernst, Geurts and Wehenkel, 2005](https://www.jmlr.org/papers/v6/ernst05a.html)),
a batch RL method, with gradient-boosted trees (LightGBM) as the Q-function. Q(state, action) is
the money an action earns this hour plus, discounted, what the best actions earn afterwards; each of
40 iterations refits Q to `reward + γ · max Q(next state)`.

| | |
|---|---|
| **State** | Charge level; hour, weekday, holiday, time of year, height of the sun; the last hour, last 3 hours, last day's mean, spread, low and high, last week's mean and spread; and the price of each of the next 24 hours a day earlier and a week earlier |
| **Actions** | Hold one of five power levels for the hour: full or half discharge, idle, half or full charge |
| **Reward** | The hour's cash at the actual 15-minute prices, minus wear: exactly the engine's books |
| **Experience** | Prices don't react to the battery and its physics are known, so every hour of history is replayed from 9 charge levels with all 5 actions: about 780,000 experiences from two years, with no simulator and no exploration |
| **Discount γ** | Chosen on 2023 → 2024 from 0.95, 0.98 and 0.99: 0.99 in Texas and Germany, 0.98 in South Australia; California (no 2023 data) takes 0.99, best on average |

Training takes 3–5 minutes per market on a laptop.

## Results: 2025, out of sample

Share of the perfect-hindsight maximum (the engine's exact 15-minute optimum on actual prices),
after battery wear:

| Market | DP on the trained price-only forecast | DP on the naive forecast | **RL agent** | RL with other seeds | Rule-based bot |
|---|---|---|---|---|---|
| California | **94.9%** | 90.6% | 92.5% | 92.5–92.7% | −38.7% |
| Texas | **60.6%** | 53.2% | 48.7% | 34.3–48.7% | −7.6% |
| Germany | **92.7%** | 86.5% | 77.4% | 76.7–77.4% | −20.6% |
| South Australia | **65.1%** | 46.1% | 39.2% | 36.9–40.4% | 15.2% |

Two more measurements put those numbers in context:

| Market | Best possible with the RL agent's hourly choices | RL on its own last training year (2024) | RL on 2025 |
|---|---|---|---|
| California | 99.5% | — | 92.5% |
| Texas | 96.4% | 62.9% | 48.7% |
| Germany | 98.6% | 75.7% | 77.4% |
| South Australia | 93.9% | 59.1% | 39.2% |

The first column is exact dynamic programming with perfect hindsight, restricted to the RL agent's
choices (one of five power levels, held for the hour) and with the engine's own objective
(`hourly_optimum` in battery.py). On hourly prices with every power level it reproduces the engine's
optimum exactly; `tests/test_rl.py` checks that.

## What it shows

1. **Solving beats learning when the model is known.** DP on the trained forecast earned more than
   the RL agent in every market: 2 points in California, 12 in Texas, 15 in Germany and 26 in South
   Australia. The RL agent even trails DP on the naive "same hour yesterday" forecast in three
   markets of four. The battery's physics and books are known exactly; dynamic programming uses
   them, while RL has to rediscover them from data, and two years of hourly prices is not much data.
2. **The gap is learning, not the coarser choices.** With perfect hindsight, deciding once an hour
   among five power levels still reaches 94–99.5% of the 15-minute optimum. The RL agent reaches
   39–92.5%.
3. **Where money comes from spikes, RL is fragile.** In Texas the result ranges from 34% to 49% of
   the maximum depending only on LightGBM's random seed, and on validation from 15% to 48% depending
   on γ. In South Australia and Texas the policy earns far more on its training year than on 2025
   (59% vs 39%, 63% vs 49%): it memorises past spikes. In Germany, where prices follow a daily
   pattern, it generalises (76% in sample, 77% out) and the seed barely matters.
4. **It trades less.** The RL agent ran 297 full cycles in Germany and 281 in South Australia, against
   the DP agent's 394 and 417: cautious, because its Q-values are noisy around rare high prices.

So the demo keeps dynamic programming. RL would earn its place where the model is *not* known: a
battery large enough to move prices with its own bids, degradation too complex to write down, or
markets where the rules themselves have to be learned.

## Limits

- **One policy per market, trained once.** The forecast is retrained every month; the RL agent
  isn't, which costs it some adaptation through 2025.
- **Hourly decisions.** Measured above: worth up to 6 points in South Australia's 5-minute market.
- **Tree-based Q-function.** A neural Q-function (DQN) or a policy-gradient method (PPO) might do
  better with more data; with two years of prices per market, the trees were the stable choice.
- **No forecast in the state.** Giving the RL agent the same 24-hour forecast as the DP agent would
  isolate the optimiser alone; out-of-sample forecasts to train on exist only for 2024, one year.

## Reproduce

```bash
pip install -r forecast/requirements.txt         # same packages as the forecasting
python -m pytest tests/test_rl.py                # books match the engine; no peeking; learns a known pattern
python -m forecast.backtest && node forecast/evaluate.js   # the DP agents' results it is compared with
python -m rl.agent --tune --markets ercot,de,sa  # γ on 2023 -> 2024 (about 20 minutes)
python -m rl.agent                               # train on years before 2025, test on 2025 (about 15 minutes)
python -m rl.agent --seeds 1,2                   # the same with other random seeds (about 30 minutes)
node rl/evaluate.js                              # score with the engine's own ledger
```
