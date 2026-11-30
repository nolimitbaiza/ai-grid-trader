// Battery wear from NREL's LFP cell model vs a flat cost per cycle, on a year of real prices (2025).
// Same battery, books and engine as the demo (assets/engine.js): 100 MWh / 25 MW, the agent on the
// trained price forecast, choosing grid services every hour; the rule-based bot holds the fixed share.
//   1. Each market with NREL's model (the demo's default) and with the flat model.
//   2. Ablation: NREL's model scores the books, but the agent is not told what sitting charged costs
//      (it keeps the same price per cycle). What pricing it is worth.
//   3. Cell temperature (Germany): 15–35 °C.
//   4. How sure the lifetime numbers are: NREL's spread in how fast cells age (±15% per standard deviation).
//   5. Calibration: the agent's wear bill over 15 years vs the capacity NREL's model says it uses up.
// Run with:  node battery-wear/analysis.js [market,...]   (Node 18+, no installs; a few minutes)
// Writes battery-wear/results.json.
"use strict";
const fs = require("node:fs");
const path = require("node:path");

const ROOT = path.join(__dirname, "..");
const E = require(path.join(ROOT, "assets", "engine.js"))();
global.window = {};
const DATA = path.join(ROOT, "assets", "data");
require(path.join(DATA, "markets.js"));
require(path.join(DATA, "services.js"));
const SV = global.window.GRID_SERVICES;

// The demo's defaults (MARKET_DEFAULTS and LIFE in assets/app.js).
const MARKETS = {
  caiso: { cur: "$", capex: 280, aug: 150, itc: 30, res: 20, capp: 60 },
  ercot: { cur: "$", capex: 280, aug: 150, itc: 30, res: 20, capp: 0 },
  de: { cur: "€", capex: 205, aug: 120, itc: 0, res: 20, capp: 0 },
  sa: { cur: "A$", capex: 385, aug: 265, itc: 0, res: 0, capp: 0 },
};
const LIFE = { calendarFade: 0.01, augmentAt: 0.8, augDecline: 0.03, omPct: 0.015, warrantyCycles: 365, availability: 0.95 };
const CAP = 100, PW = 25, YEARS = 15, DISC = 0.08, CLIFE = 6000, SPREAD = 0.15;
const BASE = { cap: CAP, pw: PW, eff: 88, frag: 300, lo: 10, hi: 90, life: YEARS };
const want = process.argv[2] ? process.argv[2].split(",") : Object.keys(MARKETS);

const wearFor = (b) => Math.round((0.2 * CAP * 1000 * b.aug) / (b.wm === "nrel" ? E.cycleLife(b) : CLIFE) / 50) * 50;
const round = (v, d = 0) => Math.round(v * 10 ** d) / 10 ** d;

function load(key) {
  require(path.join(DATA, `prices-${key}.js`));
  require(path.join(DATA, `services-${key}.js`));
  require(path.join(DATA, `forecast-${key}.js`));
  const d = global.window.GRID_MARKETS[key];
  return { label: d.label, year: d.year, prices: Float64Array.from(d.prices), start: E.parseNaive(d.start),
           svc: E.decodeSeries(global.window.GRID_SERVICE_PRICES[key]), model: E.decodeForecast(global.window.GRID_FORECASTS[key]) };
}

// How a year's charge path sits: average charge and hours a year at 60% or more.
function socStats(soc) {
  let sum = 0, high = 0;
  for (let t = 0; t < soc.length; t++) { sum += soc[t]; if (soc[t] >= 0.6 * CAP - 1e-9) high++; }
  return { meanSoc: round((100 * sum) / soc.length / CAP, 1), hoursHigh: Math.round((high * E.DT * 365) / (soc.length / E.STEPS_PER_DAY)) };
}

