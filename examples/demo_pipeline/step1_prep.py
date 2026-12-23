#!/usr/bin/env python3
"""Demo Stage 1: prepare three range shards for parallel prime counting."""
import json
from pathlib import Path


def main() -> None:
    out_dir = Path("work/demo_run")
    out_dir.mkdir(parents=True, exist_ok=True)
    shards = [
        {"id": 1, "start": 2, "end": 50000},
        {"id": 2, "start": 50001, "end": 100000},
        {"id": 3, "start": 100001, "end": 150000},
    ]
    manifest = out_dir / "manifest.json"
    manifest.write_text(json.dumps(shards, indent=2), encoding="utf-8")
    print(f"Prepared {len(shards)} shards in {manifest}")


if __name__ == "__main__":
    main()
