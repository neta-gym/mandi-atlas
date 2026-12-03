"""India Data Portal (ISB) - APMC arrivals and prices, "New Source" (Agmarknet), ODC-BY licence.

Portal : https://indiadataportal.com  ·  dataset "agriculture-marketing"
Covers : daily, market x commodity x variety arrivals (tonnes) and min/max/modal prices (Rs/quintal),
         with market coordinates. On 3 Dec 2026 it held 27 Oct 2025 – 31 May 2026, so it extends the
         CEDA history (which stops at Oct 2025) and is a second, independent route to Agmarknet data.
Notes  : Agmarknet repeats the commodity's arrival on every variety row, so arrivals are taken as the
         max per market-day, never summed across varieties.
Writes : site/data/idp/<slug>.json  {national_monthly, national_daily, azadpur_daily, azadpur_monthly}
Usage  : python3 pipeline/fetch_idp.py [--only onion,tomato]
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import DATA_DIR, UA, write_json  # noqa: E402

# Two hosts carry the same dataset under different resource ids; use whichever answers.
HOSTS = [("https://ckan.indiadataportal.com/api/3/action/", "13f9964a-9398-4d49-a7b8-2f57c2396c48"),
         ("https://ckandev.indiadataportal.com/api/3/action/", "078fd1ea-dab6-4aca-aed9-3a4b8b2c761d")]
API, RESOURCE = HOSTS[0]


def pick_host():
    global API, RESOURCE
    for api, res in HOSTS:
        try:
            urllib.request.urlopen(urllib.request.Request(api + "status_show", headers={"User-Agent": UA}), timeout=20)
            API, RESOURCE = api, res
            print("using", api)
            return True
        except Exception as e:
            print("host down", api, e)
    return False
NAMES = {
    "onion": ["Onion"], "tomato": ["Tomato"], "potato": ["Potato"], "brinjal": ["Brinjal"],
    "cauliflower": ["Cauliflower"], "green-chilli": ["Green Chilli"], "banana": ["Banana"],
    "mango": ["Mango"], "apple": ["Apple"], "grapes": ["Grapes"], "garlic": ["Garlic"],
    "ginger": ["Ginger(Green)"], "cabbage": ["Cabbage"], "okra": ["Bhindi(Ladies Finger)"],
    "green-peas": ["Peas Wet", "Pea Pod/Pea Cod/हरी मटर"], "capsicum": ["Capsicum"],
    "pomegranate": ["Pomegranate"], "orange": ["Orange", "Kinnow"], "papaya": ["Papaya"], "guava": ["Guava"],
}
AZADPUR = "Azadpur Apmc"


def sql(q):
    url = API + "datastore_search_sql?" + urllib.parse.urlencode({"sql": q})
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(3):
        try:
            time.sleep(1)
            with urllib.request.urlopen(req, timeout=240) as r:
                d = json.loads(r.read().decode())
            if not d.get("success"):
                raise RuntimeError(str(d.get("error"))[:300])
            return d["result"]["records"]
        except Exception as e:
            if attempt == 2:
                raise
            print("   retry", e)
            time.sleep(5 * (attempt + 1))


def per_market_day(names, extra=""):
    inlist = ", ".join("'" + n.replace("'", "''") + "'" for n in names)
    # one row per market per day: arrivals = max across variety rows, price = mean of variety modals
    return (f'SELECT date AS d, market_center_code AS mk, max(arrival_quantity) AS arr, avg(modal_price) AS modal, '
            f'min(min_price) AS pmin, max(max_price) AS pmax FROM "{RESOURCE}" '
            f"WHERE commodity_name IN ({inlist}) AND modal_price > 0 {extra} GROUP BY 1, 2")


def r1(x):
    return None if x is None else round(float(x), 1)


def fetch(slug):
    names = NAMES[slug]
    base = per_market_day(names)
    nm = sql(f"SELECT to_char(d,'YYYY-MM') AS t, avg(modal) AS modal, avg(pmin) AS pmin, avg(pmax) AS pmax, "
             f"sum(arr) AS qty, count(*) AS n FROM ({base}) x GROUP BY 1 ORDER BY 1")
    nd = sql(f"SELECT to_char(d,'YYYY-MM-DD') AS t, avg(modal) AS modal, sum(arr) AS qty, count(*) AS n "
             f"FROM ({base}) x GROUP BY 1 ORDER BY 1")
    az_base = per_market_day(names, " AND market_center_name = '" + AZADPUR + "'")
    az = sql(f"SELECT to_char(d,'YYYY-MM-DD') AS t, max(arr) AS qty, avg(modal) AS modal, min(pmin) AS pmin, max(pmax) AS pmax "
             f"FROM ({az_base}) x GROUP BY 1 ORDER BY 1")
    azm = {}
    for r in az:
        m = azm.setdefault(r["t"][:7], {"t": r["t"][:7], "qty": 0.0, "p": [], "days": 0})
        m["qty"] += r["qty"] or 0
        m["days"] += 1
        if r["modal"]:
            m["p"].append(float(r["modal"]))
    return {
        "source": "India Data Portal (ISB), APMC Arrivals And Prices – New Source (Agmarknet). Licence ODC-BY.",
        "names": names, "fetched": dt.datetime.utcnow().strftime("%Y-%m-%d"),
        "units": {"price": "Rs/quintal", "qty": "tonnes"},
        "national_monthly": [{"t": r["t"], "modal": r1(r["modal"]), "min": r1(r["pmin"]), "max": r1(r["pmax"]),
                              "qty": r1(r["qty"]), "markets_days": int(r["n"])} for r in nm],
        "national_daily": [{"t": r["t"], "modal": r1(r["modal"]), "qty": r1(r["qty"]), "n": int(r["n"])} for r in nd],
        "azadpur_daily": [{"t": r["t"], "qty": r1(r["qty"]), "modal": r1(r["modal"]), "min": r1(r["pmin"]), "max": r1(r["pmax"])} for r in az],
        "azadpur_monthly": [{"t": m["t"], "qty": round(m["qty"], 1), "days": m["days"],
                             "modal": round(sum(m["p"]) / len(m["p"]), 1) if m["p"] else None} for m in sorted(azm.values(), key=lambda x: x["t"])],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    status = {}
    if not pick_host():
        print("India Data Portal unreachable; keeping existing files")
        return
    for slug in [s for s in a.only.split(",") if s] or list(NAMES):
        time.sleep(3)  # be gentle: aggregate queries are heavy on their side
        try:
            out = fetch(slug)
        except Exception as e:
            print(f"{slug}: failed {e}")
            status[slug] = "failed"
            continue
        write_json(os.path.join(DATA_DIR, "idp", f"{slug}.json"), out)
        nm, az = out["national_monthly"], out["azadpur_daily"]
        print(f"{slug:13s} national {nm[0]['t'] if nm else '-'}..{nm[-1]['t'] if nm else '-'} ({len(nm)} m), "
              f"azadpur days {len(az)} last {az[-1]['t'] if az else '-'}")
        status[slug] = nm[-1]["t"] if nm else "empty"
    print(status)


if __name__ == "__main__":
    main()
