// Automated checks for the trading model (assets/engine.js).
// Run with:  node --test tests/engine.test.js   (Node 18+, no installs needed)
// They also run on GitHub for every push (.github/workflows/test.yml).
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const E = require(path.join(__dirname, "..", "assets", "engine.js"))();
global.window = {};
require(path.join(__dirname, "..", "assets", "data", "markets.js"));
const MARKETS = global.window.GRID_MARKETS;
for (const key of Object.keys(MARKETS)) require(path.join(__dirname, "..", "assets", "data", `prices-${key}.js`));

const DEFAULT_BATTERY = { cap: 100, pw: 25, wear: 3000, eff: 88, frag: 300, lo: 10, hi: 90 };
const SCENARIOS = {
  typical:  { seed: 42, volatility: 5,  morning: 38, evening: 75,  solar: 34, spikes: [1, 3], spikeSize: [25, 80] },
  volatile: { seed: 7,  volatility: 11, morning: 38, evening: 75,  solar: 34, spikes: [3, 5], spikeSize: [40, 120] },
  solar:    { seed: 21, volatility: 5,  morning: 30, evening: 70,  solar: 72, spikes: [0, 1], spikeSize: [20, 50] },
  heatwave: { seed: 99, volatility: 7,  morning: 50, evening: 140, solar: 25, spikes: [2, 4], spikeSize: [50, 120] },
};

// A spread of battery set-ups, including extremes of the sliders.
function batteries() {
  const rng = E.mulberry32(2024);
  const pick = (lo, hi, step) => lo + step * Math.floor(rng() * ((hi - lo) / step + 1));
  const list = [
    DEFAULT_BATTERY,
    { ...DEFAULT_BATTERY, wear: 0, frag: 0 },
    { cap: 10, pw: 200, wear: 0, eff: 98, frag: 0, lo: 0, hi: 100 },     // tiny, very fast battery
    { cap: 500, pw: 5, wear: 20000, eff: 70, frag: 2000, lo: 45, hi: 55 }, // huge, slow, narrow window
  ];
  for (let i = 0; i < 8; i++) {
    list.push({ cap: pick(10, 500, 10), pw: pick(5, 200, 5), wear: pick(0, 20000, 250), eff: pick(70, 98, 1),
                frag: pick(0, 2000, 50), lo: pick(0, 45, 5), hi: pick(55, 100, 5) });
  }
  return list;
}

// 48-hour price windows: the simulated scenarios plus slices of every real market.
function windows() {
  const out = Object.entries(SCENARIOS).map(([k, s]) => [`sim:${k}`, E.generateMarket(s)]);
  for (const [k, m] of Object.entries(MARKETS)) {
    for (const d of [0, m.typical, 150, 362]) out.push([`${k}:day${d}`, Float64Array.from(m.prices.slice(d * 96, d * 96 + E.N))]);
  }
  return out;
}

// What the agent optimises: profit after wear, minus the micro-cycling penalty per run.
const objective = (res, b) => res.net - b.frag * res.runs;
const tol = (prices, b) => 1e-6 * (1 + b.cap * Math.max(...Array.from(prices, Math.abs)));

function assertWithinLimits(res, b, g, label) {
  const lo = g.lo * g.delta - 1e-9, hi = g.hi * g.delta + 1e-9, maxMove = Math.min(b.pw * E.DT, b.cap) + 1e-9;
  for (let t = 0; t < res.moves.length; t++) {
    assert.ok(res.soc[t] >= lo && res.soc[t] <= hi, `${label}: charge ${res.soc[t]} MWh outside [${lo}, ${hi}] at step ${t}`);
    assert.ok(Math.abs(res.moves[t]) <= maxMove, `${label}: moved ${res.moves[t]} MWh in one step (limit ${maxMove})`);
  }
}

test("battery stays inside its allowed charge window and power limit", () => {
  for (const b of batteries()) {
    const g = E.socGrid(b);
    for (const [name, prices] of windows().slice(0, 8)) {
      const w = E.runWindow(prices, b, { mode: "forecast", fe: 20, seed: 1 });
      for (const [who, res] of [["AI", w.ai], ["hindsight", w.hind], ["bot", w.bot]]) {
        assertWithinLimits(res, b, g, `${who} on ${name} with ${JSON.stringify(b)}`);
      }
    }
  }
});

