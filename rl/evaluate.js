// Scores the reinforcement-learning agent (rl/agent.py) with the engine's own ledger, next to the
// dynamic-programming agents: on the trained forecast, on the naive forecast, and with perfect
// hindsight (the exact optimum), and the rule-based bot.
// Run after training:  python -m rl.agent && node rl/evaluate.js
// Adds "scored" to each market in rl/results.json. Fails if the Python ledger and the engine's
// settle() disagree, since then the two agents wouldn't be judged the same way.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const ROOT = path.join(__dirname, "..");
const E = require(path.join(ROOT, "assets", "engine.js"))();
const MARKETS = { caiso: { aug: 150, res: 20 }, ercot: { aug: 150, res: 20 }, de: { aug: 120, res: 20 }, sa: { aug: 265, res: 0 } };
const wearFor = (aug) => Math.round((0.2 * 100 * 1000 * aug) / 6000 / 50) * 50;

function prices(key, year) {
  for (const dir of [path.join(ROOT, "assets", "data"), path.join(ROOT, "data", "history", String(year))]) {
    if (!fs.existsSync(path.join(dir, `prices-${key}.js`))) continue;
    const sandbox = { window: {} };
    vm.runInNewContext(fs.readFileSync(path.join(dir, "markets.js"), "utf8"), sandbox);
    if (sandbox.window.GRID_MARKETS[key].year !== year) continue;
    vm.runInNewContext(fs.readFileSync(path.join(dir, `prices-${key}.js`), "utf8"), sandbox);
    return Float64Array.from(sandbox.window.GRID_MARKETS[key].prices);
  }
  throw new Error(`no ${year} prices for ${key}`);
}

const resultsPath = path.join(__dirname, "results.json");
const results = JSON.parse(fs.readFileSync(resultsPath, "utf8"));
const forecasts = JSON.parse(fs.readFileSync(path.join(ROOT, "forecast", "results.json"), "utf8"));

for (const key of Object.keys(MARKETS).filter((k) => results[k])) {
  const r = results[key], year = r.test_year, m = MARKETS[key];
  const p = prices(key, year);
  const b = { cap: 100, pw: 25 * (1 - m.res / 100), eff: 88, frag: 300, lo: 10, hi: 90, wear: wearFor(m.aug) };
  const g = E.socGrid(b);
  const buf = fs.readFileSync(path.join(__dirname, "output", `${key}-${year}.f32`));
  const all = new Float32Array(buf.buffer, buf.byteOffset, buf.length / 4);
  const T = all.length / 2;
  const run = { moves: Float64Array.from(all.subarray(0, T)), soc: Float64Array.from(all.subarray(T)) };
  const s = E.settle(p.subarray(0, T), run, b, g, E.mean(p.subarray(0, T)));
  // float32 storage rounds each move by < 1e-6 MWh; anything bigger means the books differ.
  if (Math.abs(s.net - r.net) > 1e-6 * Math.max(1, Math.abs(r.net)) + 1) {
    throw new Error(`${key}: engine settle() ${s.net.toFixed(0)} vs Python ledger ${r.net.toFixed(0)}`);
  }
  const f = forecasts[key][String(year)], t = f.trading;
  const share = (v) => v / t.hindsight;
  r.scored = {
    net: s.net, cycles: s.cycles, hindsight: t.hindsight, dp_trained: t.lasso, dp_naive: t.naive, bot: t.bot,
    dp_trained_cycles: f.models.lasso.cycles, share: share(s.net), dp_trained_share: share(t.lasso),
    dp_naive_share: share(t.naive), bot_share: share(t.bot),
  };
  // Retrained with other LightGBM seeds (python -m rl.agent --seeds 1,2): the spread of the result.
  const runs = [s.net, ...Object.values(r.seeds || {})].map(share);
  r.scored.share_range = [Math.min(...runs), Math.max(...runs)];
  // The same policy on its last training year, against that year's hindsight maximum, if known.
  const inYear = r.in_sample && forecasts[key][String(r.in_sample.year)];
  if (inYear) r.scored.in_sample_share = r.in_sample.net / inYear.trading.hindsight;
  if (r.hourly_ceiling != null) r.scored.hourly_ceiling_share = share(r.hourly_ceiling);
  const pct = (v) => `${(100 * v).toFixed(1)}%`;
  console.log(`${key} ${year}: RL ${pct(share(s.net))} [seeds ${runs.map(pct).join(", ")}] (${s.cycles.toFixed(0)} cycles) | ` +
    `DP on trained forecast ${pct(share(t.lasso))} (${f.models.lasso.cycles.toFixed(0)} cycles), on naive ${pct(share(t.naive))} | ` +
    `bot ${pct(share(t.bot))}` + (r.hourly_ceiling != null ? ` | hourly ceiling ${pct(share(r.hourly_ceiling))}` : "") + (inYear ? ` | RL in sample ${r.in_sample.year}: ${pct(r.scored.in_sample_share)}` : ""));
}
// The tuning runs (trained on 2023, traded on 2024) as shares of 2024's hindsight maximum.
for (const [key, byGamma] of Object.entries(results.tuning || {})) {
  const hind = forecasts[key]["2024"].trading.hindsight;
  for (const v of Object.values(byGamma)) v.share = v.net / hind;
  console.log(`tuning ${key} 2024: ` + Object.entries(byGamma).map(([g, v]) => `gamma ${g} ${(100 * v.share).toFixed(1)}%`).join(", "));
}
fs.writeFileSync(resultsPath, JSON.stringify(results, null, 1));
