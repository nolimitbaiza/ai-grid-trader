"""Grid-services (reserve) prices per market for one year, per MW of power held back per hour:
  services.js            yearly averages, the demo's default "Grid services price"
  services-<market>.js   the price for every hour of the year, which the agent chooses its hourly
                         grid-services share against (loaded only when that market is opened)

Usage: python tools/build_services.py <download_dir> [assets/data] --year 2025 [--all-days]
       (an earlier year for the backtest: ... raw-2024 data/history/2024 --year 2024 --all-days)
       (tools/fetch_data.py downloads everything below)

Downloads expected in <download_dir> (all public):
  California (CAISO OASIS, day-ahead ancillary services, system region), each request < 31 days:
    cas_<RU|RD|SR|NR>_<yyyymmdd>.zip
      https://oasis.caiso.com/oasisapi/SingleZip?queryname=PRC_AS&startdatetime=20250101T08:00-0000
      &enddatetime=20250131T08:00-0000&version=1&market_run_id=DAM&anc_type=RU&anc_region=AS_CAISO_EXP&resultformat=6
  Germany (regelleistung.net, the German TSOs' tender platform), one file per day and product:
    de/FCR_2025-01-01.xlsx   https://www.regelleistung.net/apps/crds/api/v2/tenders/results/aggregated
    de/aFRR_2025-01-01.xlsx    ?deliveryDate=2025-01-01&productType=FCR&market=CAPACITY&exportFormat=xlsx
  South Australia (AEMO NEMweb, MMSDM monthly archive, 5-minute dispatch prices incl. FCAS):
    aemo_01.zip ... aemo_12.zip
      https://nemweb.com.au/Data_Archive/Wholesale_Electricity/MMSDM/2025/MMSDM_2025_01/
      MMSDM_Historical_Data_SQLLoader/DATA/PUBLIC_ARCHIVE%23DISPATCHPRICE%23FILE01%23202501010000.zip
  Texas (ERCOT), the yearly file of day-ahead ancillary-service clearing prices, downloaded by hand:
    *DAMASMCPC_2025.zip  "Historical DAM Clearing Prices for Capacity" on https://www.ercot.com/mktinfo/prices
      (ERCOT turns away scripts). Without it, the Texas prices already published are kept.

Products a battery can sell with the same megawatt held back at the same time:
  California:      regulation up + regulation down (capacity payments only; mileage not included)
  Texas:           regulation up + regulation down, like California (ERCOT day-ahead market)
  Germany:         FCR (symmetric, one price per 4-hour block); aFRR shown for comparison
  South Australia: the six contingency FCAS markets (raise and lower, 6 s / 60 s / 5 min).
                   The 1-second and regulation markets are left out: they are small and their
                   averages are dominated by a handful of extreme price events.

Hours are in each market's standard time all year, like the energy prices (tools/build_markets.py):
hour 0 is 1 January 00:00. Germany's FCR blocks are four local hours, so in summer time each block
covers 23:00-03:00, 03:00-07:00, ... in standard time.
"""
import base64
import csv
import glob
import io
import json
import statistics
import struct
import sys
import warnings
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

warnings.filterwarnings("ignore")
ARGS = [a for i, a in enumerate(sys.argv[1:], 1) if not a.startswith("--") and sys.argv[i - 1] != "--year"]
SRC = Path(ARGS[0])
OUT_DIR = Path(ARGS[1]) if len(ARGS) > 1 else Path(__file__).resolve().parent.parent / "assets" / "data"
OUT = OUT_DIR / "services.js"
YEAR = int(sys.argv[sys.argv.index("--year") + 1]) if "--year" in sys.argv else 2025
START = datetime(YEAR, 1, 1)
# 365 days like the demo's prices (in a leap year, 31 December is left out), or every day with --all-days.
HOURS = ((datetime(YEAR + 1, 1, 1) - START).days if "--all-days" in sys.argv else 365) * 24
H = timedelta(hours=1)