test("perfect hindsight always does at least as well as the forecast-driven AI", () => {
  for (const b of batteries()) {
    for (const [name, prices] of windows()) {
      for (const fe of [10, 20, 40]) {
        const w = E.runWindow(prices, b, { mode: "forecast", fe, seed: 3 });
        assert.ok(objective(w.hind, b) >= objective(w.ai, b) - tol(prices, b),
          `${name}, fe=${fe}, ${JSON.stringify(b)}: hindsight ${objective(w.hind, b)} < AI ${objective(w.ai, b)}`);
      }
    }
  }
});

test("with a perfect forecast (0% error) the AI matches perfect hindsight exactly", () => {
  for (const b of batteries()) {
    const g = E.socGrid(b);
    for (const [name, prices] of windows()) {
      const meanP = E.mean(prices);
      const hind = E.settle(prices, E.hindsightAgent(prices, b, g, meanP), b, g, meanP);
      const ai = E.settle(prices, E.forecastAgent(prices, b, g, 0, 5, meanP), b, g, meanP);
      assert.ok(Math.abs(objective(hind, b) - objective(ai, b)) <= tol(prices, b),
        `${name}, ${JSON.stringify(b)}: hindsight ${objective(hind, b)} vs AI ${objective(ai, b)}`);
    }
  }
});

test("a 0% error forecast is exactly the actual prices", () => {
  const prices = E.generateMarket(SCENARIOS.volatile);
  const f = E.forecastAt(prices, E.smooth3h(prices), 0, 0, 50, E.mean(prices), 9);
  assert.deepEqual(Array.from(f), Array.from(prices));
});

test("forecasts get worse as the error setting grows", () => {
  const prices = Float64Array.from(MARKETS.de.prices.slice(0, E.N));
  const smooth = E.smooth3h(prices), meanP = E.mean(prices), scale = E.std(prices);
  const rmse = (fe) => {
    let s = 0;
    for (let seed = 0; seed < 20; seed++) {
      const f = E.forecastAt(prices, smooth, 0, fe, scale, meanP, seed);
      for (let t = 0; t < f.length; t++) s += (f[t] - prices[t]) ** 2;
    }
    return Math.sqrt(s / (20 * prices.length));
  };
  assert.ok(rmse(10) < rmse(20) && rmse(20) < rmse(40), `rmse 10/20/40: ${rmse(10)} ${rmse(20)} ${rmse(40)}`);
});

test("accounting adds up: cycles, cumulative profit and step profits agree", () => {
  const b = DEFAULT_BATTERY;
  for (const [name, prices] of windows()) {
    const w = E.runWindow(prices, b, { mode: "forecast", fe: 20, seed: 2 });
    for (const res of [w.ai, w.hind, w.bot]) {
      const throughput = res.moves.reduce((s, m) => s + Math.abs(m), 0);
      assert.ok(Math.abs(res.cycles - throughput / (2 * b.cap)) < 1e-9, `${name}: cycles`);
      assert.ok(Math.abs(res.cum[res.cum.length - 1] - res.net) < 1e-6, `${name}: cumulative profit ends at net`);
      assert.ok(Math.abs(res.stepNet.reduce((s, v) => s + v, 0) - res.net) < 1e-6, `${name}: step profits sum to net`);
      assert.ok(Math.abs(res.revenue - res.wear - res.net) < 1e-6, `${name}: revenue − wear = net`);
    }
  }
});

test("full year: hindsight is the maximum, limits hold, months add up", () => {
  const m = MARKETS.caiso;                                     // fastest market to simulate
  const b = { ...DEFAULT_BATTERY, cap: 50, pw: 25 };
  const r = E.annual(Float64Array.from(m.prices), E.parseNaive(m.start), b, { mode: "forecast", fe: 20, seed: 42 });
  const g = E.socGrid(b);
  assert.equal(r.days, 365);
  assert.equal(r.scale, 1);
  assert.equal(r.ai.monthly.length, 12);
  for (const [who, y] of [["AI", r.ai], ["hindsight", r.hind], ["bot", r.bot]]) {
    const monthSum = y.monthly.reduce((s, mo) => s + mo.net, 0);
    assert.ok(Math.abs(monthSum - y.net) < 1e-4 * (1 + Math.abs(y.net)), `${who}: months ${monthSum} vs year ${y.net}`);
    assert.ok(y.minSoc >= g.lo * g.delta - 1e-9 && y.maxSoc <= g.hi * g.delta + 1e-9, `${who}: charge window`);
  }
  assert.ok(r.hind.net - b.frag * r.hind.runs >= r.ai.net - b.frag * r.ai.runs - 1e-3, "hindsight objective >= AI objective");
  assert.ok(r.ai.net > r.bot.net, "AI beats the rule-based bot over the year");
});

