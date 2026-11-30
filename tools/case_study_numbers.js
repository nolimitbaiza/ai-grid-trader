// Reproduces the results tables in the case study, README and docs/methodology.md: a full year on
// real prices and the 15-year lifetime, with the demo's default battery and settings for each market,
// the agent planning on the trained model's forecasts (and, for comparison, the simulated ±20% one).
// Run with:  node tools/case_study_numbers.js   (Node 18+, no installs needed; about a minute)
"use strict";
const path = require("node:path");
const fs = require("node:fs");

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
const CAP = 100, PW = 25, YEARS = 15, DISC = 0.08, CLIFE = 6000;
const wearFor = (aug) => Math.round((0.2 * CAP * 1000 * aug) / CLIFE / 50) * 50;
const M = (cur, v, d = 2) => `${v < 0 ? "−" : v > 0 ? "+" : ""}${cur}${(Math.abs(v) / 1e6).toFixed(d)}M`;
const pct = (v) => (v == null ? "—" : `${(v * 100).toFixed(1)}%`);

const rows = { trained: [], simulated: [] };
for (const [key, m] of Object.entries(MARKETS)) {
  require(path.join(DATA, `prices-${key}.js`));
  const data = global.window.GRID_MARKETS[key];
  const prices = Float64Array.from(data.prices), start = E.parseNaive(data.start);
  const battery = { cap: CAP, pw: PW * (1 - m.res / 100), eff: 88, frag: 300, lo: 10, hi: 90, wear: wearFor(m.aug) };
  const fcFile = path.join(DATA, `forecast-${key}.js`);
  let model = null;
  if (fs.existsSync(fcFile)) {
    require(fcFile);
    model = E.decodeForecast(global.window.GRID_FORECASTS[key]);
  }
  const capexGross = CAP * 1000 * m.capex, capex = capexGross * (1 - m.itc / 100);
  const services = PW * (m.res / 100) * SV[key].svc * 8760 * LIFE.availability;
  const capacity = m.capp * PW * 1000 * Math.min(1, CAP / PW / 4);

  const runs = { simulated: { mode: "forecast", fe: 20, seed: 42 } };
  if (model) runs.trained = { mode: "forecast", model };
  for (const [kind, opts] of Object.entries(runs)) {
    const y = E.annual(prices, start, battery, opts);
    const k = y.scale, energy = y.ai.net * k, total = energy + services + capacity;
    const life = E.lifetime({
      years: YEARS, capex, omBase: capexGross, capKWh: CAP * 1000, trading: y.ai.revenue * k, cyclesPerYear: y.ai.cycles * k,
      other: services + capacity, cycleLife: CLIFE, calendarFade: LIFE.calendarFade, augmentAt: LIFE.augmentAt,
      augCost: m.aug, augDecline: LIFE.augDecline, omPct: LIFE.omPct, discount: DISC, warrantyCycles: LIFE.warrantyCycles,
    });
    rows[kind].push({
      market: data.label, "AI trading": M(m.cur, energy).replace("+", ""), "of hindsight": `${Math.round((100 * y.ai.net) / y.hind.net)}%`,
      bot: M(m.cur, y.bot.net * k), "ROI trading": pct(energy / capex), "ROI all": pct(total / capex),
      "revenue/yr": M(m.cur, total).replace("+", ""), NPV: M(m.cur, life.npv, 1),
      IRR: pct(life.irr), payback: life.payback == null ? `not within ${YEARS} years` : `${life.payback.toFixed(1)} years`,
    });
  }
  if (!model) rows.trained.push({ market: data.label, "AI trading": "no forecast-" + key + ".js yet" });
}
console.log("\nAgent on the trained model's forecasts (the demo's default):");
console.table(rows.trained);
console.log("\nAgent on the simulated ±20% forecast:");
console.table(rows.simulated);