def hour_of(t):
    """Hour index of naive standard-time t (None outside the year)."""
    k = int((t - START) // H)
    return k if 0 <= k < HOURS else None


def add(series, t, v):
    k = hour_of(t)
    if k is not None:
        series[k] = series.get(k, 0.0) + v


def caiso():
    if not glob.glob(str(SRC / "cas_*.zip")):
        return None, None
    out, hourly = {}, {}
    for prod in ("RU", "RD", "SR", "NR"):
        vals, seen = [], set()
        for f in sorted(glob.glob(str(SRC / f"cas_{prod}_*.zip"))):
            z = zipfile.ZipFile(f)
            for r in csv.DictReader(io.TextIOWrapper(z.open(z.namelist()[0]))):
                if r.get("ANC_REGION") != "AS_CAISO_EXP" or r["INTERVALSTARTTIME_GMT"] in seen:
                    continue
                seen.add(r["INTERVALSTARTTIME_GMT"])
                vals.append(float(r["MW"]))
                if prod in ("RU", "RD"):                             # GMT -> PST (UTC-8)
                    t = datetime.fromisoformat(r["INTERVALSTARTTIME_GMT"].replace("Z", "+00:00"))
                    add(hourly, t.astimezone(timezone.utc).replace(tzinfo=None) - timedelta(hours=8), float(r["MW"]))
        if vals:
            out[prod] = (statistics.mean(vals), statistics.median(vals), len(vals))
    return out, hourly


def cest(t):
    """True if naive German local time t is summer time (last Sunday of March to last Sunday of October)."""
    last_sunday = lambda m: max(datetime(t.year, m, d) for d in range(25, 32) if datetime(t.year, m, d).weekday() == 6)
    return last_sunday(3) + timedelta(hours=2) <= t < last_sunday(10) + timedelta(hours=3)


def germany():
    if not glob.glob(str(SRC / "de" / "*.xlsx")):
        return None, None
    import openpyxl
    out, hourly = {}, {}
    for prod in ("FCR", "aFRR"):
        vals = {}
        for f in sorted(glob.glob(str(SRC / "de" / f"{prod}_*.xlsx"))):
            rows = list(openpyxl.load_workbook(f).active.iter_rows(values_only=True))
            head = rows[0]
            if prod == "FCR":
                col = head.index("GERMANY_SETTLEMENTCAPACITY_PRICE_[EUR/MW]")
                name = head.index("PRODUCTNAME")
                for r in rows[1:]:
                    if isinstance(r[col], (int, float)):                      # "-" = no result
                        vals.setdefault("FCR", []).append(float(r[col]) / 4)   # per 4-hour block -> per hour
                        first = int(r[name].split("_")[1])                     # NEGPOS_00_04: local 00-04
                        for k in range(4):
                            local = r[0] + timedelta(hours=first + k)
                            t = local - H if cest(local) else local
                            k_ = hour_of(t)
                            if k_ is not None and k_ not in hourly:            # the repeated October hour: once
                                hourly[k_] = float(r[col]) / 4
            else:
                col = head.index("GERMANY_AVERAGE_CAPACITY_PRICE_[(EUR/MW)/h]")
                for r in rows[1:]:
                    if isinstance(r[col], (int, float)):
                        vals.setdefault(r[3][:3], []).append(float(r[col]))    # POS / NEG
        for k, v in vals.items():
            out[k] = (statistics.mean(v), statistics.median(v), len(v))
    return out, hourly


CONTINGENCY = ["RAISE6SEC", "RAISE60SEC", "RAISE5MIN", "LOWER6SEC", "LOWER60SEC", "LOWER5MIN"]


def australia():
    if not glob.glob(str(SRC / "aemo_*.zip")):
        return None, None
    cols, vals, sums = None, {}, {}
    for f in sorted(glob.glob(str(SRC / "aemo_*.zip"))):
        z = zipfile.ZipFile(f)
        for line in csv.reader(io.TextIOWrapper(z.open(z.namelist()[0]))):
            if line[0] == "I":
                cols = line
                continue
            if line[0] != "D" or line[6] != "SA1" or line[8] != "0":
                continue
            r = dict(zip(cols, line))
            for k, v in r.items():
                if k.endswith("RRP") and k != "RRP" and v:
                    vals.setdefault(k[:-3], []).append(float(v))
            # AEST market time, interval-ending: the 00:05 interval belongs to hour 0.
            k = hour_of(datetime.strptime(r["SETTLEMENTDATE"], "%Y/%m/%d %H:%M:%S") - timedelta(minutes=5))
            if k is not None:
                s, n = sums.get(k, (0.0, 0))
                sums[k] = (s + sum(float(r[c + "RRP"]) for c in CONTINGENCY), n + 1)
    hourly = {k: s / n for k, (s, n) in sums.items()}
    return {k: (statistics.mean(v), statistics.median(v), len(v)) for k, v in vals.items()}, hourly


def us_dst(t, repeated):
    """True if naive local start time t is in US daylight time (as in tools/build_markets.py)."""
    mar = datetime(t.year, 3, 8 + (6 - datetime(t.year, 3, 8).weekday()) % 7, 2)
    nov = datetime(t.year, 11, 1 + (6 - datetime(t.year, 11, 1).weekday()) % 7, 1)
    if nov <= t < nov + timedelta(hours=1):
        return not repeated
    return mar <= t < nov


def ercot():
    files = sorted(glob.glob(str(SRC / f"*DAMASMCPC_{YEAR}.zip")))
    if not files:
        return None, None
    z = zipfile.ZipFile(files[-1])
    vals, hourly = {}, {}
    for r in csv.DictReader(io.TextIOWrapper(z.open(z.namelist()[0]))):
        r = {k.strip(): v for k, v in r.items()}
        for k in ("REGUP", "REGDN", "RRS", "ECRS", "NSPIN"):
            if r.get(k):
                vals.setdefault(k, []).append(float(r[k]))
        # Central Prevailing Time, hour ending -> CST (UTC-6) all year.
        t = datetime.strptime(r["Delivery Date"], "%m/%d/%Y") + timedelta(hours=int(r["Hour Ending"][:2]) - 1)
        if us_dst(t, r["Repeated Hour Flag"] == "Y"):
            t -= H
        k = hour_of(t)
        if k is not None and k not in hourly:
            hourly[k] = float(r["REGUP"]) + float(r["REGDN"])
    return {k: (statistics.mean(v), statistics.median(v), len(v)) for k, v in vals.items()}, hourly


def show(name, d):
    print(f"\n{name}  (mean / median per MW per hour, n)")
    for k, (m, med, n) in d.items():
        print(f"  {k:12s} {m:8.2f} {med:8.2f} {n:7d}")


(ca, ca_h), (de, de_h), (sa, sa_h), (tx, tx_h) = caiso(), germany(), australia(), ercot()
for name, d in (("California, CAISO day-ahead ($)", ca), ("Texas, ERCOT day-ahead ($)", tx),
                ("Germany (EUR)", de), ("South Australia SA1 (A$)", sa)):
    if d:
        show(name, d)
# Refuse to publish prices from an incomplete download (more than 5% of the year missing).
complete = {}
if ca: complete["California"] = len(ca_h) / HOURS
if tx: complete["Texas"] = len(tx_h) / HOURS
if de: complete["Germany"] = len(de_h) / HOURS
if sa: complete["South Australia"] = len(sa_h) / HOURS
short = [f"{k} ({v:.0%})" for k, v in complete.items() if v < 0.95]
if short:
    sys.exit("Incomplete data for: " + ", ".join(short))

OUT_DIR.mkdir(parents=True, exist_ok=True)
CURRENCY = {"caiso": "USD", "ercot": "USD", "de": "EUR", "sa": "AUD"}
for key, hourly in (("caiso", ca_h), ("ercot", tx_h), ("de", de_h), ("sa", sa_h)):
    if not hourly:
        continue
    series, last, filled = [], None, 0
    for k in range(HOURS):                                       # gaps: the previous hour's price
        v = hourly.get(k)
        if v is None:
            v = last if last is not None else next(hourly[j] for j in sorted(hourly))
            filled += 1
        series.append(v)
        last = v
    data = base64.b64encode(struct.pack(f"<{HOURS}f", *series)).decode()
    info = {"year": YEAR, "start": START.strftime("%Y-%m-%d %H:%M"), "hours": HOURS,
            "mean": round(statistics.mean(series), 3), "data": data}
    with open(OUT_DIR / f"services-{key}.js", "w", encoding="utf-8") as f:
        f.write(f"/* Grid-services price for every hour of {YEAR}, {CURRENCY[key]} per MW held back per hour, in the\n")
        f.write("   market's standard time like prices-" + key + ".js (base64 of little-endian float32).\n")
        f.write("   Generated by tools/build_services.py. */\n")
        f.write("window.GRID_SERVICE_PRICES = window.GRID_SERVICE_PRICES || {};\n")
        f.write(f"window.GRID_SERVICE_PRICES[{json.dumps(key)}] = " + json.dumps(info, separators=(",", ":")) + ";\n")
    print(f"{key}: {HOURS} hours, mean {info['mean']}, max {max(series):.1f}, {filled} filled in")

r1 = lambda v: round(v, 1)
out = {
    "year": YEAR,
    "caiso": {"svc": r1(ca["RU"][0] + ca["RD"][0])} if ca else None,
    "ercot": {"svc": r1(tx["REGUP"][0] + tx["REGDN"][0])} if tx else None,
    "de": {"svc": r1(de["FCR"][0]), "afrr": r1(de["POS"][0] + de["NEG"][0])} if de and "POS" in de else
          {"svc": r1(de["FCR"][0])} if de else None,
    "sa": {"svc": r1(sum(sa[k][0] for k in CONTINGENCY))} if sa else None,
}
# A market with no downloads (in practice Texas, which can't be fetched by a script) keeps the
# average already published.
old = OUT.read_text(encoding="utf-8") if OUT.exists() else "{}"
published = json.loads(old[old.index("{"):old.rindex("}") + 1]) if "{" in old else {}
for k in ("caiso", "ercot", "de", "sa"):
    if out[k] is None:
        out[k] = published.get(k)
        print(f"{k}: no downloads in {SRC}; keeping the published average {published.get(k)}")
print("\nDefaults:", out)
with open(OUT, "w", encoding="utf-8") as f:
    f.write(f"/* Average grid-services prices for {YEAR}, per MW of reserved power per hour, local currency.\n")
    f.write("   caiso: regulation up + down (CAISO OASIS, day-ahead); ercot: regulation up + down (ERCOT,\n")
    f.write("   day-ahead); de: FCR, with aFRR up + down for comparison (regelleistung.net); sa: six\n")
    f.write("   contingency FCAS markets (AEMO).\n")
    f.write("   Generated by tools/build_services.py. */\n")
    f.write("window.GRID_SERVICES = " + json.dumps(out, separators=(",", ":")) + ";\n")
print("wrote", OUT)