test("full year on a trained model's forecast: the result can be posted back from the demo's worker", () => {
  const m = MARKETS.caiso, prices = Float64Array.from(m.prices.slice(0, 14 * 96)), start = E.parseNaive(m.start);
  const H = prices.length / 4, hourly = new Float32Array(H * 24);
  for (let h = 0; h < H; h++) for (let k = 0; k < 24; k++) hourly[h * 24 + k] = prices[Math.min(H - 1, h + k) * 4];
  const r = E.annual(prices, start, { ...DEFAULT_BATTERY, cap: 50 }, { mode: "forecast", model: hourly });
  assert.equal(r.useForecast, true);
  assert.doesNotThrow(() => structuredClone(r), "no functions in the result");
});

test("bundled market data: a full year of finite 15-minute prices", () => {
  for (const [k, m] of Object.entries(MARKETS)) {
    assert.equal(m.prices.length, 365 * 96, `${k}: length`);
    assert.ok(m.prices.every(Number.isFinite), `${k}: finite`);
    assert.ok(m.typical >= 0 && m.typical < 364, `${k}: typical day`);
    for (const f of ["label", "name", "currency", "unit", "tz", "source", "start"]) assert.ok(m[f], `${k}: ${f}`);
  }
});

test("CSV upload: common formats are read, bad files give clear errors", () => {
  const hours = (n, fmt) => Array.from({ length: n }, (_, h) => fmt(h, 40 + 30 * Math.sin(h / 4))).join("\n");
  const pad = (n) => String(n).padStart(2, "0");
  const iso = (h) => `2025-06-${pad(2 + Math.floor(h / 24))} ${pad(h % 24)}:00`;

  const a = E.parseUpload("timestamp,price_eur_mwh\n" + hours(72, (h, p) => `${iso(h)},${p.toFixed(2)}`), "a.csv");
  assert.equal(a.prices.length, 72 * 4);
  assert.equal(a.currency, "€");
  assert.equal(a.start, "2025-06-02 00:00");

  const de = "Datum;Preis (EUR/MWh)\n" + Array.from({ length: 96 * 3 }, (_, q) =>
    `${pad(2 + Math.floor(q / 96))}.06.2025 ${pad(Math.floor((q % 96) / 4))}:${pad((q % 4) * 15)};${(50 + q % 7).toFixed(2).replace(".", ",")}`).join("\n");
  const b = E.parseUpload(de, "b.csv");
  assert.equal(b.prices.length, 96 * 3);
  assert.equal(b.prices[0], 50);
  assert.equal(b.prices[1], 51);

  const five = "time,rrp\n" + Array.from({ length: 12 * 50 }, (_, i) =>
    `2025/09/01 ${pad(Math.floor(i / 12) % 24)}:${pad((i % 12) * 5)},${i % 3}`).join("\n");
  assert.throws(() => E.parseUpload("a,b\nx,y\n", "x.csv"), /empty|price/i);
  assert.throws(() => E.parseUpload("time,price\n" + hours(20, (h, p) => `${iso(h)},${p}`), "short.csv"), /48 hours/);
  assert.ok(E.parseUpload(five, "five.csv").prices.length > 0, "5-minute data is averaged to 15 minutes");

  const bare = E.parseUpload(hours(60, (h, p) => p.toFixed(1)), "bare.csv");
  assert.equal(bare.prices.length, 60 * 4, "no timestamps: assumed hourly");
});

