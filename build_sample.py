import csv
import json
import random
from pathlib import Path

from fetch import N_DATES, SEED, sample, spread, turns_path
from probe import RAW

ROOT = Path(__file__).parent
FIELDS = ["date", "agent_id", "agent_name", "session_id", "n_turns", "replaced"]


def read_csv(name):
    with (ROOT / name).open(newline="") as f:
        return list(csv.DictReader(f))


def load(path):
    # cache only, this script never fetches
    return json.loads(path.read_bytes())


def main():
    names = {r["id"]: r["name"] for r in read_csv("agents.csv")}
    swaps = {r["dropped_session_id"]: r["replacement_session_id"] for r in read_csv("replacements.csv")}
    dates = spread(sorted(load(RAW / "active-dates.json")["dates"]), N_DATES)
    rng = random.Random(SEED)
    rows, used = [], set()
    for d in dates:
        sessions = load(RAW / "sessions" / f"{d}.json")["sessions"]
        by_id = {s["id"]: s for s in sessions}
        for s in sample(sessions, rng):
            replaced = s["id"] in swaps
            if replaced:
                used.add(s["id"])
                s = by_id[swaps[s["id"]]]
            n = len(load(turns_path(s))["turns"])
            rows.append([d, s["agentId"], names[s["agentId"]], s["id"], n, str(replaced).lower()])
    assert used == set(swaps), "a logged swap does not match the sample"
    assert len({r[3] for r in rows}) == len(rows), "duplicate session"
    assert all(r[4] > 0 for r in rows), "empty session left in sample"
    with (ROOT / "sample.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(FIELDS)
        w.writerows(rows)
    print(f"wrote {len(rows)} rows, replaced {len(used)}, turns {sum(r[4] for r in rows)}")


if __name__ == "__main__":
    main()
