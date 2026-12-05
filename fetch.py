import csv
import random
from collections import Counter
from pathlib import Path

from probe import fetch, API, VILLAGE, RAW

AGENTS = Path(__file__).parent / "agents.csv"
N_DATES = 10
SEED = 42
# the village keeps running, later days would move all ten picks
END = "2026-12-01"


def get(url, path, label):
    cached = path.exists()
    data = fetch(url, path)
    if not cached:
        print(f"{label}  {path.stat().st_size // 1024} KB", flush=True)
    return data


def spread(dates, n):
    return [dates[round(i * (len(dates) - 1) / (n - 1))] for i in range(n)]


def main_dates(dates):
    chosen = spread(sorted(d for d in dates if d <= END), N_DATES)
    manifest = AGENTS.parent / "sample.csv"
    if manifest.exists():
        with manifest.open(newline="") as f:
            logged = sorted({row["date"] for row in csv.DictReader(f)})
        assert chosen == logged, ("dates differ from sample.csv", chosen, logged)
    return chosen


def sample(sessions, rng):
    by_agent = {}
    for s in sessions:
        by_agent.setdefault(str(s["agentId"]), []).append(s)
    # small early rosters get more picks so old models aren't undersampled
    k = 3 if len(by_agent) <= 7 else 1
    picked = []
    for agent in sorted(by_agent):
        pool = sorted(by_agent[agent], key=lambda s: (s["createdAt"], s["id"]))
        for _ in range(min(k, len(pool))):
            # random() is the only call python keeps stable across versions
            picked.append(pool.pop(int(rng.random() * len(pool))))
    return picked


def fetch_sessions(date):
    url = f"{API}/computer-use-sessions?villageId={VILLAGE}&date={date}&detail=none"
    data = get(url, RAW / "sessions" / f"{date}.json", f"sessions {date}")
    assert data["windowDate"] == date, (date, data["windowDate"])
    # no paging seen in the probe, stop if a bigger day has it
    assert set(data) == {"sessions", "fetchedAt", "windowDate"}, sorted(data)
    return data["sessions"]


def turns_path(session):
    return RAW / "turns" / f"{session['id']}.json"


def report(days, picks):
    print("date        agents  sessions  sampled")
    for d, sessions in days.items():
        n = len({s["agentId"] for s in sessions})
        print(f"{d}  {n:6}  {len(sessions):8}  {len(picks[d]):7}")
    print(f"total sampled: {sum(map(len, picks.values()))}")
    with AGENTS.open(newline="") as f:
        known = {row["id"] for row in csv.DictReader(f)}
    unknown = Counter(
        (str(s["agentId"]), d) for d, ss in days.items() for s in ss if s["agentId"] not in known
    )
    print(f"unknown agentIds: {len({a for a, _ in unknown})}")
    for (agent, d), n in sorted(unknown.items()):
        print(f"  {agent}  {d}  {n} sessions")


def main():
    print("estimate: 10 session lists + up to 203 turn fetches = 213 requests, 10-18 min", flush=True)
    dates = fetch(f"{API}/villages/{VILLAGE}/active-dates", RAW / "active-dates.json")["dates"]
    chosen = main_dates(dates)
    print("dates:", " ".join(chosen), flush=True)
    days = {d: fetch_sessions(d) for d in chosen}
    rng = random.Random(SEED)
    picks = {d: sample(days[d], rng) for d in chosen}
    todo = [(d, s) for d in chosen for s in picks[d] if not turns_path(s).exists()]
    print(f"turn fetches needed: {len(todo)}", flush=True)
    for i, (d, s) in enumerate(todo, 1):
        url = f"{API}/computer-use-sessions/{s['id']}/turns"
        get(url, turns_path(s), f"turns {i}/{len(todo)} {d} {s['id']}")
    report(days, picks)


if __name__ == "__main__":
    main()
