"""Turn the downloads of tools/fetch_outside.py into data/outside/<market>-<year>.csv.gz: the market
operators' forecasts of demand, wind and solar for every hour of the year, each with the time it was
published, so the price forecast only ever uses forecasts that existed at the time.

Usage: python tools/build_outside.py <download_dir> --year 2025 [--markets de,caiso,ercot,sa]

One row per forecast of one hour:
  hour     the hour forecast (its start), in the market's standard time all year, like the prices
  issued   when that forecast was published, on the same clock
  load, wind, solar   forecast MW (hourly averages)

  Germany, California, Texas   one day-ahead forecast per hour, for each local calendar day, taken as
                               published at 18:00 local time the day before in Germany (the deadline
                               for the transmission operators' wind and solar forecasts) and at 10:00 in
                               California and Texas (California's day-ahead market closes at 10:00)
  South Australia              every hourly run of AEMO's pre-dispatch outlook (PDPASA), for each of the
                               next 24 hours it covers: several forecasts of each hour, issued at
                               different times. A run is normally published 12-27 minutes before the
                               time it is labelled with; issued is the later of that label and the
                               run's LASTCHANGED time (two runs in 2023 came out a few minutes late,
                               and are only used from the next hour). See below for the change of run
                               type in August 2025.

Only the Python standard library is needed (on Windows, plus `pip install tzdata` for the time zones).
"""
import bisect
import csv
import glob
import gzip
import io
import json
import sys
import zipfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
ARGS = [a for i, a in enumerate(sys.argv[1:], 1) if not a.startswith("--") and sys.argv[i - 1] not in ("--year", "--markets")]
SRC = Path(ARGS[0])
YEAR = int(sys.argv[sys.argv.index("--year") + 1])
MARKETS = sys.argv[sys.argv.index("--markets") + 1].split(",") if "--markets" in sys.argv else ["de", "caiso", "ercot", "sa"]
OUT = ROOT / "data" / "outside"
OUT.mkdir(parents=True, exist_ok=True)
H = timedelta(hours=1)
FMT = "%Y-%m-%d %H:%M"

# Each market's standard time all year (as the prices), its local time zone, and when the day-ahead
# forecast for a local day is published (local time on the day before).
STD = {"de": timedelta(hours=1), "caiso": timedelta(hours=-8), "ercot": timedelta(hours=-6)}
ZONE = {"de": "Europe/Berlin", "caiso": "America/Los_Angeles", "ercot": "America/Chicago"}
PUBLISHED = {"de": 18, "caiso": 10, "ercot": 10}


def std_from_utc(market, t):
    return t.replace(tzinfo=None) + STD[market]


def issued_for(market, hour_std):
    """When the day-ahead forecast of this hour (standard time) was published, in standard time."""
    utc = (hour_std - STD[market]).replace(tzinfo=timezone.utc)
    local_day = utc.astimezone(ZoneInfo(ZONE[market])).date()
    pub = datetime(local_day.year, local_day.month, local_day.day, PUBLISHED[market], tzinfo=ZoneInfo(ZONE[market])) - timedelta(days=1)
    return std_from_utc(market, pub.astimezone(timezone.utc))


def hourly(points):
    """{hour start: mean} from (time, value) points at any step within the hour."""
    acc = defaultdict(list)
    for t, v in points:
        if v is not None:
            acc[t.replace(minute=0, second=0)].append(v)
    return {t: sum(v) / len(v) for t, v in acc.items()}


def in_year(t):
    return t.year == YEAR


