# Battery wear from a cell-ageing model

Until now the demo charged every strategy a **flat cost per cycle**: 20% of the battery's capacity
lost over 6,000 cycles, plus 1% a year of calendar fade, whatever the battery actually did. Real
lithium-ion cells don't age like that. They age faster when they sit charged, when it's warm, and
when they cycle deeper or harder, and calendar ageing slows as the cells get older.

Now battery wear comes from **NREL's ageing model for grid-scale LFP cells**, used in two places:

- **The books.** Every strategy's 15-year life (battery health, when new cells are bought, NPV)
  follows the model, run on the charge path that strategy actually took over the year.
- **The agent's prices.** The agent plans with two wear prices taken from the same model: one per
  full cycle, and one for every 15 minutes spent sitting charged.

The demo's "Wear model" switch keeps the flat cost per cycle for comparison. The figures here were
computed when the demo's forecast saw prices only; it now also uses the grid operators' demand, wind
and solar forecasts ([forecast/](../forecast/README.md)), and the current results are in the
[main README](../README.md#results).

## The model

NREL's [BLAST-Lite](https://github.com/NatLabRockies/BLAST-Lite) model `Lfp_Gr_250AhPrismatic`
(Paul Gasper, NREL, now the National Laboratory of the Rockies), fitted to lab ageing tests of
large-format (250 Ah) LFP–graphite cells, the kind grid batteries use. Test data:
[doi.org/10.1016/j.est.2023.109042](https://doi.org/10.1016/j.est.2023.109042). BLAST-Lite is
open source (copyright 2023 Alliance for Energy Innovation, LLC; BSD-3-Clause licence in the
repository, Apache on PyPI). This project ports the model's equations to JavaScript
(`assets/engine.js`, "battery ageing"); no NREL code is included.

Capacity lost is the sum of two parts, each a power law updated day by day:

| Part | Grows with | Faster when |
|---|---|---|
| Calendar ageing | time^0.526 | warmer; the cells sit at a higher charge (through the graphite electrode's potential) |
| Cycling ageing | equivalent full cycles^0.828 | deeper cycles; higher charge and discharge rates |

From each simulated day the engine takes the equivalent full cycles, the depth (highest minus
lowest charge), the average charge or discharge rate, and the calendar rate averaged over the day's
charge levels at the set cell temperature (25 °C by default). It repeats the year 15 times. As the
cells fade, the same swings in charge move less energy, which matches the lifetime model, where
trading revenue falls with battery health.

**Packs, not cells.** NREL's rule of thumb is that a pack lasts 20–30% less than its cells, so the
fade here is **1.25 times** a single cell's. When new cells are bought (at 80% health, as before),
each batch ages from new and the battery's health is the size-weighted mix of its batches.

## Checked against NREL's code

`check_blast.py` runs BLAST-Lite 1.1.3, unmodified, on six charge paths written by `paths.js`, and
compares the capacity left with the port's. Pack (1.25× fade), 25 °C, 15 years of the same year:

| Charge path | NREL after 15 years | Port | Largest gap, any year |
|---|---|---|---|
| Resting at 50% | 94.85% | 94.85% | 0.00 points |
| Resting at 90% | 92.17% | 92.17% | 0.00 points |
| One 10–90% cycle a day | 83.56% | 83.54% | 0.03 points |
| Two 10–90% cycles a day | 73.21% | 72.92% | 0.29 points |
| The agent's 2025 German year | 88.24% | 88.20% | 0.04 points |
| The rule-based bot's 2025 German year | 75.23% | 75.06% | 0.16 points |

Calendar ageing matches exactly. On cycling the port is slightly more pessimistic, most likely
because it takes one step a day where BLAST-Lite also steps at each full cycle: with ageing that
slows as it builds up, a coarser step overstates it a little. Single cells (1.0×) agree as closely.
The tests (`tests/engine.test.js`) pin the port to BLAST-Lite's values for three of the paths.

## How the agent prices it

The planner needs prices it can add up step by step, so it uses two linear prices from the model,
valued at what new cells cost (the demo's "New cells" price):

- **Per full cycle:** cycle life is the number of 10–90% cycles, at about one a day, until cycling
  alone has cost 20% of capacity: **6,696 cycles** at 25 °C. That gives about **€350 per cycle** in
  Germany, **$450** in California and Texas and **A$800** in South Australia (the flat model
  assumed 6,000 cycles: €400, $500, A$900).
- **Per 15 minutes spent charged:** the extra calendar ageing of sitting above the lowest allowed
  charge, at the model's average rate over the 15-year life. Sitting at 90% rather than 10% costs
  about **€155 a day** in Germany at 25 °C, and €279 at 35 °C.

The planner charges the holding price to every charge level at every step, and the year's ledger
charges every strategy (agent, bot and hindsight) for both, so the comparison stays fair.

## Results: 2025, out of sample

Default 100 MWh / 25 MW battery, the agent on the trained price forecast choosing grid services
every hour, the rule-based bot holding 20% for services. NREL's model at 25 °C, with the flat model
in brackets:

| Market | Wear per cycle | Agent's year | Of which wear | Cycles | Hours at ≥60% charge | Lifetime value (NPV) | New cells in 15 years | Health at 15 years |
|---|---|---|---|---|---|---|---|---|
| California | $450 ($500) | $1.58M ($1.62M) | $73k, $41k of it sitting charged | 71 (67) | 4,913 (5,799) | +$3.7M (+$3.6M) | 0 (0) | 91.5% |
| Texas | $450 ($500) | $1.04M ($1.06M) | $55k, $27k | 62 (60) | 1,421 (2,671) | −$13.9M (−$14.0M) | 0 (0) | 93.0% |
| Germany | €350 (€400) | €3.66M (€3.69M) | €83k, €28k | 156 (152) | 3,646 (3,826) | +€8.2M (+€7.5M) | 0 (1) | 88.2% |
| South Australia | A$800 (A$900) | A$5.89M (A$5.91M) | A$353k, A$50k | 380 (376) | 2,419 (2,455) | +A$5.2M (+A$3.8M) | 0 (1) | 80.8% |

The rule-based bot, same model: 428, 460, 497 and 390 cycles a year; one set of new cells in
California, Texas and Germany; lifetime value −$9.6M, −$21.4M, −€21.2M and −A$30.6M (flat model:
−$10.2M, −$21.8M, −€21.6M, −A$32.4M).

**Not telling the agent what sitting charged costs.** The same books, but the agent only knows the
price per cycle:

| Market | Hours at ≥60% charge, told / not told | Agent's year, told / not told | NPV, told / not told |
|---|---|---|---|
| California | 4,913 / 5,748 | $1.584M / $1.578M | +$3.71M / +$3.66M |
| Texas | 1,421 / 2,729 | $1.038M / $1.036M | −$13.91M / −$13.86M |
| Germany | 3,646 / 3,793 | €3.657M / €3.671M | +€8.24M / +€8.36M |
| South Australia | 2,419 / 2,463 | A$5.894M / A$5.895M | +A$5.24M / +A$5.24M |

**Calibration.** Over 15 years, the agent's wear bill against the capacity the model says its
operation uses up (beyond resting at the lowest charge), valued at new-cell prices:

| Market | Agent: billed / used | Ratio | Bot: billed / used | Ratio |
|---|---|---|---|---|
| California | $1.10M / $1.07M | 1.03 | $3.56M / $3.12M | 1.14 |
| Texas | $0.82M / $0.85M | 0.97 | $3.83M / $3.33M | 1.15 |
| Germany | €1.24M / €1.25M | 0.99 | €3.18M / €2.83M | 1.13 |
| South Australia | A$5.30M / A$4.73M | 1.12 | A$5.84M / A$5.19M | 1.13 |

**How sure.** NREL gives a spread of ±15% per standard deviation in how fast cells age. The
agent's lifetime value at −2σ, −1σ, the central case, +1σ and +2σ (new cells bought in brackets):

| Market | −2σ | −1σ | Central | +1σ | +2σ |
|---|---|---|---|---|---|
| California | +$3.73M (0) | +$3.72M (0) | +$3.71M (0) | +$3.70M (0) | +$3.69M (0) |
| Texas | −$13.90M (0) | −$13.90M (0) | −$13.91M (0) | −$13.92M (0) | −$13.92M (0) |
| Germany | +€8.37M (0) | +€8.30M (0) | +€8.24M (0) | +€8.17M (0) | +€8.11M (0) |
| South Australia | +A$6.32M (0) | +A$5.77M (0) | +A$5.24M (0) | +A$3.89M (1) | +A$3.63M (1) |

**Cell temperature, Germany:**

| Cell temperature | Cycle life | Wear per cycle | Sitting at 90%, per day | Agent's year | Cycles | NPV | Health at 15 years |
|---|---|---|---|---|---|---|---|
| 15 °C | 4,921 | €500 | €83 | €3.63M | 147 | +€8.1M | 88.9% |
| 20 °C | 5,756 | €400 | €114 | €3.65M | 154 | +€8.2M | 88.6% |
| 25 °C | 6,696 | €350 | €155 | €3.66M | 156 | +€8.2M | 88.2% |
| 30 °C | 7,751 | €300 | €209 | €3.66M | 158 | +€8.2M | 87.2% |
| 35 °C | 8,929 | €250 | €279 | €3.68M | 162 | +€8.3M | 85.6% |

## What it shows

1. **The year barely moves; the lifetime does.** The agent's year falls by 2% or less in every market,
   but no market needs new cells within 15 years any more, so lifetime value rises: Germany from
   +€7.5M to +€8.2M, South Australia from +A$3.8M to +A$5.2M. The flat model's 1% a year of calendar
   fade is linear; NREL's slows with age (time^0.526), and that is most of the difference.
2. **The bot wears its battery out.** Its operation uses up 2.3 to 3.9 times the capacity the
   agent's does in California, Texas and Germany (€2.8M of cells over 15 years against €1.2M in
   Germany), and it needs new cells in all three. Cycling on spreads that don't pay for the wear
   costs even more than the flat model said.
3. **Pricing time spent charged changes behaviour more than value.** Told what sitting charged
   costs, the agent keeps a lower charge: in Texas it spends half as many hours at 60% or more. But
   lifetime value moves by under 1.5% either way. The holding price values lost capacity at what new
   cells cost, and that overstates it when no new cells are bought within 15 years and grid-services
   income doesn't depend on capacity. The price is right for a battery that will need new cells,
   and slightly too cautious for one that won't.
4. **Linear prices are a fair stand-in.** The agent's bill over 15 years is within 3% of the capacity
   it uses up in California, Texas and Germany, and 12% over in South Australia. Cycling ageing slows
   as it builds up (cycles^0.828), so a flat price per cycle overcharges batteries that cycle a lot:
   the ~400-cycle years (South Australia, and the bot everywhere) are billed 12–15% more than they use.
5. **Heat costs health, not much money.** From 15 °C to 35 °C, health at 15 years falls from 88.9%
   to 85.6%, but lifetime value doesn't fall, because no new cells are needed either way and lost
   capacity only costs a share of trading income.
6. **The uncertainty matters most where wear decides replacements.** NREL's spread in ageing moves
   Germany's value by ±2% at two standard deviations, but in South Australia, where the agent cycles
   380 times a year, ageing 15% faster than expected brings a set of new cells into the 15 years and
   cuts the value by A$1.4M.

## Limits

- **Outside the tests' range.** The model was fitted to cycles of 80–100% depth at 10–45 °C, with low
  charge and discharge rates. The agent's cycles are often shallower; the model is used beyond its
  data there.
- **The temperature effect on cycling is a fitting artefact.** NREL notes that cycling fade was nearly
  the same across temperatures in the tests, and the fitted cycling term ended up *slower* when warm,
  absorbing temperature effects the calendar term doesn't. That is why the price per cycle falls from
  €500 at 15 °C to €250 at 35 °C. Read the temperature results as the calendar effect plus noise.
- **Cell temperature is fixed.** A real battery's temperature follows the weather and its own heat,
  and keeping it cool costs electricity, which isn't counted.
- **The pack factor is a rule of thumb.** 1.25× a cell's fade sits inside NREL's 20–30% range, but a
  real pack's depends on its design and cooling.
- **The prices are linear.** The planner sees a constant price per cycle and per hour charged; the
  books use the full non-linear model. Calibration above shows how far apart they are.
- **No resistance growth or power fade.** Only lost capacity is modelled; the battery's power and
  efficiency stay as new.

## Reproduce

```bash
node battery-wear/analysis.js                                # every table above (a few minutes)
node tools/case_study_numbers.js                             # the headline tables; --flat for the flat model
node --test tests/engine.test.js                             # includes the ageing tests

# Checking the port against NREL's code (in a separate Python environment):
node battery-wear/paths.js                                   # charge paths -> battery-wear/paths.json
pip install blast-lite==1.1.3 --no-deps --ignore-requires-python
python battery-wear/check_blast.py                           # -> battery-wear/validation.json
```

BLAST-Lite's other dependencies download weather data and aren't needed: `check_blast.py` stands
in for them. The tests check that the port matches BLAST-Lite on three reference paths, that sitting
charged and heat cost more, that the agent prices both, that every strategy is charged for both, and
that each batch of new cells ages from new.