// ---------------------------------------------------------------------------- solar + storage
test("co-located solar: clipping is bounded, yields are realistic, free energy is never over-used", () => {
  for (const [site, m] of Object.entries(MARKETS)) {
    const T = m.prices.length, start = E.parseNaive(m.start);
    const none = E.solarClipping(start, T, site, 0, 1);
    assert.equal(none.clippedMWh, 0, `${site}: no panels, no clipping`);
    const sc = E.solarClipping(start, T, site, 100, 1);
    const cf = sc.producedMWh / (100 * 8760);
    assert.ok(cf > 0.08 && cf < 0.3, `${site}: yearly capacity factor ${cf}`);
    assert.ok(sc.clippedMWh > 0 && sc.clippedMWh < 0.1 * sc.producedMWh, `${site}: clipped ${sc.clippedMWh} of ${sc.producedMWh}`);
  }
  const b = DEFAULT_BATTERY, m = MARKETS.caiso, d = 180;
  const prices = Float64Array.from(m.prices.slice(d * 96, d * 96 + E.N));
  const free = E.solarClipping(E.parseNaive(m.start) + d * E.DAY_MS, E.N, "caiso", 300, 1).free;
  const w = E.runWindow(prices, b, { mode: "forecast", fe: 20, seed: 4, free });
  for (const res of [w.ai, w.hind]) {
    for (let t = 0; t < E.N; t++) {
      assert.ok(res.freeUsed[t] <= free[t] + 1e-9, `step ${t}: used ${res.freeUsed[t]} of ${free[t]} free`);
      if (res.freeUsed[t] > 0) assert.ok(res.moves[t] > 0, `step ${t}: free solar only used while charging`);
    }
  }
  const plain = E.runWindow(prices, b, { mode: "forecast", fe: 20, seed: 4 });
  assert.ok(objective(w.hind, b) >= objective(plain.hind, b) - 1e-6, "free solar never makes the best plan worse");
  assert.ok(objective(w.hind, b) >= objective(w.ai, b) - tol(prices, b), "hindsight still beats the forecast agent with solar");
});

// ---------------------------------------------------------------------------- battery lifetime
const LIFE_BASE = { years: 15, capex: 30e6, capKWh: 1e5, trading: 3e6, cyclesPerYear: 300, other: 0, cycleLife: 6000,
                    calendarFade: 0.01, augmentAt: 0.8, augCost: 150, augDecline: 0.03, omPct: 0.015, discount: 0.08, warrantyCycles: 365 };

test("lifetime: a simple case matches hand-calculated NPV, IRR and payback", () => {
  const o = { ...LIFE_BASE, years: 10, cyclesPerYear: 0, calendarFade: 0, omPct: 0, trading: 0, other: 5e6, capex: 30e6 };
  const r = E.lifetime(o);
  let npv = -30e6;
  for (let y = 1; y <= 10; y++) npv += 5e6 / 1.08 ** y;
  assert.ok(Math.abs(r.npv - npv) < 1, `npv ${r.npv} vs ${npv}`);
  assert.ok(Math.abs(r.payback - 6) < 1e-9, `payback ${r.payback}`);
  const npvAtIrr = [-30e6, ...Array(10).fill(5e6)].reduce((s, f, i) => s + f / (1 + r.irr) ** i, 0);
  assert.ok(Math.abs(npvAtIrr) < 1e3, `NPV at IRR should be ~0, got ${npvAtIrr}`);
  assert.equal(r.augments, 0);
});

test("lifetime: more cycling wears the battery faster and needs new cells sooner", () => {
  const gentle = E.lifetime({ ...LIFE_BASE, cyclesPerYear: 250 });
  const hard = E.lifetime({ ...LIFE_BASE, cyclesPerYear: 600 });
  assert.ok(hard.augments >= gentle.augments, "more augmentations");
  assert.ok(hard.firstAug != null && (gentle.firstAug == null || hard.firstAug < gentle.firstAug), "earlier first augmentation");
  assert.ok(hard.augTotal > gentle.augTotal, "more spent on cells");
  assert.equal(gentle.withinWarranty, true);
  assert.equal(hard.withinWarranty, false);
  for (const r of [gentle, hard]) for (const row of r.rows) {
    assert.ok(row.healthEnd < row.healthStart, "health falls every year");
    assert.ok(row.healthAfter >= LIFE_BASE.augmentAt - 0.2, "health stays in a sane range");
  }
});

