import json
import time
import urllib.request
from datetime import date
from pathlib import Path

API = "https://theaidigest.org/village/api"
VILLAGE = "00ebc425-074c-466f-ab2d-5aa2efa445aa"
RAW = Path(__file__).parent / "data" / "raw"


def fetch(url, path):
    if not path.exists():
        time.sleep(2)
        req = urllib.request.Request(url, headers={"User-Agent": "busywork-pilot-probe"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read()
        json.loads(body)  # don't cache an error page, it would never be refetched
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    return json.loads(path.read_bytes())


def overview_path():
    # reuse any earlier snapshot, whatever day it was taken
    cached = sorted(RAW.glob("overview-*.json"))
    return cached[-1] if cached else RAW / f"overview-{date.today().isoformat()}.json"


def main():
    path = overview_path()
    agents = fetch(f"{API}/overview", path)["agents"]
    dates = fetch(f"{API}/villages/{VILLAGE}/active-dates", RAW / "active-dates.json")["dates"]

    print(f"snapshot: {path.name}")
    for a in agents:
        print(f"{a['id']}  {a['name']}  {a['model']}")
    left = sum("leftDate" in a for a in agents)
    print(f"agents: {len(agents)}  with leftDate: {left}  without: {len(agents) - left}")
    if not left:
        print("looks like current agents only")
    else:
        print("includes departed agents, not current-only")
    print(f"first: {min(dates)}  last: {max(dates)}  days: {len(dates)}")
    if len(set(dates)) != len(dates):
        print(f"warning: {len(dates) - len(set(dates))} duplicate dates")


if __name__ == "__main__":
    main()
