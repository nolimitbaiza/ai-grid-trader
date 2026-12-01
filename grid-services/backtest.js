// Grid services chosen every hour vs. a fixed share, on a year of real energy and service prices.
// The full-year agent plans on the trained price forecast (forecast/output) and a forecast of the
// service prices, commits its grid-services blocks as each market requires, and is scored on the
// prices that actually happened. 2024 chooses the settings (the service-price forecast; the fixed
// share), 2025 tests them once. Same battery, books and engine as the demo (assets/engine.js).
// Run after the forecasts:  node grid-services/backtest.js [market,...]   (about 5 minutes)
// Writes grid-services/results.json.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const ROOT = path.join(__dirname, "..");
const E = require(path.join(ROOT, "assets", "engine.js"))();

// The demo's default battery per market: 100 MWh / 25 MW, wear from the price of new cells.
const AUG = { caiso: 150, ercot: 150, de: 120, sa: 265 };
const wearFor = (aug) => Math.round((0.2 * 100 * 1000 * aug) / 6000 / 50) * 50;
const battery = (key, pw = 25) => ({ cap: 100, pw, eff: 88, frag: 300, lo: 10, hi: 90, wear: wearFor(AUG[key]) });
const DAYS = [1, 7, 28];                       // service-price forecasts tried on 2024
const YEARS = [2024, 2025];

// One year of a market's prices and hourly service prices, from assets/data (the demo's year) or
// data/history/<year>; null if either is missing.
function load(key, year) {
  for (const dir of [path.join(ROOT, "assets", "data"), path.join(ROOT, "data", "history", String(year))]) {
    if (!fs.existsSync(path.join(dir, `services-${key}.js`))) continue;
    const sb = { window: {} };
    for (const f of ["markets.js", `prices-${key}.js`, `services-${key}.js`]) vm.runInNewContext(fs.readFileSync(path.join(dir, f), "utf8"), sb);
    const m = sb.window.GRID_MARKETS[key], s = sb.window.GRID_SERVICE_PRICES[key];
    if (m.year !== year || s.year !== year) continue;
    return { prices: Float64Array.from(m.prices), start: E.parseNaive(m.start), svc: E.decodeSeries(s) };
  }
  return null;
}

// The price-only LASSO forecast, which the demo used when this analysis was done (results.json and
// the README are on it). FORECAST=lasso_x plans on the demo's current one, which also uses the market
// operators' demand, wind and solar forecasts.
const MODEL = process.env.FORECAST || "lasso";
function forecast(key, year) {
  const f = path.join(ROOT, "forecast", "output", `${key}-${year}-${MODEL}.f32`);
  if (!fs.existsSync(f)) return null;
  const buf = fs.readFileSync(f);
  return new Float32Array(buf.buffer, buf.byteOffset, buf.length / 4);
}

const resultsPath = path.join(__dirname, "results.json");
const results = fs.existsSync(resultsPath) ? JSON.parse(fs.readFileSync(resultsPath, "utf8")) : {};
const only = process.argv[2] ? process.argv[2].split(",") : Object.keys(AUG);
const M = (v) => (v / 1e6).toFixed(3);

for (const key of only) {
  results[key] = results[key] || {};
  for (const year of YEARS) {
    const data = load(key, year), model = forecast(key, year);
    if (!data || !model) { console.log(`${key} ${year}: no data or no out-of-sample forecast; skipped`); continue; }
    const t0 = Date.now();
    const { prices, start, svc } = data;
    const hours = Math.floor(prices.length / E.STEPS_PER_DAY) * 24;
    let svcMean = 0;
    for (let h = 0; h < hours; h++) svcMean += svc[h] / hours;
    const rules = { ...E.SERVICE_RULES[key], prices: svc, fallback: svcMean };
    const run = (o, pw) => E.annual(prices, start, battery(key, pw), { mode: "forecast", model, ...o });
    const levels = E.serviceLevels(E.socGrid(battery(key)), E.svcSettings(rules));
    const r = { svcMean, hours, levels: levels.map((l) => l.mw), fixed: [], hourly: {} };

    // The demo until now: 20% of the power held back all year, no energy kept for it.
    const old = run({}, 20);
    r.demo20 = { trading: old.ai.net, services: 5 * svcMean * hours * 0.95 };
    // Every fixed level, with the same energy rules as the hourly choice.
    for (let k = 0; k < levels.length; k++) {
      const y = run({ services: { ...rules, fixed: k } });
      if (k === 0) r.hindsightTradingOnly = y.hind.net;
      r.fixed.push({ trading: y.ai.net, services: y.ai.services, cycles: y.ai.cycles });
    }
    // Chosen every hour, on each service-price forecast; and with the actual service prices.
    let hind = null;
    for (const days of DAYS) {
      const y = run({ services: { ...rules, days } });
      r.hourly[days] = { trading: y.ai.net, services: y.ai.services, cycles: y.ai.cycles, heldMW: y.ai.reservedMW };
      hind = y.hind;
    }
    const oracle = run({ services: { ...rules, oracle: true } });
    r.oracle = { trading: oracle.ai.net, services: oracle.ai.services, heldMW: oracle.ai.reservedMW };
    r.hindsight = { trading: hind.net, services: hind.services, cycles: hind.cycles, heldMW: hind.reservedMW };
    results[key][year] = r;

    const tot = (x) => x.trading + x.services, pct = (x) => `${((100 * tot(x)) / tot(r.hindsight)).toFixed(1)}%`;
    console.log(`${key} ${year} (${((Date.now() - t0) / 1000).toFixed(0)} s): hindsight ${M(tot(r.hindsight))}M;`
      + ` demo 20% ${pct(r.demo20)}; fixed ${r.fixed.map(pct).join(" ")}; hourly ${DAYS.map((d) => `${d}d ${pct(r.hourly[d])}`).join(" ")};`
      + ` oracle ${pct(r.oracle)}`);
  }
}
fs.writeFileSync(resultsPath, JSON.stringify(results, null, 1));
