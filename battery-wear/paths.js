// Charge paths for checking this project's port of NREL's LFP ageing model (assets/engine.js) against
// NREL's own code (check_blast.py): a year at rest at 50% and at 90%, one and two 10–90% cycles a
// day, and the 2025 German year of the demo's agent and rule-based bot. Writes battery-wear/paths.json
// (fractions of nameplate every 15 minutes, the starting point first) with the port's capacity at the
// end of each of 15 years, for packs (the demo's 1.25× a cell's fade) and single cells.
// Run with:  node battery-wear/paths.js   (Node 18+, no installs; a few seconds)
"use strict";
const fs = require("node:fs");
const path = require("node:path");

const ROOT = path.join(__dirname, "..");
const E = require(path.join(ROOT, "assets", "engine.js"))();
global.window = {};
const DATA = path.join(ROOT, "assets", "data");
require(path.join(DATA, "markets.js"));
require(path.join(DATA, "services.js"));
const CAP = 100, TEMP = 25, YEARS = 15, T = 365 * E.STEPS_PER_DAY;

const out = {};
function add(name, soc, start) {
  const days = E.ageingDays(soc, start, CAP, TEMP);
  out[name] = { soc: [start / CAP, ...Array.from(soc, (v) => v / CAP)],
                pack: Array.from(E.ageCurve(days, YEARS, TEMP)), cell: Array.from(E.ageCurve(days, YEARS, TEMP, 1)) };
}

// n cycles a day between 10% and 90%: charge at 0.25 C (16 quarter-hours), then discharge half a cycle later.
function cycling(perDay) {
  const soc = new Float64Array(T), per = E.STEPS_PER_DAY / perDay;
  for (let t = 0, x = 50; t < T; t++) {
    const k = (t % E.STEPS_PER_DAY) % per;
    if (k < 16) x = Math.min(90, x + 6.25); else if (k >= per / 2 && k < per / 2 + 16) x = Math.max(10, x - 6.25);
    soc[t] = x;
  }
  return soc;
}
add("rest50", new Float64Array(T).fill(50), 50);
add("rest90", new Float64Array(T).fill(90), 90);
add("daily1", cycling(1), 50);
add("daily2", cycling(2), 50);

// The demo's German year (2025): the agent on the trained forecast choosing grid services hourly, NREL's wear model.
for (const f of ["prices-de.js", "services-de.js", "forecast-de.js"]) require(path.join(DATA, f));
const d = global.window.GRID_MARKETS.de;
const b = { cap: CAP, pw: 25, eff: 88, frag: 300, lo: 10, hi: 90, wm: "nrel", temp: TEMP, aug: 120, life: YEARS };
b.wear = Math.round((0.2 * CAP * 1000 * b.aug) / E.cycleLife(b) / 50) * 50;
const y = E.annual(Float64Array.from(d.prices), E.parseNaive(d.start), b, {
  mode: "forecast", model: E.decodeForecast(global.window.GRID_FORECASTS.de), keepSoc: true, bot: { ...b, pw: 20 },
  services: { ...E.SERVICE_RULES.de, prices: E.decodeSeries(global.window.GRID_SERVICE_PRICES.de),
              fallback: global.window.GRID_SERVICES.de.svc, availability: 0.95 },
});
add("de_ai", y.ai.soc, 50);
add("de_bot", y.bot.soc, 50);

fs.writeFileSync(path.join(__dirname, "paths.json"), JSON.stringify(out));
console.log(`wrote battery-wear/paths.json: ${Object.keys(out).join(", ")}`);