test("lifetime: a tax credit lowers the upfront cost but O&M stays on the full installed cost", () => {
  const full = E.lifetime(LIFE_BASE);
  const credit = E.lifetime({ ...LIFE_BASE, capex: LIFE_BASE.capex * 0.7, omBase: LIFE_BASE.capex });
  for (let i = 0; i < full.rows.length; i++) assert.equal(credit.rows[i].om, full.rows[i].om, "same O&M each year");
  assert.ok(Math.abs(credit.npv - full.npv - 0.3 * LIFE_BASE.capex) < 1, "NPV improves by exactly the credit");
  assert.ok(credit.irr > full.irr, "higher IRR");
});

test("lifetime with NREL's model: health follows the fade curve, and each batch of new cells ages from new", () => {
  const fade = Float64Array.from({ length: 16 }, (_, y) => 1 - 0.03 * y);      // new cells lose 3% a year
  const r = E.lifetime({ ...LIFE_BASE, fade });
  for (let y = 0; y < 6; y++) assert.ok(Math.abs(r.rows[y].healthEnd - fade[y + 1]) < 1e-12, `year ${y + 1} follows the curve`);
  assert.equal(r.firstAug, 7, "first new cells when health ends year 7 at 79%");
  assert.ok(Math.abs(r.rows[6].aug - 0.21 * LIFE_BASE.capKWh * LIFE_BASE.augCost * 0.97 ** 6) < 1e-6, "pays for the 21% replaced");
  // Year 8: the original cells at 76%, plus the new 21% of capacity a year old (97% of new).
  assert.ok(Math.abs(r.rows[7].healthEnd - (0.76 + 0.21 * 0.97)) < 1e-12, `year 8 health ${r.rows[7].healthEnd}`);
});

// ---------------------------------------------------------------------------- battery ageing (NREL's LFP model)
// Reference values from NREL's own code: BLAST-Lite 1.1.3, Lfp_Gr_250AhPrismatic(degradation_scalar=1.25)
// .simulate_battery_life(..., threshold_time=15, is_conserve_energy_throughput=False) at 25 °C, on the
// same charge paths (battery-wear/README.md compares real years too).
test("battery ageing: the port matches NREL's BLAST-Lite on reference charge paths", () => {
  const T = 365 * E.STEPS_PER_DAY, cap = 100;
  const rest = (mwh) => new Float64Array(T).fill(mwh);
  const daily = new Float64Array(T);                     // charge 10%→90% at 0.25 C from 00:00, discharge from 12:00
  for (let t = 0, x = 50; t < T; t++) {
    const k = t % E.STEPS_PER_DAY;
    if (k < 16) x = Math.min(90, x + 6.25); else if (k >= 48 && k < 64) x = Math.max(10, x - 6.25);
    daily[t] = x;
  }
  const cases = [
    ["resting at 50%", rest(50), 50, [0.98758, 0.9711, 0.95839, 0.94851]],
    ["resting at 90%", rest(90), 90, [0.98111, 0.95604, 0.93672, 0.92168]],
    ["one 10–90% cycle a day", daily, 50, [0.97507, 0.92368, 0.87594, 0.83561]],
  ];
  for (const [label, soc, start, want] of cases) {
    const curve = E.ageCurve(E.ageingDays(soc, start, cap, 25), 15, 25);
    [1, 5, 10, 15].forEach((y, i) => assert.ok(Math.abs(curve[y] - want[i]) < 5e-4,
      `${label}, year ${y}: ${curve[y].toFixed(5)} vs NREL ${want[i]}`));
  }
});

test("battery ageing: sitting charged and heat cost more; prices follow NREL's model", () => {
  const b = { ...DEFAULT_BATTERY, wm: "nrel", temp: 25, aug: 120, life: 15 }, g = E.socGrid(b);
  const hc = E.holdCosts(b, g);
  assert.equal(hc[g.lo], 0, "no extra cost at the lowest allowed charge");
  for (let s = g.lo + 1; s <= g.hi; s++) assert.ok(hc[s] >= hc[s - 1] - 1e-12, "never cheaper to hold more charge");
  assert.ok(hc[g.hi] > 0);
  assert.ok(E.holdCosts({ ...b, temp: 35 }, g)[g.hi] > 1.5 * hc[g.hi], "calendar ageing is much faster at 35 °C");
  assert.equal(E.holdCosts({ ...b, wm: "flat" }, g), null, "no holding cost with the flat model");
  const life = E.cycleLife(b);
  assert.ok(life > 5000 && life < 9000, `cycle life ${life}`);
  // The cycle life is where a fresh pack cycling about once a day over the window has lost 20% to cycling.
  const k = E.PACK_FADE * E.kCyc(0.8, 1 / 12, 298.15);
  assert.ok(Math.abs(k * life ** E.LFP.pcyc - 0.2) < 1e-12);
});

