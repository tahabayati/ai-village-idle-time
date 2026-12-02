import csv
import gzip
import json
import time
from pathlib import Path

from huggingface_hub import hf_hub_download

REPO = "aidigestorg/ai-village"
OUT = Path(__file__).parent / "data" / "hf"
FILES = ["CHANGELOG.md", "SCHEMA.md", "example.py", "main-village/agents.jsonl.gz"]


def main():
    for name in FILES:
        path = OUT / name
        if not path.exists():
            time.sleep(2)
            hf_hub_download(REPO, name, repo_type="dataset", local_dir=OUT)
        print(f"{name}  {path.stat().st_size} bytes")
    compare_agents()


def compare_agents():
    with gzip.open(OUT / "main-village" / "agents.jsonl.gz", "rt") as f:
        hf = {r["id"]: (r["name"], r["model_string"]) for r in map(json.loads, f)}
    with (OUT.parents[1] / "agents.csv").open(newline="") as f:
        ours = {r["id"]: (r["name"], r["model"]) for r in csv.DictReader(f)}
    print(f"hf agents: {len(hf)}  agents.csv: {len(ours)}")
    for label, a, b in [("only in hf", hf, ours), ("only in agents.csv", ours, hf)]:
        print(f"{label}: {len(a.keys() - b.keys())}")
        for i in a.keys() - b.keys():
            print("  " + "  ".join(a[i]))
    differ = [i for i in hf.keys() & ours.keys() if hf[i] != ours[i]]
    print(f"same id, different name or model: {len(differ)}")
    for i in differ:
        print(f"  hf {'  '.join(hf[i])} | csv {'  '.join(ours[i])}")


if __name__ == "__main__":
    main()
