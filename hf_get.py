import csv
import gzip
import json
import sys
import time
from pathlib import Path

from huggingface_hub import get_hf_file_metadata, hf_hub_download, hf_hub_url

REPO = "aidigestorg/ai-village"
REVISION = "fbeb141ec00fad921e4cdd534e76513ca1759897"
OUT = Path(__file__).parent / "data" / "hf"
FILES = ["CHANGELOG.md", "SCHEMA.md", "example.py", "main-village/agents.jsonl.gz",
         "main-village/agent_goals.jsonl.gz"]
MAX_BYTES = 50 * 1024 * 1024


def main():
    for name in FILES:
        path = OUT / name
        if not path.exists():
            time.sleep(2)
            size = get_hf_file_metadata(hf_hub_url(REPO, name, repo_type="dataset", revision=REVISION)).size
            print(f"{name}  {size} bytes on the hub")
            if size > MAX_BYTES:
                sys.exit(f"{name} is over {MAX_BYTES} bytes, not downloading")
            time.sleep(2)
            hf_hub_download(REPO, name, repo_type="dataset", revision=REVISION, local_dir=OUT)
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
