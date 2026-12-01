# Methodology

How the agent makes decisions, which data it uses, and how the financial results are calculated.

[Back to the project overview](../README.md)

## How the agent decides

Every 15 minutes over 48 hours, the agent chooses how much to charge, discharge or hold.
Its reward is:

```
reward = arbitrage cash − battery wear − micro-cycling penalty
```

- **Arbitrage cash:** sale revenue minus purchase cost, after efficiency losses.
- **Battery wear:** each MWh moved is charged a share of the per-cycle wear cost, so trades whose
  price gap doesn't beat it are skipped, and every 15 minutes spent charged is charged the extra
  ageing that costs. Both prices come from NREL's cell-ageing model ([below](#battery-wear)).
- **Micro-cycling penalty:** starting a new charge or discharge run has a cost, so the agent
  commits to a few clean cycles instead of chasing every price wiggle.

The state is *(time, state of charge, current mode)*. The decision table is computed with exact
Bellman updates: the same answer a fully trained Q-learning agent converges to, in milliseconds
and reproducible every time.

**Trained forecast (the default for real markets).** The agent never sees the real future. Every
hour it gets a fresh 24-hour forecast, re-plans, executes the next hour, and is scored on the
prices that actually happened. The forecast comes from a LASSO regression for each hour of the
day on the same hour's price one, two and seven days earlier, recent prices, the calendar, the
height of the sun, and the market operator's own published forecasts of demand, wind and solar
(Texas: demand only), each used only from the time it was published. It is trained on data back to
2023 and retrained every month (walk-forward). It was chosen over a naive forecast, gradient-boosted
trees and both models on prices alone by what the agent earned on each in 2024 and 2025, not by
forecast error; method and results are in [forecast/README.md](../forecast/README.md).

**Grid services, chosen every hour.** Each hour (in Germany, each 4-hour block) the agent also
decides how much of its power to hold back for frequency services: none, part or all of it. Power
held back is paid per MW per hour for being available, can't be traded, and narrows the charge
window, so the battery always keeps enough energy and room to deliver it for as long as the market
requires (60 minutes in California, 30 in Texas, 15 for Germany's FCR, 10 in South Australia).
Day-ahead markets commit the next day's blocks at the bid deadline the day before (10:00 in
California and Texas, 08:00 in Germany); South Australia decides each hour as it starts. The
agent plans on the energy forecast and a service-price forecast (the same hour's average over the
past week), with dynamic programming inside each block and across blocks. The *Grid services*
switch on the Revenue streams card can hold a fixed share instead. Rules, results against fixed
shares and limits are in [grid-services/README.md](../grid-services/README.md).

**Simulated forecast** (a what-if, and the only option for simulated markets). The actual prices
with a controlled error: it misses short spikes, flattens peaks and dips further ahead, and adds
correlated noise; the **Forecast error** slider sets how wrong it is. The *Of hindsight maximum*
figure compares either with perfect hindsight, the number a technical buyer will ask for.

The **rule-based bot** buys below the 3-hour average and sells above it, and holds the fixed share
of power for grid services all year. All three strategies are scored with the same accounting, on
trading plus grid services; perfect hindsight chooses trades and grid services together.

## Real market data

A full calendar year (365 days, 15-minute steps) for each market, currently **2025**:

| Market | Prices | Source |
|---|---|---|
| California | CAISO SP15 trading hub, day-ahead (USD) | [CAISO OASIS](https://oasis.caiso.com) |
| Texas | ERCOT Hub Average, real-time, 15-minute (USD) | [ERCOT](https://www.ercot.com/mktinfo/prices) |
| Germany | Germany-Luxembourg day-ahead (EUR) | Bundesnetzagentur / SMARD.de via [Energy-Charts](https://energy-charts.info), CC BY 4.0 |
| South Australia | NEM SA1 spot (AUD) | [AEMO](https://aemo.com.au) |

Times are each market's standard time all year (no daylight-saving jumps); hourly prices are
repeated across their quarter-hours. Each market's prices load only when that market is opened,
so the first visit stays light.

The trained forecast also uses the operators' published forecasts of demand, wind and solar, kept
in `data/outside` with the time each was published: CAISO OASIS, EIA-930 (ERCOT's demand
forecast), the German transmission operators' forecasts via Energy-Charts, and AEMO's pre-dispatch
outlook (PDPASA). Details are in [forecast/README.md](../forecast/README.md#outside-information).

**Full-year results.** For a real market, the page runs the agent through all 8,760 hours of the
year in the background (a few seconds), re-planning every hour on the trained forecast with a
24-hour look-ahead. Perfect hindsight is one optimisation over the whole year on actual prices.
Annual revenue, ROI and payback come from this, not from scaling up 48 hours. With the default
100 MWh / 25 MW battery on 2025 prices (`node tools/case_study_numbers.js`):

| Market | AI trading | AI grid services | Power held on average | Of hindsight max | Rule-based bot | ROI, all streams |
|---|---|---|---|---|---|---|
| California | $0.40M | $1.19M | 20.9 MW | 94% | −$0.08M | 15.7% |
| Texas | $0.23M | $0.84M | 22.9 MW | 59% | +$0.07M | 5.5% |
| Germany | €1.49M | €2.30M | 18.8 MW | 87% | +€0.07M | 18.5% |
| South Australia | A$5.92M | A$0.38M | 6.3 MW | 70% | +A$1.29M | 16.4% |

Revenue is after battery wear (NREL's model at 25 °C). The rule-based bot's figure is its trading plus the fixed share's
grid services. "All streams" adds capacity payments ([below](#revenue-streams)); ROI is on the
installed cost after any tax credit. Trading alone, with a fixed 20% held back (`node
tools/case_study_numbers.js --fixed`), the agent earns $0.87M, $0.75M, €2.54M and A$6.03M: 97%,
63%, 95% and 69% of the trading-only maximum.

The 48-hour chart opens on a representative window (the median price spread of the year), not a
cherry-picked one; any other day can be picked from the date menu.

**Kept up to date automatically.** Once a month, a GitHub Actions job (`refresh-data.yml`) checks
whether a newer complete calendar year is available. When it is (2026 prices once January 2027
starts), it downloads that year, rebuilds the price and grid-services files, runs the tests and
pushes the update. If a source hasn't published the whole year yet, the job fails and tries again
the next month. You can also run it from the **Actions** tab (*Refresh market data → Run
workflow*) and pick a year. Installed-cost benchmarks don't update automatically, and the results
in this README are for 2025.

## Why this trade?

Click any buy (▲) or sell (▼) marker, or use **explain the first trade** and step through with
*Previous / Next trade*. The panel reconstructs the decision from the plan the agent was following
at that moment (in forecast mode, its hourly re-plan and the forecast it had then):

- **Buys:** the price paid, when and at what forecast price it planned to sell, the cost per stored
  MWh after efficiency losses, battery wear, the expected margin, and what actually happened.
- **Sells:** what the energy cost when it was bought (or, for energy already in the battery, the
  planned cheaper refill), the margin, and whether the forecast showed better prices later.
- What the rule-based bot did at the same moment.

## Revenue streams

Energy trading is only one way a battery earns. The **Revenue streams** section adds:

- **Grid services:** power held back for frequency services, paid per MW per hour of
  availability (95%). Choosing hourly, the AI decides how much every hour ([above](#how-the-agent-decides));
  with a fixed share, it holds the *Fixed share for grid services* all year, as the rule-based bot
  always does. Power held back can't be traded, and both simulations account for that.
- **Capacity payments:** paid per kW per year for being available at peak; counted in full for a
  4-hour battery, proportionally less for shorter ones.
- **Co-located solar:** panels at 1.3× their inverter rating clip on sunny middays; a DC-coupled
  battery stores that energy for free. Solar output is *simulated* for the region, not measured.
  Clipping alone adds little; the bigger real benefits of pairing with solar (shared grid
  connection, tax credits) aren't modelled.

**Grid-services prices are every hour of 2025** for products a battery can sell with the same
megawatt held back; the *Grid services price* slider scales them, and starts at the year's average:

| Market | Product | 2025 average, per MW per hour | Source |
|---|---|---|---|
| California | Regulation up + regulation down, day-ahead (mileage not included) | $7.2 | CAISO OASIS |
| Texas | Regulation up + regulation down, day-ahead | $4.6 | ERCOT |
| Germany | FCR (primary frequency reserve) | €15.2 (aFRR up + down: €33.6) | regelleistung.net |
| South Australia | Six contingency FCAS markets combined (raise and lower, 6 s / 60 s / 5 min) | A$5.6 | AEMO |

In South Australia the fixed share is none by default, because trading pays far more there;
choosing hourly, the AI still holds 8 MW on average: all its power in 28% of hours and none in 64%,
more on days when FCAS prices are high. Prices tend to
fall as more batteries join these small markets. **Capacity payments are an illustrative
assumption:** California pays for capacity through resource adequacy contracts, whose prices vary
widely; Texas (an energy-only market), Germany and Australia's NEM have no capacity payment.

## Costs and tax credit

Default installed costs are 2025 benchmarks for a utility-scale 4-hour battery, all-in
(equipment, installation and grid connection), in each market's currency:

| Market | Installed cost | New cells (battery part) | Basis |
|---|---|---|---|
| California | $280/kWh, minus a 30% investment tax credit | $150/kWh | BloombergNEF 2025 US turnkey average ($219) + ~$60 installation and grid connection (Ember, 2025); federal storage ITC (IRC §48E) |
| Texas | $280/kWh, minus a 30% investment tax credit | $150/kWh | The same US benchmark and tax credit as California |
| Germany | €205/kWh | €120/kWh | BloombergNEF 2025 Europe turnkey average ($177 ≈ €155) + ~€50 installation and grid connection |
| South Australia | A$385/kWh | A$265/kWh | CSIRO GenCost 2025-26, 4-hour battery (A$265 battery + A$120 balance of plant) |

The **Tax credit** slider (under *More settings*) lowers the upfront cost; O&M is still charged on
the full installed cost. The US credit has eligibility rules (including foreign-entity sourcing
limits) and phases down from the early 2030s, so check a real project with a tax adviser.

## Battery wear

Battery wear comes from NREL's ageing model for large-format LFP cells, the kind grid batteries
use ([BLAST-Lite](https://github.com/NatLabRockies/BLAST-Lite), `Lfp_Gr_250AhPrismatic`, ported to
JavaScript and checked against NREL's own code). Capacity is lost to **calendar ageing**, faster
when warm and when the cells sit charged, and to **cycling**, faster for deeper cycles and higher
rates; both slow down as they build up. Packs are taken to age 1.25 times as fast as single cells
(NREL's rule of thumb: a pack lasts 20–30% less than its cells). The **Cell temperature** slider
(default 25 °C) sets the temperature the cells are held at.

The agent plans with two prices from the same model, valued at the cost of new cells:

- **Per full cycle:** new cells for the 20% of capacity that cycling alone uses up over its cycle
  life (6,696 cycles of 10–90% at 25 °C): about $450, €350 and A$800. The *Wear cost per cycle*
  slider starts there.
- **Per 15 minutes spent charged:** the extra calendar ageing of sitting above the lowest allowed
  charge. Sitting at 90% rather than 10% costs about €155 a day in Germany at 25 °C.

The **Wear model** switch on the lifetime card swaps in the old flat model for comparison: 20% of
capacity over a set cycle life (default 6,000 cycles: $500, €400, A$900 per cycle) plus 1% a year
of calendar fade, with no price for sitting charged. The validation, the 2025 results under both
models, and the limits (the model was fitted to deep cycles at 10–45 °C) are in
[battery-wear/README.md](../battery-wear/README.md).

## Battery lifetime

Years of cash flow with *physical* battery wear instead of the agent's internal wear price: NREL's
model runs on the charge path each strategy actually took over the year, repeated for every year of
the project. Below 80% health, new cells restore it (getting 3% cheaper each year), and each batch
of new cells ages from new. O&M is 1.5% of the installed cost a year, and trading revenue scales
with health. The AI and the rule-based bot are shown side by side: lifetime value (NPV), IRR,
payback, new cells needed, health over time, cumulative cash, and cycles per year against a typical
365-cycle-a-year warranty. A button sets the agent's wear price to the physical wear the
assumptions imply. Financing, other taxes and residual value aren't modelled.

With the defaults (100 MWh / 25 MW, 2025 prices and costs, 8% discount rate, 15 years), for the
AI agent:

| Market | Revenue per year | Lifetime value (NPV) | IRR | Payback |
|---|---|---|---|---|
| California (30% tax credit) | $3.08M | +$3.7M | 11.0% | 7.2 years |
| Texas (30% tax credit) | $1.07M | −$13.6M | −7.0% | Not within 15 years |
| Germany | €3.78M | +€9.2M | 14.9% | 5.8 years |
| South Australia | A$6.30M | +A$8.2M | 11.5% | 6.8 years |

The agent needs no new cells within 15 years in any market; health at 15 years is 92%, 93%, 88%
and 81%. The rule-based bot cycles three to seven times as much in California, Texas and Germany,
needs new cells there, and loses money over the project life in all four markets. Installed cost, the tax
credit, and the services and capacity prices are the big levers; set them to your own numbers.

> Results are illustrative. For real markets, annual figures come from simulating a full year; for
> the simulated scenarios they scale a 48-hour window. The trained forecasts are out of sample.
> Past prices don't guarantee future revenue.