// The year (agent and bot) for battery b, plus the 15-year lifetime of each.
function year(key, m, data, b, scale = E.PACK_FADE) {
  const bot = { ...b, pw: PW * (1 - m.res / 100) };
  const y = E.annual(data.prices, data.start, b, { mode: "forecast", model: data.model, keepSoc: true, bot,
    services: { ...E.SERVICE_RULES[key], prices: data.svc, fallback: SV[key].svc, availability: LIFE.availability } });
  const days = Math.floor(data.prices.length / E.STEPS_PER_DAY);
  let fixed = 0;
  for (let h = 0; h < days * 24; h++) fixed += ((PW * m.res) / 100) * data.svc[h] * LIFE.availability;
  return { y, k: y.scale, fixed };
}
function life(m, x, services, k, fade) {
  const capexGross = CAP * 1000 * m.capex, capex = capexGross * (1 - m.itc / 100);
  return E.lifetime({
    years: YEARS, capex, omBase: capexGross, capKWh: CAP * 1000, trading: x.revenue * k, cyclesPerYear: x.cycles * k,
    other: services * k + m.capp * PW * 1000 * Math.min(1, CAP / PW / 4), cycleLife: CLIFE, calendarFade: LIFE.calendarFade,
    augmentAt: LIFE.augmentAt, augCost: m.aug, augDecline: LIFE.augDecline, omPct: LIFE.omPct, discount: DISC,
    warrantyCycles: LIFE.warrantyCycles, fade,
  });
}
const summary = (m, x, services, k, fade) => {
  const l = life(m, x, services, k, fade);
  return { total: round((x.net + services) * k), trading: round(x.net * k), wear: round(x.wear * k), holdWear: round((x.holdWear || 0) * k),
           cycles: round(x.cycles * k), ...socStats(x.soc), npv: round(l.npv), irr: l.irr == null ? null : round(100 * l.irr, 1),
           newCells: l.augments, health15: round(100 * l.rows[YEARS - 1].healthEnd, 1) };
};

const out = { year: null, markets: {} };
for (const key of want) {
  const m = MARKETS[key], data = load(key);
  out.year = data.year;
  const t0 = Date.now();
  const nrelB = { ...BASE, wm: "nrel", temp: 25, aug: m.aug };
  nrelB.wear = wearFor(nrelB);
  const flatB = { ...BASE, wm: "flat", aug: m.aug };
  flatB.wear = wearFor(flatB);
  const R = CAP * 1000 * m.aug;                         // new cells for the whole battery
  const res = { label: data.label, cur: m.cur, wearNrel: nrelB.wear, wearFlat: flatB.wear, cycleLife: Math.round(E.cycleLife(nrelB)) };

  // 1. NREL's model vs the flat model.
  const N = year(key, m, data, nrelB), F = year(key, m, data, flatB);
  const fadeOf = (x, scale) => E.ageCurve(x.ageing, YEARS, 25, scale);
  res.nrel = { ai: summary(m, N.y.ai, N.y.ai.services, N.k, fadeOf(N.y.ai)), bot: summary(m, N.y.bot, N.fixed / N.k, N.k, fadeOf(N.y.bot)) };
  res.flat = { ai: summary(m, F.y.ai, F.y.ai.services, F.k, null), bot: summary(m, F.y.bot, F.fixed / F.k, F.k, null) };

  // 2. Ablation: NREL's books, agent not told about sitting charged (flat model, NREL's price per cycle).
  const blind = year(key, m, data, { ...flatB, wear: nrelB.wear });
  const g = E.socGrid(nrelB), hc = E.holdCosts(nrelB, g);
  let hold = 0;
  for (let t = 0; t < blind.y.ai.soc.length; t++) hold += hc[Math.round(blind.y.ai.soc[t] / g.delta)];
  const bx = { ...blind.y.ai, net: blind.y.ai.net - hold, wear: blind.y.ai.wear + hold, holdWear: hold,
               ageing: E.ageingDays(blind.y.ai.soc, g.s0 * g.delta, CAP, 25) };
  res.blind = summary(m, bx, bx.services, blind.k, fadeOf(bx));

  // 4. How sure: lifetime NPV when cells age faster or slower (agent unchanged).
  res.spread = [-2, -1, 0, 1, 2].map((z) => {
    const scale = E.PACK_FADE * (1 + z * SPREAD);
    const l = life(m, N.y.ai, N.y.ai.services, N.k, fadeOf(N.y.ai, scale));
    const lb = life(m, N.y.bot, N.fixed / N.k, N.k, fadeOf(N.y.bot, scale));
    return { z, scale: round(scale, 4), npv: round(l.npv), newCells: l.augments, botNpv: round(lb.npv), botNewCells: lb.augments };
  });

  // 5. Calibration: the wear bill over 15 years vs the capacity used up (beyond resting at the lowest
  // charge level, which costs nothing in the bill), valued at the cost of new cells. No new cells here:
  // the fade curve of the original cells over 15 years.
  const rest = E.ageCurve(E.ageingDays(new Float64Array(365 * E.STEPS_PER_DAY).fill((BASE.lo / 100) * CAP), (BASE.lo / 100) * CAP, CAP, 25), YEARS, 25);
  res.calibration = {};
  for (const who of ["ai", "bot"]) {
    const x = N.y[who], used = (rest[YEARS] - fadeOf(x)[YEARS]) * R, billed = x.wear * N.k * YEARS;
    res.calibration[who] = { billed: round(billed), used: round(used), ratio: round(billed / used, 2) };
  }

  // 3. Cell temperature (Germany only: each run is a full year).
  if (key === "de") {
    res.temperature = [15, 20, 25, 30, 35].map((temp) => {
      const b = { ...nrelB, temp };
      b.wear = wearFor(b);
      const Y = temp === 25 ? N : year(key, m, data, b);
      const ai = summary(m, Y.y.ai, Y.y.ai.services, Y.k, E.ageCurve(Y.y.ai.ageing, YEARS, temp));
      const gg = E.socGrid(b);
      return { temp, cycleLife: Math.round(E.cycleLife(b)), wearPrice: b.wear, holdPerDay: round(E.holdCosts(b, gg)[gg.hi] * E.STEPS_PER_DAY),
               ...ai };
    });
  }
  out.markets[key] = res;
  console.error(`${key}: ${((Date.now() - t0) / 1000).toFixed(0)} s`);
}
fs.writeFileSync(path.join(__dirname, "results.json"), JSON.stringify(out, null, 1) + "\n");

