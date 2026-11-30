// Reproduces the results tables in the case study, README and docs/methodology.md: a full year on
// real prices and the 15-year lifetime, with the demo's default battery and settings for each market,
// the agent planning on the trained model's forecasts (and, for comparison, the simulated ±20% one).
// By default the agent chooses every hour how much power to hold back for grid services, as in the
// demo; the rule-based bot holds the market's fixed share all year. Every figure counts trading plus
// grid services, after battery wear. Battery wear follows NREL's LFP cell model at 25 °C, as in the
// demo: the agent prices cycling and time spent charged, and the 15-year life uses the full model.
// Run with:  node tools/case_study_numbers.js [--fixed] [--flat]   (Node 18+, no installs; about a minute)
//   --fixed: the agent also holds the fixed share all year (the demo's "Fixed share" switch).
//   --flat:  the flat wear model instead (the demo's "Flat per cycle" switch).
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
const HOURLY = !process.argv.includes("--fixed");
const WM = process.argv.includes("--flat") ? "flat" : "nrel", TEMP = 25;

// The demo's defaults (MARKET_DEFAULTS and LIFE in assets/app.js).
const MARKETS = {
  caiso: { cur: "$", capex: 280, aug: 150, itc: 30, res: 20, capp: 60 },
  ercot: { cur: "$", capex: 280, aug: 150, itc: 30, res: 20, capp: 0 },
  de: { cur: "€", capex: 205, aug: 120, itc: 0, res: 20, capp: 0 },
  sa: { cur: "A$", capex: 385, aug: 265, itc: 0, res: 0, capp: 0 },
};
const LIFE = { calendarFade: 0.01, augmentAt: 0.8, augDecline: 0.03, omPct: 0.015, warrantyCycles: 365, availability: 0.95 };
const CAP = 100, PW = 25, YEARS = 15, DISC = 0.08, CLIFE = 6000;
const BASE = { cap: CAP, pw: PW, eff: 88, frag: 300, lo: 10, hi: 90, wm: WM, temp: TEMP, life: YEARS };
const cycleLife = WM === "nrel" ? E.cycleLife(BASE) : CLIFE;
const wearFor = (aug) => Math.round((0.2 * CAP * 1000 * aug) / cycleLife / 50) * 50;
const M = (cur, v, d = 2) => `${v < 0 ? "−" : v > 0 ? "+" : ""}${cur}${(Math.abs(v) / 1e6).toFixed(d)}M`;
const pct = (v) => (v == null ? "—" : `${(v * 100).toFixed(1)}%`);

