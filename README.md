# AI Grid Trader

[![Tests](https://github.com/nolimitbaiza/ai-grid-trader/actions/workflows/test.yml/badge.svg)](https://github.com/nolimitbaiza/ai-grid-trader/actions/workflows/test.yml)
[![Live demo](https://img.shields.io/badge/live%20demo-baizakisaev.com%2Fai--grid--trader-0c0a09)](https://baizakisaev.com/ai-grid-trader)
[![License: PolyForm Noncommercial](https://img.shields.io/badge/license-PolyForm%20Noncommercial-lightgrey)](LICENSE.md)

**A browser-based simulator of AI-driven trading for grid-scale batteries.**

The agent buys electricity when it is cheap, sells when it is expensive, and treats battery wear as
a real cost. Try it on simulated markets, a full year of real prices from California, Texas,
Germany and South Australia, or your own price file.

**[Open the live demo](https://baizakisaev.com/ai-grid-trader)**

[![The AI trading two days of German prices: it buys in the cheap hours and sells into the peaks, while its profit and the gain over a rule-based bot count up](docs/demo.gif)](https://baizakisaev.com/ai-grid-trader)

**[Read the case study](https://baizakisaev.com/ai-grid-trader-case-study)**: the problem, the approach, results on a full year of real prices, and a guide to every feature.

The demo runs entirely in the browser, with no sign-up or backend, and works offline after the
first visit.

## Highlights

- **A trained price forecast.** The agent plans on a forecast from a model trained only on
  earlier prices (LASSO, retrained monthly, tested walk-forward), never the real future, and is
  scored on what actually happened. See [the forecasting write-up](forecast/README.md).
- **Honest benchmarks.** It's compared with perfect hindsight (the most any strategy could earn)
  and with a simple rule-based bot, on a full year of real prices in four markets: 93–95% of the
  hindsight maximum where prices follow a daily pattern, 61–65% where money comes from spikes.
- **Forecasts judged by what they earn.** Over seven market-years (2024 and 2025), gradient-boosted
  trees often had the lower error, but the agent earned more on the LASSO forecast every time: the
  trees flatten the daily price range a battery trades on. The model was chosen by trading on it.
- **Reinforcement learning, measured against exact optimisation.** A batch RL agent (fitted
  Q-iteration) trained on the same price history earned 2–26 points less than dynamic programming on
  the forecast, in all four markets, and in Texas its result swung with the random seed alone. See
  [the RL write-up](rl/README.md).
- **"Why this trade?"** Click any buy or sell to see what the AI expected, its margin after losses
  and wear, and what actually happened.
- **The whole business case:** grid services, capacity payments and co-located solar on top of
  trading, plus 15 years of battery health, replacement cells, NPV, IRR and payback.
- **Ready to present:** a step-by-step presenter mode, auto-play kiosk mode, a one-page PDF business case, shareable
  scenario links, light and dark themes, works offline.

## Results

Full-year simulation with the default 100 MWh / 25 MW battery on 2025 prices, planning on the
trained forecast (`node tools/case_study_numbers.js`):

| Market | AI energy-trading revenue | Of hindsight max | Rule-based bot | ROI, trading only | ROI, all streams |
|---|---|---|---|---|---|
| California | $0.87M | 95% | −$0.36M | 4.4% | 13.6% |
| Texas | $0.73M | 61% | −$0.09M | 3.7% | 4.7% |
| Germany | €2.48M | 93% | −€0.55M | 12.1% | 15.2% |
| South Australia | A$5.70M | 65% | +A$1.33M | 14.8% | 14.8% |

Revenue is after battery wear. "All streams" adds grid services and capacity payments. The
forecasts are out of sample; results are illustrative, and past prices don't guarantee future revenue.

## How it works

Every 15 minutes, the agent decides whether to charge, discharge or hold:

```text
reward = arbitrage cash − battery wear − micro-cycling penalty
```

The problem is modeled as a Markov decision process over time, state of charge and operating mode,
then solved exactly with dynamic programming, so plans are fast and reproducible. The agent
re-plans every hour on a 24-hour price forecast and is scored on the prices that actually occurred.
The forecast comes from models trained in Python on earlier prices ([forecast/](forecast/README.md)):
a naive benchmark, a LASSO regression per hour of the day and gradient-boosted trees (LightGBM),
trained on prices back to 2023, retrained every month and compared out of sample over 2024 and 2025.

## Tech stack

| Area | Tools |
|---|---|
| Application | JavaScript, HTML, CSS, Plotly.js, Web Workers, service workers |
| Data pipelines | Python, with public data from CAISO, ERCOT, AEMO and Energy-Charts |
| Forecasting | Python, pandas, scikit-learn (LASSO), LightGBM, walk-forward backtesting |
| Reinforcement learning | Fitted Q-iteration with LightGBM, benchmarked against exact dynamic programming |
| Testing | Node.js test runner, pytest, Playwright, axe-core |
| Delivery | GitHub Actions, Docker, Caddy, Railway, Cloudflare |

## Run it locally

The demo uses the shared styles and server of [baizakisaev.com](https://baizakisaev.com), which
live in the [portfolio repository](https://github.com/nolimitbaiza/portfolio); check it out next to
this one once:

```bash
git clone https://github.com/nolimitbaiza/portfolio ../portfolio
python tools/serve.py        # then open http://localhost:8600/ai-grid-trader
node --test tests/engine.test.js
python -m pytest tests/test_forecast.py tests/test_rl.py   # after: pip install -r forecast/requirements.txt
```

GitHub Actions runs the model tests on every push, and the site's own checks with this checkout:
browser checks in Firefox, Chromium and WebKit, an upgrade check, and a production image smoke
test. The portfolio publishes the files listed in `publish.json` on the site every hour.

## Documentation

- [Methodology](docs/methodology.md): decision model, market data, revenue streams, costs and
  battery lifetime
- [User guide](docs/user-guide.md): presenting the demo, CSV uploads and accessibility
- [Development](docs/development.md): hosting, testing, data rebuilds and repository layout
- [Price forecasting](forecast/README.md): models, walk-forward results, and why the most accurate
  forecast wasn't the most profitable
- [Reinforcement learning vs. dynamic programming](rl/README.md): the same information, learned
  instead of solved

## Author

Built by **Baizak Isaev**, a computer science student at North American University interested in
renewable energy. [Website](https://baizakisaev.com) ·
[LinkedIn](https://www.linkedin.com/in/baizakisaev/) · baizak@baizakisaev.com

## License

**PolyForm Noncommercial 1.0.0** (see [LICENSE.md](LICENSE.md)). You may use, study and modify
this code for non-commercial purposes such as learning, research and personal projects.
**Commercial use requires a separate license**: contact baizak@baizakisaev.com or
[LinkedIn](https://www.linkedin.com/in/baizakisaev/).

Third-party parts keep their own terms: Plotly.js (`assets/vendor/`, MIT license) and the market
data (each source's terms; the German data is CC BY 4.0, Bundesnetzagentur | SMARD.de).