test("battery ageing: the agent prices sitting charged, and the ledger charges every strategy for it", () => {
  for (const key of Object.keys(MARKETS)) {
    const m = MARKETS[key];
    const prices = Float64Array.from(m.prices.slice(m.typical * 96, m.typical * 96 + E.N));
    const nrel = { ...DEFAULT_BATTERY, wear: 400, wm: "nrel", temp: 25, aug: 150, life: 15 };
    const w = E.runWindow(prices, nrel, { mode: "forecast", fe: 20, seed: 3 }), g = w.g, hc = E.holdCosts(nrel, g);
    for (const [who, res] of [["AI", w.ai], ["hindsight", w.hind], ["bot", w.bot]]) {
      let hold = 0;
      for (let t = 0; t < E.N; t++) hold += hc[Math.round(res.soc[t] / g.delta)];
      assert.ok(Math.abs(res.holdWear - hold) < 1e-6, `${key} ${who}: holding cost adds up`);
      assert.ok(Math.abs(res.wear - (res.cycles * nrel.wear + hold)) < 1e-6, `${key} ${who}: wear = cycling + holding`);
      const sum = res.stepNet.reduce((a, v) => a + v, 0);
      assert.ok(Math.abs(sum - res.net) < 1e-6 * (1 + Math.abs(res.net)), `${key} ${who}: step profits add up`);
      assert.equal(res.ageing.length, 2 * 4, "two days of ageing stressors");
    }
    // The best plan priced with NREL's model beats the best flat-priced plan, scored the NREL way.
    const flat = E.runWindow(prices, { ...nrel, wm: "flat" }, { mode: "hindsight" }).hind;
    const rescored = E.settle(prices, { moves: flat.moves, soc: flat.soc }, nrel, g, w.meanP, null);
    assert.ok(objective(w.hind, nrel) >= objective(rescored, nrel) - tol(prices, nrel), `${key}: pricing holding never hurts`);
  }
});

// ---------------------------------------------------------------------------- why this trade?
test("every AI trade can be explained with consistent numbers", () => {
  const b = DEFAULT_BATTERY;
  for (const [name, prices] of windows().slice(0, 10)) {
    for (const mode of ["forecast", "hindsight"]) {
      const w = E.runWindow(prices, b, { mode, fe: 20, seed: 6 });
      for (let t = 0; t < E.N; t++) {
        const x = E.explainTrade(prices, w, b, t);
        if (w.ai.modes[t] === E.IDLE) { assert.equal(x, null); continue; }
        assert.equal(x.kind, w.ai.modes[t] === E.CHARGE ? "buy" : "sell", `${name} ${mode} t=${t}`);
        assert.ok(Number.isFinite(x.price) && x.mw > 0, `${name}: price and power`);
        if (x.kind === "buy") assert.ok(Math.abs(x.costPerStored - x.price / x.eta) < 1e-9, `${name}: cost per stored MWh`);
        if (x.margin != null) assert.ok(Number.isFinite(x.margin), `${name}: margin`);
      }
    }
  }
});

// ---------------------------------------------------------------------------- grid services, chosen hourly
for (const key of Object.keys(MARKETS)) require(path.join(__dirname, "..", "assets", "data", `services-${key}.js`));
require(path.join(__dirname, "..", "assets", "data", "services.js"));
const SERVICE_PRICES = global.window.GRID_SERVICE_PRICES;
// Synthetic hourly service prices: a daily shape, a slow drift and a few spikes.
const synthSvc = (hours, seed) => {
  const rng = E.mulberry32(seed);
  return Float64Array.from({ length: hours }, (_, h) =>
    Math.max(0, 6 + 4 * Math.sin((2 * Math.PI * (h % 24)) / 24) + 2 * Math.sin(h / 50) + (rng() < 0.02 ? 40 * rng() : 0)));
};
const RULE_SETS = [
  { hours: 0.5, block: 1, gate: 0 }, { hours: 1, block: 1, gate: 14 }, { hours: 0.25, block: 4, gate: 16 }, { hours: 1 / 6, block: 1, gate: 0 },
];
const objectiveS = (res, b) => res.total - b.frag * res.runs;

