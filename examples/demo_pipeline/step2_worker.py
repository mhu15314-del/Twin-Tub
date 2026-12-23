#!/usr/bin/env python3
"""Demo Stage 2: count primes in a single shard (run in parallel)."""
import json
import math
import sys
from pathlib import Path


def is_prime(n: int) -> bool:
    if n < 2:
        return False
    if n == 2:
        return True
    if n % 2 == 0:
        return False
    limit = int(math.isqrt(n))
    for d in range(3, limit + 1, 2):
        if n % d == 0:
            return False
    return True


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("Usage: step2_worker.py <shard_id>")
    shard_id = int(sys.argv[1])
    work_dir = Path("work/demo_run")
    shards = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))
    shard = next(s for s in shards if s["id"] == shard_id)

    primes = [n for n in range(shard["start"], shard["end"] + 1) if is_prime(n)]
    result = {
        "shard_id": shard_id,
        "range": [shard["start"], shard["end"]],
        "count": len(primes),
        "largest": primes[-1] if primes else None,
    }
    out_file = work_dir / f"shard_{shard_id}.json"
    out_file.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Shard {shard_id} [{shard['start']}..{shard['end']}]: {len(primes)} primes (max={result['largest']})")


if __name__ == "__main__":
    main()
