# Grid services, chosen every hour

A battery can earn from the same megawatt in two ways: **trade energy** (buy low, sell high) or
**sell grid services**, where the grid operator pays it per MW per hour to stand ready to push or
pull power when frequency drifts. Until now the demo held back a fixed 20% of the power for services
all year. Now the agent decides **every hour how much power to hold back**, from forecasts of both
energy and service prices and under each market's rules, and is scored on what actually happened.

Every result here counts **trading plus grid services, after battery wear**, against a hindsight
maximum that chooses both together. Wear here is the flat cost per cycle the demo used at the time;
with NREL's cell-ageing model, now the default ([battery-wear/](../battery-wear/README.md)), the hourly
agent's shares of the maximum are unchanged (94%, 58%, 84% and 65%). The energy forecast here is the
price-only LASSO the demo used at the time. Planning on the demo's current forecast, which also uses
the market operators' demand, wind and solar forecasts ([forecast/](../forecast/README.md)), raises
the hourly agent's 2025 shares to 94%, 59%, 87% and 70% (`FORECAST=lasso_x node grid-services/backtest.js`).

## The model

- **Levels.** In each hour (in Germany, each 4-hour block) the agent holds back none, part or all
  of its power, in whole steps of its charge grid. For the default 100 MWh / 25 MW battery:
  0, 4.2, 8.3, 12.5, 16.7, 20.8 or 25 MW.
- **Power held back can't be traded,** and the battery must keep enough energy, and enough room, to
  deliver it in either direction for as long as the market requires. So each level narrows the
  charge window the trades must stay in: holding 25 MW in California (one hour of regulation each
  way) keeps 25 MWh above the floor and 25 MWh below the ceiling.
- **Paid for availability:** MW held × that hour's service price × 95% availability.
- **Committed when the market requires.** Day-ahead markets commit all of tomorrow's blocks at the
  bid deadline the day before, before tomorrow's energy prices are known. Real-time markets decide
  each block as it starts. Once committed, a block can't change.
- **Planned exactly.** Within each block, dynamic programming over (charge level, mode) as before,
  inside that level's charge window; across blocks, the level that maximises the block's income
  plus the value of what follows. Every hour the agent re-plans on its forecasts and executes the
  next hour. Hindsight runs the same optimisation once over the year on actual prices: the most any
  strategy could earn from trading and services together.
- **Service-price forecast:** the same hour's average over the past 7 days. Service prices are
  steady compared with energy prices, so a simple average does well; 7 days was chosen on 2024
  (below). The energy forecast is the trained LASSO model from [forecast/](../forecast/README.md).

| Market | Service | Energy per MW held, each way | Block | Committed |
|---|---|---|---|---|
| California | Regulation up + down, day-ahead (CAISO) | 60 minutes | 1 hour | the day before, bids close 10:00 |
| Texas | Regulation up + down, day-ahead (ERCOT) | 30 minutes (NPRR 1282) | 1 hour | the day before, 10:00 |
| Germany | FCR, primary frequency reserve (regelleistung.net) | 15 minutes | 4 hours | auction at 08:00 the day before |
| South Australia | The six contingency FCAS markets (AEMO) | 10 minutes | 1 hour | in real time, as each hour starts |

The prices are every hour of 2024 and 2025 from each operator's public data
([tools/build_services.py](../tools/build_services.py) lists the files); the demo's "Grid services
price" setting scales them, so its default is the year's real average.

## Results: 2025, out of sample

Share of the hindsight maximum (trading plus services), default battery, planning on the trained
energy forecast:

| Market | Hindsight maximum | Old demo: fixed 20% | Best fixed share, picked knowing 2025 | Fixed share picked on 2024 | **Chosen every hour** | Planning on actual service prices |
|---|---|---|---|---|---|---|
| California | $1.72M | 68% | 89% (20.8 MW) | n/a | **94%** | 94% |
| Texas | $1.82M | 51% | 52% (all 25 MW) | 52% (all) | **58%** | 60% |
| Germany | €4.37M | 71% | 78% (16.7 MW) | 72% (all) | **84%** | 85% |
| South Australia | A$9.07M | 63% | 63% (none) | 63% (none) | **65%** | 59% |

"Old demo" is what the demo used to do: 20% of the power held back all year and no energy kept
for delivering it, so it is slightly flattered. California has no out-of-sample forecast for 2024,
so nothing could be picked on 2024 there.

Where the money comes from, chosen every hour vs. hindsight:

| Market | Trading, after wear | Grid services | Power held on average | Hindsight: trading + services, held |
|---|---|---|---|---|
| California | $0.26M | $1.35M | 22.8 MW | $0.34M + $1.37M, 23.0 MW |
| Texas | $0.18M | $0.88M | 23.4 MW | $1.11M + $0.71M, 19.3 MW |
| Germany | €1.18M | €2.51M | 20.3 MW | €2.02M + €2.34M, 19.3 MW |
| South Australia | A$5.52M | A$0.39M | 8.2 MW | A$8.50M + A$0.57M, 6.5 MW |