// Every hour: the power held back is one of the levels, the trades fit in the rest of the power,
// the charge level leaves the energy and room the level needs, and a block holds one level throughout.
function assertServiceRules(res, b, g, sv, label) {
  const levels = E.serviceLevels(g, sv);
  let prev = g.s0 * g.delta, services = 0;
  for (let h = 0; h < res.reserve.length; h++) {
    const lv = levels.find((l) => Math.abs(l.mw - res.reserve[h]) < 1e-9);
    assert.ok(lv, `${label}: ${res.reserve[h]} MW held at hour ${h} is not a level`);
    if ((sv.offset + h) % sv.block !== 0) assert.equal(res.reserve[h], res.reserve[h - 1], `${label}: block changed at hour ${h}`);
    for (let t = h * E.STEPS_PER_HOUR; t < (h + 1) * E.STEPS_PER_HOUR; t++) {
      assert.ok(Math.abs(res.moves[t]) <= lv.J * g.delta + 1e-9, `${label}: traded ${res.moves[t]} MWh with ${lv.mw} MW held, step ${t}`);
      for (const c of [prev, res.soc[t]]) {
        assert.ok(c >= lv.lo * g.delta - 1e-9 && c <= lv.hi * g.delta + 1e-9, `${label}: charge ${c} outside the window for ${lv.mw} MW, step ${t}`);
      }
      prev = res.soc[t];
    }
    services += res.reserve[h] * sv.prices[sv.offset + h] * sv.availability;
  }
  assert.ok(Math.abs(services - res.services) < 1e-6 * (1 + services), `${label}: services income ${res.services} vs ${services}`);
  assert.ok(Math.abs(res.total - res.net - res.services) < 1e-6, `${label}: total = trading + services`);
}

test("grid services: power held back follows each market's rules, and hindsight is still the maximum", () => {
  const svc = synthSvc(24 * 40, 5);
  for (const b of batteries().slice(0, 6)) {
    const g = E.socGrid(b);
    for (const [name, prices] of windows().filter((_, i) => i % 3 === 0)) {
      for (const rules of RULE_SETS) {
        const o = { ...rules, prices: svc, fallback: 6, offset: 24 * 9 };
        const w = E.runWindow(prices, b, { mode: "forecast", fe: 20, seed: 4, services: o });
        const sv = E.svcSettings(o, o.offset), label = `${name}, ${JSON.stringify(rules)}, ${JSON.stringify(b)}`;
        assertServiceRules(w.ai, b, g, sv, `AI on ${label}`);
        assertServiceRules(w.hind, b, g, sv, `hindsight on ${label}`);
        assert.ok(objectiveS(w.hind, b) >= objectiveS(w.ai, b) - tol(prices, b), `${label}: hindsight ${objectiveS(w.hind, b)} < AI ${objectiveS(w.ai, b)}`);
      }
    }
  }
});

test("grid services: holding nothing back is exactly trading alone", () => {
  const svc = synthSvc(24 * 40, 6);
  for (const b of batteries().slice(0, 4)) {
    for (const [name, prices] of windows().slice(0, 6)) {
      const plain = E.runWindow(prices, b, { mode: "forecast", fe: 20, seed: 8 });
      const none = E.runWindow(prices, b, { mode: "forecast", fe: 20, seed: 8, services: { prices: svc, fixed: 0, offset: 24 } });
      assert.deepEqual(Array.from(none.ai.moves), Array.from(plain.ai.moves), `${name}: AI trades`);
      assert.deepEqual(Array.from(none.hind.moves), Array.from(plain.hind.moves), `${name}: hindsight trades`);
      assert.equal(none.ai.services, 0);
    }
  }
  const m = MARKETS.caiso, prices = Float64Array.from(m.prices.slice(0, 30 * 96)), start = E.parseNaive(m.start);
  const b = { ...DEFAULT_BATTERY, cap: 50 };
  const plain = E.annual(prices, start, b, { mode: "forecast", fe: 20, seed: 42 });
  const none = E.annual(prices, start, b, { mode: "forecast", fe: 20, seed: 42, services: { prices: synthSvc(24 * 30, 7), fixed: 0, gate: 0 } });
  assert.equal(none.ai.net, plain.ai.net, "full-year AI");
  assert.equal(none.hind.net, plain.hind.net, "full-year hindsight");
});