const rows = { trained: [], simulated: [] };
for (const [key, m] of Object.entries(MARKETS)) {
  require(path.join(DATA, `prices-${key}.js`));
  require(path.join(DATA, `services-${key}.js`));
  const data = global.window.GRID_MARKETS[key];
  const prices = Float64Array.from(data.prices), start = E.parseNaive(data.start);
  const svc = E.decodeSeries(global.window.GRID_SERVICE_PRICES[key]);
  const full = { ...BASE, aug: m.aug, wear: wearFor(m.aug) };
  const fixedShare = { ...full, pw: PW * (1 - m.res / 100) };
  const fixedMW = (PW * m.res) / 100;
  const fcFile = path.join(DATA, `forecast-${key}.js`);
  let model = null;
  if (fs.existsSync(fcFile)) {
    require(fcFile);
    model = E.decodeForecast(global.window.GRID_FORECASTS[key]);
  }
  const capexGross = CAP * 1000 * m.capex, capex = capexGross * (1 - m.itc / 100);
  const capacity = m.capp * PW * 1000 * Math.min(1, CAP / PW / 4);
  // The fixed share, paid each hour's actual service price.
  const days = Math.floor(prices.length / E.STEPS_PER_DAY);
  let fixedServices = 0;
  for (let h = 0; h < days * 24; h++) fixedServices += fixedMW * svc[h] * LIFE.availability;
  const services = HOURLY ? { ...E.SERVICE_RULES[key], prices: svc, fallback: SV[key].svc, availability: LIFE.availability } : null;

  const runs = { simulated: { mode: "forecast", fe: 20, seed: 42 } };
  if (model) runs.trained = { mode: "forecast", model };
  for (const [kind, opts] of Object.entries(runs)) {
    const y = E.annual(prices, start, HOURLY ? full : fixedShare, { ...opts, services, bot: HOURLY ? fixedShare : null });
    const k = y.scale;
    const aiSvc = HOURLY ? y.ai.services : fixedServices, hindSvc = HOURLY ? y.hind.services : fixedServices;
    const energy = y.ai.net * k, aiTotal = (y.ai.net + aiSvc) * k, botTotal = (y.bot.net + fixedServices) * k;
    const total = aiTotal + capacity;
    const lifetime = (x, services) => E.lifetime({
      years: YEARS, capex, omBase: capexGross, capKWh: CAP * 1000, trading: x.revenue * k, cyclesPerYear: x.cycles * k,
      other: services * k + capacity, cycleLife: CLIFE, calendarFade: LIFE.calendarFade, augmentAt: LIFE.augmentAt,
      augCost: m.aug, augDecline: LIFE.augDecline, omPct: LIFE.omPct, discount: DISC, warrantyCycles: LIFE.warrantyCycles,
      fade: WM === "nrel" ? E.ageCurve(x.ageing, YEARS, TEMP) : null,
    });
    const life = lifetime(y.ai, aiSvc), botLife = lifetime(y.bot, fixedServices);
    rows[kind].push({
      market: data.label, trading: M(m.cur, energy).replace("+", ""), services: M(m.cur, aiSvc * k).replace("+", ""),
      "held MW": (HOURLY ? y.ai.reservedMW : fixedMW).toFixed(1), "AI total": M(m.cur, aiTotal).replace("+", ""),
      "of hindsight": `${Math.round((100 * (y.ai.net + aiSvc)) / (y.hind.net + hindSvc))}%`,
      ...(HOURLY ? {} : { "of trading max": `${Math.round((100 * y.ai.net) / y.hind.net)}%` }),   // trading alone
      bot: M(m.cur, botTotal), "vs bot": M(m.cur, aiTotal - botTotal),
      "ROI trading": pct(energy / capex), "ROI all": pct(total / capex),
      "revenue/yr": M(m.cur, total).replace("+", ""), NPV: M(m.cur, life.npv, 1),
      IRR: pct(life.irr), payback: life.payback == null ? `not within ${YEARS} years` : `${life.payback.toFixed(1)} years`,
      "bot NPV": M(m.cur, botLife.npv, 1),
      wear: `${m.cur}${full.wear}/cycle`, "wear/yr": M(m.cur, y.ai.wear * k, 2).replace("+", ""),
      ...(WM === "nrel" ? { "of it charged": M(m.cur, y.ai.holdWear * k, 2).replace("+", "") } : {}),
      cycles: Math.round(y.ai.cycles * k), "bot cycles": Math.round(y.bot.cycles * k),
      "new cells": `${life.augments}× (bot ${botLife.augments}×)`,
      "health 15y": `${Math.round(100 * life.rows[YEARS - 1].healthAfter)}% (bot ${Math.round(100 * botLife.rows[YEARS - 1].healthAfter)}%)`,
    });
  }
  if (!model) rows.trained.push({ market: data.label, trading: "no forecast-" + key + ".js yet" });
}
const how = (HOURLY ? "grid services chosen every hour" : "a fixed share for grid services")
  + (WM === "nrel" ? `, NREL's wear model at ${TEMP} °C (cycle life ${Math.round(cycleLife)})` : ", flat wear per cycle");
console.log(`\nAgent on the trained model's forecasts (the demo's default), ${how}:`);
console.table(rows.trained);
console.log(`\nAgent on the simulated ±20% forecast, ${how}:`);
console.table(rows.simulated);
