import csv
import sys
from pathlib import Path

from probe import fetch, overview_path, API

OUT = Path(__file__).parent / "agents.csv"
FIELDS = ["id", "name", "model", "joinedDate", "leftDate", "family", "generation", "flag"]


def flag(model):
    if model.startswith("tinker://"):
        return "fine-tuned"
    if model.startswith("claude-code::"):
        return "claude-code"
    return ""


def main():
    if OUT.exists():
        sys.exit("agents.csv exists, not overwriting hand-filled columns")
    agents = fetch(f"{API}/overview", overview_path())["agents"]
    with OUT.open("w", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        for a in agents:
            row = {k: a.get(k, "") for k in ["joinedDate", "leftDate"]}
            row |= {"id": a["id"], "name": a["name"], "model": a["model"]}
            w.writerow(row | {"family": "", "generation": "", "flag": flag(a["model"])})
    print(f"wrote {len(agents)} rows")


if __name__ == "__main__":
    main()
