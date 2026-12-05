import csv
import json
import random
import sys
from pathlib import Path

from fetch import SEED, fetch_sessions, get, turns_path
from probe import API

ROOT = Path(__file__).parent
OUT = ROOT / "replacements.csv"
FIELDS = ["date", "agent_id", "agent_name", "dropped_session_id", "reason", "replacement_session_id"]
DATE = "2026-12-01"
AGENT = "GPT-6.1 Sol"


def n_turns(session):
    return len(json.loads(turns_path(session).read_bytes())["turns"])


def fetch_turns(session_id):
    session = {"id": session_id}
    get(f"{API}/computer-use-sessions/{session_id}/turns", turns_path(session), f"turns {session_id}")


def main():
    if OUT.exists():
        with OUT.open(newline="") as f:
            logged = [r["replacement_session_id"] for r in csv.DictReader(f)]
        for session_id in logged:
            fetch_turns(session_id)
        print(f"replacements.csv exists, kept it, turns cached for {len(logged)} replacement")
        return
    with (ROOT / "agents.csv").open(newline="") as f:
        [agent_id] = [r["id"] for r in csv.DictReader(f) if r["name"] == AGENT]
    pool = [s for s in fetch_sessions(DATE) if s["agentId"] == agent_id]
    pool.sort(key=lambda s: (s["createdAt"], s["id"]))
    [dropped] = [s for s in pool if turns_path(s).exists() and n_turns(s) == 0]
    pool.remove(dropped)
    new = pool[int(random.Random(SEED).random() * len(pool))]
    fetch_turns(new["id"])
    if n_turns(new) == 0:
        sys.exit(f"replacement {new['id']} is also empty, nothing logged")
    with OUT.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(FIELDS)
        w.writerow([DATE, agent_id, AGENT, dropped["id"], "0 turns", new["id"]])
    print(f"picked 1 of {len(pool)}: {dropped['id']} -> {new['id']}  {n_turns(new)} turns")


if __name__ == "__main__":
    main()
