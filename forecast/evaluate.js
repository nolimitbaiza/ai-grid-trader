// What each forecast is worth in money: the full-year agent plans on it, hour by hour, and is
// scored on the prices that actually happened, against perfect hindsight.
// Run after the backtest:  python -m forecast.backtest && node forecast/evaluate.js [market,...]
// Adds a "trading" section per market to forecast/results.json.
"use strict";
const fs = require("node:fs");
const path = require("node:path");

const ROOT = path.join(__dirname, "..");
const E = require(path.join(ROOT, "assets", "engine.js"))();
global.window = {};
require(path.join(ROOT, "assets", "data", "markets.js"));

// The demo's default battery per market (as in tools/writing_numbers.js).
const MARKETS = {
  caiso: { aug: 150, res: 20 }, ercot: { aug: 150, res: 20 },
  de: { aug: 120, res: 20 }, sa: { aug: 265, res: 0 },
};
const wearFor = (aug) => Math.round((0.2 * 100 * 1000 * aug) / 6000 / 50) * 50;

const resultsPath = path.join(__dirname, "results.json");
const results = JSON.parse(fs.readFileSync(resultsPath, "utf8"));
const only = process.argv[2] ? process.argv[2].split(",") : Object.keys(results);

for (const key of only) {
  const r = results[key];
  require(path.join(ROOT, "assets", "data", `prices-${key}.js`));
  const data = global.window.GRID_MARKETS[key];
  const prices = Float64Array.from(data.prices), start = E.parseNaive(data.start);
  const m = MARKETS[key];
  const battery = { cap: 100, pw: 25 * (1 - m.res / 100), eff: 88, frag: 300, lo: 10, hi: 90, wear: wearFor(m.aug) };

  const simulated = E.annual(prices, start, battery, { mode: "forecast", fe: 20, seed: 42 });
  const hind = simulated.hind.net;
  const trading = { hindsight: hind, bot: simulated.bot.net, simulated20: simulated.ai.net };
  for (const name of Object.keys(r.models)) {
    const buf = fs.readFileSync(path.join(__dirname, "output", `${key}-${name}.f32`));
    const hourly = new Float32Array(buf.buffer, buf.byteOffset, buf.length / 4);
    const y = E.annual(prices, start, battery, { mode: "forecast", model: hourly });
    trading[name] = y.ai.net;
    r.models[name].cycles = y.ai.cycles;
  }
  r.trading = trading;
  const pct = (v) => `${((100 * v) / hind).toFixed(1)}%`.padStart(7);
  console.log(`${key}: hindsight ${(hind / 1e6).toFixed(3)}M; share of hindsight —`,
    Object.entries(trading).filter(([k]) => k !== "hindsight").map(([k, v]) => `${k} ${pct(v)}`).join(" "));
}
fs.writeFileSync(resultsPath, JSON.stringify(results, null, 1));