test("grid services: worthless services are never sold, very valuable ones always", () => {
  const b = DEFAULT_BATTERY, g = E.socGrid(b);
  const most = Math.max(...E.serviceLevels(g, E.svcSettings({ prices: [1] })).map((l) => l.mw));
  for (const [name, prices] of windows().slice(0, 6)) {
    for (const [price, held] of [[0, 0], [1e5, most]]) {
      const w = E.runWindow(prices, b, { mode: "forecast", fe: 20, seed: 2,
                                         services: { prices: new Float64Array(24 * 10).fill(price), fallback: price, offset: 48 } });
      for (const res of [w.ai, w.hind]) assert.ok(res.reserve.every((r) => r === held), `${name}: at ${price} per MW-hour holds ${held} MW`);
    }
  }
});

test("grid services: decisions use only service prices known at the time", () => {
  const m = MARKETS.de, prices = Float64Array.from(m.prices.slice(0, 20 * 96)), start = E.parseNaive(m.start);
  const svc = synthSvc(24 * 20, 9), later = Float64Array.from(svc, (v, h) => (h >= 12 * 24 ? 3 * v + 20 * Math.sin(h) ** 2 : v));
  for (const rules of RULE_SETS) {
    const run = (s) => E.annual(prices, start, DEFAULT_BATTERY, { mode: "forecast", fe: 20, seed: 1, services: { ...rules, prices: s, fallback: 6 } }).ai;
    const a = run(svc), z = run(later);
    // Day 12's blocks may be committed on day 11, from prices up to day 11: all unchanged.
    assert.deepEqual(Array.from(a.reserve.slice(0, 13 * 24)), Array.from(z.reserve.slice(0, 13 * 24)), `${JSON.stringify(rules)}: power held to day 12`);
    assert.deepEqual(a.monthly.length, z.monthly.length);
  }
});

test("grid services: a full year on real service prices: hindsight is the maximum, months add up", () => {
  const m = MARKETS.caiso, info = SERVICE_PRICES.caiso, svc = E.decodeSeries(info);
  const b = { ...DEFAULT_BATTERY, cap: 50, pw: 25 };
  const o = { ...E.SERVICE_RULES.caiso, prices: svc, fallback: info.mean };
  const r = E.annual(Float64Array.from(m.prices), E.parseNaive(m.start), b, { mode: "forecast", fe: 20, seed: 42, services: o });
  const g = E.socGrid(b), levels = E.serviceLevels(g, E.svcSettings(o, 0));
  for (const [who, y] of [["AI", r.ai], ["hindsight", r.hind]]) {
    const services = y.monthly.reduce((s, mo) => s + mo.services, 0);
    assert.ok(Math.abs(services - y.services) < 1e-4 * (1 + y.services), `${who}: months' services ${services} vs year ${y.services}`);
    assert.equal(y.reserve.length, 365 * 24);
    assert.ok(y.reserve.every((v) => levels.some((l) => Math.abs(l.mw - v) < 1e-9)), `${who}: levels`);
  }
  assert.ok(objectiveS(r.hind, b) >= objectiveS(r.ai, b) - 1e-3, "hindsight objective >= AI objective");
  assert.ok(r.ai.services > 0, "the AI sells some grid services");
});

test("bundled grid-services prices: every hour of the year, matching the published averages", () => {
  for (const key of Object.keys(MARKETS)) {
    const info = SERVICE_PRICES[key], s = E.decodeSeries(info), avg = global.window.GRID_SERVICES[key].svc;
    assert.equal(info.year, MARKETS[key].year, `${key}: same year as the energy prices`);
    assert.equal(s.length, 365 * 24, `${key}: hours`);
    assert.ok(s.every((v) => Number.isFinite(v) && v >= 0), `${key}: finite, not negative`);
    const mean = s.reduce((a, v) => a + v, 0) / s.length;
    assert.ok(Math.abs(mean - avg) < 0.051, `${key}: average ${mean} vs published ${avg}`);
  }
});