const M = (cur, v, d = 2) => `${v < 0 ? "−" : ""}${cur}${(Math.abs(v) / 1e6).toFixed(d)}M`;
console.log(`\n${out.year}, agent on the trained forecast, grid services hourly. NREL's model at 25 °C vs flat:`);
console.table(Object.values(out.markets).map((r) => ({
  market: r.label, "wear/cycle": `${r.cur}${r.wearNrel} (flat ${r.wearFlat})`,
  "AI total": `${M(r.cur, r.nrel.ai.total)} (flat ${M(r.cur, r.flat.ai.total)})`, cycles: `${r.nrel.ai.cycles} (flat ${r.flat.ai.cycles})`,
  "mean charge": `${r.nrel.ai.meanSoc}% (flat ${r.flat.ai.meanSoc}%)`, "h ≥60%": `${r.nrel.ai.hoursHigh} (flat ${r.flat.ai.hoursHigh})`,
  NPV: `${M(r.cur, r.nrel.ai.npv, 1)} (flat ${M(r.cur, r.flat.ai.npv, 1)})`, "new cells": `${r.nrel.ai.newCells} (flat ${r.flat.ai.newCells})`,
  "health 15y": `${r.nrel.ai.health15}%`, "bot NPV": `${M(r.cur, r.nrel.bot.npv, 1)} (flat ${M(r.cur, r.flat.bot.npv, 1)})`,
})));
console.log("\nAblation: NREL's books, agent not told what sitting charged costs:");
console.table(Object.values(out.markets).map((r) => ({
  market: r.label, "total, told": M(r.cur, r.nrel.ai.total), "total, not told": M(r.cur, r.blind.total),
  "h ≥60%, told": r.nrel.ai.hoursHigh, "h ≥60%, not told": r.blind.hoursHigh, "health 15y, told": `${r.nrel.ai.health15}%`,
  "health 15y, not told": `${r.blind.health15}%`, "NPV, told": M(r.cur, r.nrel.ai.npv, 2), "NPV, not told": M(r.cur, r.blind.npv, 2),
})));
console.log("\nLifetime NPV as cells age faster or slower (±15% per standard deviation):");
console.table(Object.values(out.markets).map((r) => Object.fromEntries([["market", r.label],
  ...r.spread.map((s) => [`${s.z > 0 ? "+" : ""}${s.z}σ`, `${M(r.cur, s.npv, 1)} (${s.newCells})`])])));
console.log("\nCalibration: wear billed over 15 years vs capacity used up (NREL's model, valued at new cells):");
console.table(Object.values(out.markets).map((r) => ({ market: r.label,
  "AI billed": M(r.cur, r.calibration.ai.billed), "AI used": M(r.cur, r.calibration.ai.used), "AI ratio": r.calibration.ai.ratio,
  "bot billed": M(r.cur, r.calibration.bot.billed), "bot used": M(r.cur, r.calibration.bot.used), "bot ratio": r.calibration.bot.ratio })));
if (out.markets.de && out.markets.de.temperature) {
  console.log("\nGermany, by cell temperature:");
  console.table(out.markets.de.temperature.map((t) => ({ "°C": t.temp, "cycle life": t.cycleLife, "wear/cycle": `€${t.wearPrice}`,
    "€/day at 90%": t.holdPerDay, total: M("€", t.total), cycles: t.cycles, "h ≥60%": t.hoursHigh, NPV: M("€", t.npv, 1),
    "new cells": t.newCells, "health 15y": `${t.health15}%` })));
}