def write(market, rows, columns):
    path = OUT / f"{market}-{YEAR}.csv.gz"
    hours = len({r[0] for r in rows if in_year(r[0])})
    if hours < 0.95 * (365 + (YEAR % 4 == 0)) * 24:
        # A thin file would tell the backtest the year is covered; without one it uses prices only.
        print(f"  {market}: only {hours} hours of {YEAR} covered; nothing written", flush=True)
        return
    with gzip.open(path, "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(columns)
        for r in rows:
            up = r[1] + timedelta(seconds=59)       # issued rounded up to the minute, never down
            w.writerow([r[0].strftime(FMT), up.strftime(FMT)] + ["" if v is None else round(v, 1) for v in r[2:]])
    print(f"  {path.relative_to(ROOT)}: {len(rows)} rows", flush=True)


def day_ahead(market, series):
    """Rows (hour, issued, load, wind, solar) from {name: {hour: MW}} with one forecast per hour."""
    hours = sorted(h for h in series["load"] if in_year(h))
    rows = [(h, issued_for(market, h), series["load"].get(h), series.get("wind", {}).get(h), series.get("solar", {}).get(h))
            for h in hours]
    missing = 365 * 24 + (YEAR % 4 == 0) * 24 - len(rows)
    print(f"  {market}: {len(rows)} hours, {missing} missing", flush=True)
    return rows


# ---- Germany: Energy-Charts, unix seconds (15-minute values) -> CET standard time
if "de" in MARKETS:
    parts = {}
    for kind in ("load", "solar", "wind_onshore", "wind_offshore"):
        pts = {}
        for f in sorted(glob.glob(str(SRC / f"de_{kind}_*.json"))):
            d = json.loads(Path(f).read_text(encoding="utf-8"))
            for t, v in zip(d["unix_seconds"], d["forecast_values"]):
                pts[t] = v
        parts[kind] = hourly((std_from_utc("de", datetime.fromtimestamp(t, timezone.utc)), v) for t, v in pts.items())
    wind = {h: parts["wind_onshore"][h] + parts["wind_offshore"].get(h, 0.0) for h in parts["wind_onshore"]}
    write("de", day_ahead("de", {"load": parts["load"], "wind": wind, "solar": parts["solar"]}),
          ["hour", "issued", "load", "wind", "solar"])


def oasis_rows(pattern):
    for f in sorted(glob.glob(str(SRC / pattern))):
        z = zipfile.ZipFile(f)
        for name in z.namelist():
            yield from csv.DictReader(io.TextIOWrapper(z.open(name), encoding="utf-8"))


# ---- California: CAISO OASIS, GMT -> PST (UTC-8)
if "caiso" in MARKETS:
    t_of = lambda r: std_from_utc("caiso", datetime.fromisoformat(r["INTERVALSTARTTIME_GMT"]).astimezone(timezone.utc))
    load = {t_of(r): float(r["MW"]) for r in oasis_rows("caiso_load_*.zip")
            if r["TAC_AREA_NAME"] == "CA ISO-TAC" and r["XML_DATA_ITEM"] == "SYS_FCST_DA_MW"}
    by_hub = {(r["RENEWABLE_TYPE"], t_of(r), r["TRADING_HUB"]): float(r["MW"]) for r in oasis_rows("caiso_ren_*.zip")
              if r["MARKET_RUN_ID"] == "DAM"}
    ren = {"Wind": defaultdict(float), "Solar": defaultdict(float)}
    for (kind, t, _), mw in by_hub.items():
        if kind in ren:
            ren[kind][t] += mw                     # summed over the trading hubs (NP15, SP15, ZP26)
    write("caiso", day_ahead("caiso", {"load": load, "wind": dict(ren["Wind"]), "solar": dict(ren["Solar"])}),
          ["hour", "issued", "load", "wind", "solar"])

# ---- Texas: EIA-930, ERCOT (ERCO) day-ahead demand forecast, UTC hour-ending -> CST (UTC-6) hour start
if "ercot" in MARKETS:
    load = {}
    for f in sorted(glob.glob(str(SRC / "eia930_*.csv"))):
        for r in csv.DictReader(open(f, encoding="utf-8-sig", newline="")):
            if r["Balancing Authority"] != "ERCO" or not r["Demand Forecast (MW)"].strip():
                continue
            end = datetime.strptime(r["UTC Time at End of Hour"], "%m/%d/%Y %I:%M:%S %p")
            load[end - H + STD["ercot"]] = float(r["Demand Forecast (MW)"].replace(",", ""))
    write("ercot", day_ahead("ercot", {"load": load}), ["hour", "issued", "load", "wind", "solar"])

# ---- South Australia: AEMO PDPASA, every run on the hour, SA1. Times are AEST market time (UTC+10)
# like the prices; intervals are 30 minutes, labelled by their end.
#
# PDPASA has two run types. OUTAGE_LRC (with planned outages, and a cautious, low view of wind and
# solar) is the only one until July 2024; LOR (an expected view: about twice the wind) is added from
# August 2024, and from August 2025 it is the only one. Demand is the same in both. To keep one
# consistent series, OUTAGE_LRC is used wherever it exists; after it stops, LOR's wind and solar are
# mapped onto OUTAGE_LRC's scale by matching quantiles over the months when both were published, all
# before the switch, so the mapping uses nothing from the time it is applied to. (Surplus reserve is
# left out: mapped the same way it came out further from OUTAGE_LRC's than unmapped.)
def quantile_map(pairs):
    """A rising map from LOR values to OUTAGE_LRC's: the value at the same quantile (201 points)."""
    xs, ys = sorted(a for a, _ in pairs), sorted(b for _, b in pairs)
    X = [xs[round(k * (len(xs) - 1) / 200)] for k in range(201)]
    Y = [ys[round(k * (len(ys) - 1) / 200)] for k in range(201)]

    def f(x):
        if x is None:
            return None
        i = bisect.bisect_left(X, x)
        if i == 0 or i == len(X):
            return Y[min(i, len(X) - 1)]             # beyond what was seen: the edge
        a, b = X[i - 1], X[i]
        return Y[i] if a == b else Y[i - 1] + (Y[i] - Y[i - 1]) * (x - a) / (b - a)
    return f


if "sa" in MARKETS:
    vals = {"OUTAGE_LRC": {}, "LOR": {}}             # type -> (run, half-hour start) -> values
    types, published = defaultdict(int), {}          # (type, run) -> when it was last changed
    for f in sorted(glob.glob(str(SRC / "sa_pdpasa_*.zip"))):
        z = zipfile.ZipFile(f)
        for name in z.namelist():
            hdr = None
            for row in csv.reader(io.TextIOWrapper(z.open(name), encoding="utf-8", newline="")):
                if row[0] == "I":
                    hdr = {k: i for i, k in enumerate(row)}
                    continue
                if row[0] != "D" or row[hdr["REGIONID"]] != "SA1":
                    continue
                run = datetime.strptime(row[hdr["RUN_DATETIME"]], "%Y/%m/%d %H:%M:%S")
                kind = row[hdr["RUNTYPE"]]
                types[kind] += 1
                if run.minute or kind not in vals:
                    continue
                changed = datetime.strptime(row[hdr["LASTCHANGED"]], "%Y/%m/%d %H:%M:%S")
                published[(kind, run)] = max(changed, published.get((kind, run), changed))
                start = datetime.strptime(row[hdr["INTERVAL_DATETIME"]], "%Y/%m/%d %H:%M:%S") - timedelta(minutes=30)
                num = lambda k: float(row[hdr[k]]) if row[hdr[k]] != "" else None
                vals[kind][(run, start)] = (num("DEMAND50"), num("SS_WIND_UIGF"), num("SS_SOLAR_UIGF"))
    late = sorted({r for (k, r), t in published.items() if t > r})
    print(f"  sa: rows by run type {dict(types)}; runs changed after their label: "
          f"{', '.join(f'{r:%Y-%m-%d %H:%M}' for r in late) or 'none'}", flush=True)

    lrc, lor = vals["OUTAGE_LRC"], vals["LOR"]
    lrc_runs = {r for r, _ in lrc}
    lor_only = sorted({r for r, _ in lor} - lrc_runs)
    switch = lor_only[0] if lor_only else None
    maps = None
    if switch:
        both = [k for k in lor if k in lrc and k[0] < switch]
        if len({r for r, _ in both}) < 24 * 60:
            raise SystemExit(f"sa: too few runs with both types before {switch} to map LOR onto OUTAGE_LRC")
        held = switch - timedelta(days=30)
        fit = lambda keys, q: quantile_map([(lor[k][q], lrc[k][q]) for k in keys if lor[k][q] is not None and lrc[k][q] is not None])
        # Check on the last 30 days before the switch, with a map fitted on the months before them.
        early_map = {q: fit([k for k in both if k[0] < held], q) for q in (1, 2)}
        check = [k for k in both if k[0] >= held]
        for q, label in ((1, "wind"), (2, "solar")):
            err = [abs(early_map[q](lor[k][q]) - lrc[k][q]) for k in check if lor[k][q] is not None and lrc[k][q] is not None]
            spread = [abs(lrc[k][q] - lor[k][q]) for k in check if lor[k][q] is not None and lrc[k][q] is not None]
            print(f"  sa: mapped LOR {label} vs OUTAGE_LRC, last 30 days before the switch: mean error "
                  f"{sum(err) / len(err):.0f} MW (unmapped {sum(spread) / len(spread):.0f} MW)", flush=True)
        maps = {q: fit(both, q) for q in (1, 2)}
        print(f"  sa: OUTAGE_LRC runs stop at {switch:%Y-%m-%d %H:%M}; {len(lor_only)} later runs mapped from LOR, "
              f"the map fitted on {len({r for r, _ in both})} runs with both types", flush=True)

    halves = defaultdict(list)                       # (run, hour) -> its half-hours' values
    issued = {}                                      # run -> when its numbers were all out
    for (run, start), v in lrc.items():
        halves[(run, start.replace(minute=0))].append(v)
        issued[run] = max(run, published[("OUTAGE_LRC", run)])
    for (run, start), v in lor.items():
        if switch and run >= switch:
            halves[(run, start.replace(minute=0))].append((v[0], maps[1](v[1]), maps[2](v[2])))
            issued[run] = max(run, published[("LOR", run)])
    rows, outside_day = [], 0
    for (run, hour), v in sorted(halves.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        if hour < run or hour >= run + 24 * H:
            outside_day += 1
            continue
        if len(v) != 2 or not in_year(run):
            continue                                 # only whole hours, from this year's runs
        mean = [None if any(x[k] is None for x in v) else (v[0][k] + v[1][k]) / 2 for k in range(3)]
        rows.append((hour, issued[run], *mean))
    print(f"  sa: {len(rows)} forecasts of {len({r[0] for r in rows})} hours from {len({r[1] for r in rows})} runs "
          f"({outside_day} run-hours beyond the next 24 hours left out)", flush=True)
    write("sa", rows, ["hour", "issued", "load", "wind", "solar"])