**Choosing the settings on 2024.** The service-price forecast (the past 1, 7 or 28 days) and the
best fixed share were chosen on 2024 in Texas, Germany and South Australia, then tested once on 2025:

| 2024 | Hindsight maximum | Best fixed share | Hourly, 1 day | **7 days** | 28 days | Actual service prices |
|---|---|---|---|---|---|---|
| Texas | $2.88M | 68.4% (all) | 67.9% | **67.9%** | 66.4% | 67.1% |
| Germany | €4.30M | 79.0% (all) | 84.0% | **84.8%** | 84.5% | 83.0% |
| South Australia | A$12.43M | 52.3% (none) | 51.4% | **58.4%** | 58.6% | 57.2% |
| Mean | | | 67.7% | **70.4%** | 69.8% | |

## What it shows

1. **Choosing hourly beats any fixed share.** In every 2025 market the hourly choice beat the best
   fixed share, even one picked knowing how 2025 turned out: by 5 to 6 points in California, Texas
   and Germany, and 2 in South Australia. Against the share a planner would actually have picked on
   2024, the margin is up to 12 points (Germany). No single share is right: Germany's best fixed
   share was "all of it" in 2024 and two-thirds in 2025. The hourly agent held all 25 MW in 78% of
   2025's hours and nothing in 11%, and held less on days with a wide price spread: 19 MW on average
   on the widest quarter of days, 22 MW on the narrowest.
2. **One honest exception.** In Texas in 2024, simply holding all 25 MW for regulation all year did
   0.5 points better than choosing hourly (68.4% vs. 67.9%). The hourly agent gave up a little
   regulation income for trades that didn't quite pay it back.
3. **A better forecast of one input can do worse.** In South Australia, planning on the *actual*
   service prices earned 59% of the maximum, below the 65% from a plain weekly average. FCAS prices
   there spike at the same moments as energy prices. Seeing the service spike coming but not the
   energy spike (the energy forecast misses most of them), the agent commits its power to services
   exactly when trading would have paid more: trading fell from A$5.52M to A$4.62M while services
   rose only from A$0.39M to A$0.74M. Forecast errors interact, so each input's forecast is judged by
   what the whole plan earns, as with the energy forecast.
4. **Services are the easy part.** In California, Texas and Germany the agent earns as much from
   services as hindsight does, or more, and loses its ground on trading. The remaining gap is the
   energy forecast, which is why outside information for the forecast came next (it has since been
   added: see the note at the top).
5. **The headline moves.** In Germany the default battery now earns €3.69M a year from trading and
   services, against €3.11M with the fixed share, and €3.61M more than the rule-based bot, which
   holds a fixed 20% for services. In California the year's income rises from $1.17M to $1.62M, and
   the battery's lifetime value turns from −$0.8M to +$3.6M.

## Limits

- **Price-taker.** A 25 MW battery is large next to South Australia's FCAS markets and ERCOT's
  regulation market, and prices fall as batteries join them: the hindsight maximum in Texas fell
  from $2.88M in 2024 to $1.82M in 2025, mostly from services.
- **Paid for being ready, never called.** The energy a battery actually delivers when regulation or
  FCR is activated isn't modelled, nor its wear, nor CAISO's mileage payments. Up and down roughly
  balance over time, but they add cycling: if regulation moved a tenth of the energy
  held each hour, California's battery would run about 100 more cycles a year, roughly $50k of wear,
  4% of its services income.
- **One product per market,** both directions together. A real battery might split its power
  across products (in Germany, aFRR paid more than FCR on average in 2025; it isn't modelled).
- **Block timing is approximate.** Germany's FCR blocks are four *local* hours; the demo's hours are
  standard time, so in summer each block is shifted by one hour. South Australia's FCAS is dispatched
  every 5 minutes; here it is decided for each hour as the hour starts.
- **The gate uses the same energy forecast.** At a day-ahead deadline the agent plans tomorrow on the
  forecast it has then. Here that forecast saw prices only; a real trader would also see tomorrow's
  load and weather forecasts, as the demo's forecast now does.
- **Availability is a flat 95%.**

## Reproduce

```bash
python tools/fetch_data.py raw --year 2025                  # service prices are among the downloads
python tools/build_services.py raw --year 2025              # every hour of 2025 -> assets/data/services-*.js
python tools/build_services.py raw-2024 data/history/2024 --year 2024 --all-days
python -m forecast.backtest                                 # the out-of-sample energy forecasts it plans on
node grid-services/backtest.js                              # both years, every strategy (about 6 minutes)
node --test tests/engine.test.js                            # includes the grid-services tests
```

The tests check that the power held back always follows the market's rules (levels, blocks,
charge windows), that holding nothing reproduces trading alone exactly, that worthless services are
never sold and very valuable ones always are, that decisions use only service prices known at the
time, and that hindsight is still the maximum.
