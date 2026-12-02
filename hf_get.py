import time
from pathlib import Path

from huggingface_hub import hf_hub_download

REPO = "aidigestorg/ai-village"
OUT = Path(__file__).parent / "data" / "hf"
FILES = ["CHANGELOG.md", "SCHEMA.md", "example.py", "agents.jsonl.gz"]


def main():
    for name in FILES:
        path = OUT / name
        if not path.exists():
            time.sleep(2)
            hf_hub_download(REPO, name, repo_type="dataset", local_dir=OUT)
        print(f"{name}  {path.stat().st_size} bytes")


if __name__ == "__main__":
    main()
