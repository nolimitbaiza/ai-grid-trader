"""Download one calendar year of outside information for the price forecast: the market operators'
own forecasts of demand, wind and solar, as they were published before each day.

Usage: python tools/fetch_outside.py <download_dir> --year 2025 [--markets de,ercot,sa]

  Germany          Energy-Charts: the transmission operators' day-ahead forecasts of load, solar and
                   onshore and offshore wind
  California       CAISO OASIS: the day-ahead system load forecast (SLD_FCST) and the day-ahead wind
                   and solar forecast (SLD_REN_FCST)
  Texas            EIA-930 (U.S. Energy Information Administration): ERCOT's day-ahead demand forecast.
                   ERCOT's own wind and solar forecasts are only on its website and API, which turn
                   automated requests away
  South Australia  AEMO's MMSDM archive: every 30-minute run of the pre-dispatch outlook (PDPASA):
                   demand, wind and solar availability and surplus reserve, for the next 16-40 hours

Writes into <download_dir> the files tools/build_outside.py reads. Files already downloaded are kept,
so an interrupted run can simply be started again. Only the Python standard library is needed. Takes
about 10 minutes (CAISO is queried in 30-day pieces with pauses), and about 1.3 GB for a year.
"""
import io
import sys
import time
import zipfile
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

ARGS = [a for i, a in enumerate(sys.argv[1:], 1) if not a.startswith("--") and sys.argv[i - 1] not in ("--year", "--markets")]
OUT = Path(ARGS[0])
YEAR = int(sys.argv[sys.argv.index("--year") + 1]) if "--year" in sys.argv else date.today().year - 1
# California's price service only keeps about 39 months, so earlier years are fetched without it.
MARKETS = sys.argv[sys.argv.index("--markets") + 1].split(",") if "--markets" in sys.argv else ["de", "caiso", "ercot", "sa"]
UA = {"User-Agent": "Mozilla/5.0 (compatible; ai-grid-trader-data/1.0)"}
OUT.mkdir(parents=True, exist_ok=True)
stats = {"new": 0, "kept": 0, "failed": []}


def get(url, name, pause=0.0, check=None, record=True):
    """Download url into <download_dir>/name unless it is there; True if the file is there after."""
    path = OUT / name
    if path.exists() and path.stat().st_size > 0:
        stats["kept"] += 1
        return True
    err = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=300) as r:
                data = r.read()
            if check and not check(data):
                raise ValueError("unexpected content")
            path.write_bytes(data)
            stats["new"] += 1
            time.sleep(pause)
            return True
        except (urllib.error.URLError, TimeoutError, ValueError, ConnectionError) as e:
            err = e
            if not record and isinstance(e, ValueError):
                time.sleep(pause)
                break                               # a refusal, not a network error: no point retrying
            time.sleep(5 * (attempt + 1) + pause)
    if record:
        stats["failed"].append(f"{name}: {err}")
    print("  FAILED" if record else "  refused:", name, err, flush=True)
    return False


is_zip = lambda d: d[:2] == b"PK"


def is_csv_zip(d):
    """CAISO answers errors with a zip too, holding an XML message instead of a CSV."""
    return is_zip(d) and zipfile.ZipFile(io.BytesIO(d)).namelist()[0].lower().endswith(".csv")
is_json = lambda d: d[:1] == b"{" and b"unix_seconds" in d[:200]
is_eia = lambda d: b"Balancing Authority" in d[:200]


def oasis(query, extra, t, e):
    return (f"https://oasis.caiso.com/oasisapi/SingleZip?queryname={query}&startdatetime={t:%Y%m%dT%H:%M}-0000"
            f"&enddatetime={e:%Y%m%dT%H:%M}-0000&version=1&{extra}&resultformat=6")


def caiso_ranges(days):
    """CAISO OASIS accepts at most 31 trading days per request; times are GMT (midnight PST = 08:00,
    which in summer is 01:00 daylight time, so 31 days would touch 32 trading days: use 30)."""
    t, end = datetime(YEAR, 1, 1, 8), datetime(YEAR + 1, 1, 1, 8)
    while t < end:
        e = min(t + timedelta(days=days), end)
        yield t, e
        t = e


print(f"Downloading {YEAR}'s outside information into {OUT}", flush=True)

print("Germany: day-ahead forecasts of load, solar and wind (Energy-Charts)", flush=True)
for m in (range(1, 13) if "de" in MARKETS else ()):
    # From the day before, so the first hours of the year (CET) are covered too.
    start = date(YEAR, m, 1) - timedelta(days=1 if m == 1 else 0)
    end = date(YEAR + (m == 12), m % 12 + 1, 1)
    for kind in ("load", "solar", "wind_onshore", "wind_offshore"):
        get(f"https://api.energy-charts.info/public_power_forecast?country=de&production_type={kind}"
            f"&forecast_type=day-ahead&start={start}&end={end}", f"de_{kind}_{m:02d}.json", 1, is_json)

print("California: day-ahead load, wind and solar forecasts (CAISO OASIS)", flush=True)
for t, e in (caiso_ranges(30) if "caiso" in MARKETS else ()):
    for query, kind in (("SLD_FCST", "load"), ("SLD_REN_FCST", "ren")):
        if not get(oasis(query, "market_run_id=DAM", t, e), f"caiso_{kind}_{t:%Y%m%d}.zip", 6, is_csv_zip, record=False):
            # CAISO refuses a whole range if any day in it has no data (the wind and solar forecast has
            # none for 2-8 March 2025, for example): ask day by day, and note the days it has none for.
            days = [t + timedelta(days=k) for k in range((e - t).days)]
            missing = [a for a in days if not get(oasis(query, "market_run_id=DAM", a, a + timedelta(days=1)),
                                                  f"caiso_{kind}_{a:%Y%m%d}_day.zip", 6, is_csv_zip, record=False)]
            print(f"  {kind}: no data from CAISO for {len(missing)} days: "
                  f"{', '.join(f'{a:%Y-%m-%d}' for a in missing) or 'none'}", flush=True)

print("Texas: ERCOT's day-ahead demand forecast (EIA-930)", flush=True)
for half in (("Jan_Jun", "Jul_Dec") if "ercot" in MARKETS else ()):
    get(f"https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/EIA930_BALANCE_{YEAR}_{half}.csv",
        f"eia930_{half}.csv", 1, is_eia)

print("South Australia: pre-dispatch outlook, every run (AEMO MMSDM archive, about 30-65 MB a month)", flush=True)
for m in (range(1, 13) if "sa" in MARKETS else ()):
    # Archives before August 2024 have an older file name.
    name = (f"PUBLIC_ARCHIVE%23PDPASA_REGIONSOLUTION%23FILE01%23{YEAR}{m:02d}010000.zip" if (YEAR, m) >= (2024, 8)
            else f"PUBLIC_DVD_PDPASA_REGIONSOLUTION_{YEAR}{m:02d}010000.zip")
    get(f"https://nemweb.com.au/Data_Archive/Wholesale_Electricity/MMSDM/{YEAR}/MMSDM_{YEAR}_{m:02d}/"
        f"MMSDM_Historical_Data_SQLLoader/DATA/{name}", f"sa_pdpasa_{m:02d}.zip", 1, is_zip)

print(f"Done: {stats['new']} downloaded, {stats['kept']} already there, {len(stats['failed'])} failed", flush=True)
sys.exit(1 if stats["failed"] else 0)
