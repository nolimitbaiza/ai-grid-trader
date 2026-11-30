// What each forecast is worth in money: the full-year agent plans on it, hour by hour, and is
// scored on the prices that actually happened, against perfect hindsight. Every test year in
// forecast/results.json is traded on that year's own prices.
// Run after the backtest:  python -m forecast.backtest && node forecast/evaluate.js [market,...]
// Adds a "trading" section per market and year to forecast/results.json.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const ROOT = path.join(__dirname, "..");
const E = require(path.join(ROOT, "assets", "engine.js"))();

// The demo's default battery per market (as in tools/writing_numbers.js).
const MARKETS = {
  caiso: { aug: 150, res: 20 }, ercot: { aug: 150, res: 20 },
  de: { aug: 120, res: 20 }, sa: { aug: 265, res: 0 },
};
const wearFor = (aug) => Math.round((0.2 * 100 * 1000 * aug) / 6000 / 50) * 50;

// One year of a market's prices, from assets/data (the demo's year) or data/history/<year>.
function prices(key, year) {
  for (const dir of [path.join(ROOT, "assets", "data"), path.join(ROOT, "data", "history", String(year))]) {
    if (!fs.existsSync(path.join(dir, `prices-${key}.js`))) continue;
    const sandbox = { window: {} };
    vm.runInNewContext(fs.readFileSync(path.join(dir, "markets.js"), "utf8"), sandbox);
    if (sandbox.window.GRID_MARKETS[key].year !== year) continue;
    vm.runInNewContext(fs.readFileSync(path.join(dir, `prices-${key}.js`), "utf8"), sandbox);
    const m = sandbox.window.GRID_MARKETS[key];
    return { prices: Float64Array.from(m.prices), start: E.parseNaive(m.start) };
  }
  throw new Error(`no ${year} prices for ${key}`);
}

const resultsPath = path.join(__dirname, "results.json");
const results = JSON.parse(fs.readFileSync(resultsPath, "utf8"));
const only = process.argv[2] ? process.argv[2].split(",") : Object.keys(results);

for (const key of only) {
  const m = MARKETS[key];
  const battery = { cap: 100, pw: 25 * (1 - m.res / 100), eff: 88, frag: 300, lo: 10, hi: 90, wear: wearFor(m.aug) };
  for (const [year, r] of Object.entries(results[key])) {
    const { prices: p, start } = prices(key, Number(year));
    const simulated = E.annual(p, start, battery, { mode: "forecast", fe: 20, seed: 42 });
    const hind = simulated.hind.net;
    const trading = { hindsight: hind, bot: simulated.bot.net, simulated20: simulated.ai.net };
    for (const name of Object.keys(r.models)) {
      const buf = fs.readFileSync(path.join(__dirname, "output", `${key}-${year}-${name}.f32`));
      const hourly = new Float32Array(buf.buffer, buf.byteOffset, buf.length / 4);
      const y = E.annual(p, start, battery, { mode: "forecast", model: hourly });
      trading[name] = y.ai.net;
      r.models[name].cycles = y.ai.cycles;
    }
    r.trading = trading;
    const pct = (v) => `${((100 * v) / hind).toFixed(1)}%`.padStart(7);
    console.log(`${key} ${year}: hindsight ${(hind / 1e6).toFixed(3)}M; share of hindsight —`,
      Object.entries(trading).filter(([k]) => k !== "hindsight").map(([k, v]) => `${k} ${pct(v)}`).join(" "));
  }
}
fs.writeFileSync(resultsPath, JSON.stringify(results, null, 1));
