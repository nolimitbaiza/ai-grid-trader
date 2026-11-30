"""Checks this project's port of NREL's LFP ageing model against NREL's own code, BLAST-Lite.

Runs BLAST-Lite's Lfp_Gr_250AhPrismatic, unmodified, on the charge paths from paths.js (15 years
of the same year, 25 °C, energy throughput not conserved, as in the demo's lifetime model where
trading revenue falls with health) and compares the capacity left after 1, 5, 10 and 15 years with
the port's, for packs (degradation_scalar 1.25, as in the demo) and single cells (1.0).
Writes battery-wear/validation.json.

Setup (BLAST-Lite's other dependencies download weather data and aren't needed here):
    node battery-wear/paths.js
    pip install blast-lite==1.1.3 --no-deps --ignore-requires-python
    python battery-wear/check_blast.py
"""
import json
import sys
import types
import warnings
from pathlib import Path

# blast.utils imports helpers for weather data (h5pyd, geopy) that the ageing models don't use.
for name in ("h5pyd", "geopy", "geopy.geocoders"):
    sys.modules.setdefault(name, types.ModuleType(name))
sys.modules["geopy.geocoders"].Nominatim = object
import numpy as np  # noqa: E402

if not hasattr(np, "trapz"):  # BLAST-Lite was written for NumPy 1.x
    np.trapz = np.trapezoid
warnings.filterwarnings("ignore")
from blast.models import Lfp_Gr_250AhPrismatic  # noqa: E402

HERE = Path(__file__).parent
YEARS = (1, 5, 10, 15)
paths = json.loads((HERE / "paths.json").read_text())
results = {}
worst = 0.0
for name, p in paths.items():
    soc = np.array(p["soc"], dtype=float)
    t = np.arange(len(soc), dtype=float) * 900.0
    row = {}
    for kind, scalar in (("pack", 1.25), ("cell", 1.0)):
        m = Lfp_Gr_250AhPrismatic(degradation_scalar=scalar)
        m.simulate_battery_life({"Time_s": t, "SOC": soc, "Temperature_C": np.full_like(soc, 25.0)},
                                threshold_time=15, is_conserve_energy_throughput=False)
        nrel = [float(np.interp(365 * y, m.stressors["t_days"], m.outputs["q"])) for y in YEARS]
        port = [p[kind][y] for y in YEARS]
        gap = max(abs(a - b) for a, b in zip(nrel, port))
        worst = max(worst, gap)
        row[kind] = {"nrel": [round(v, 5) for v in nrel], "port": [round(v, 5) for v in port], "maxGapPoints": round(100 * gap, 3)}
        print(f"{name:7s} {kind}: NREL {' '.join(f'{v:.4f}' for v in nrel)} | port {' '.join(f'{v:.4f}' for v in port)}"
              f" | largest gap {100 * gap:.2f} points")
    results[name] = row
(HERE / "validation.json").write_text(json.dumps({"years": YEARS, "blastLite": "1.1.3", "paths": results}, indent=1) + "\n")
print(f"largest gap anywhere: {100 * worst:.2f} percentage points of capacity")
