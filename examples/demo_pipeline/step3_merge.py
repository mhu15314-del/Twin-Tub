#!/usr/bin/env python3
"""Demo Stage 3: merge shard results into a clean summary report."""
import json
from pathlib import Path


def main() -> None:
    work_dir = Path("work/demo_run")
    out_dir = Path("out/demo_run")
    out_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    for p in sorted(work_dir.glob("shard_*.json")):
        rows.append(json.loads(p.read_text(encoding="utf-8")))

    total = sum(r["count"] for r in rows)
    largest = max((r["largest"] for r in rows if r["largest"] is not None), default=None)

    summary = {
        "total_primes": total,
        "largest_prime": largest,
        "shards": rows,
    }
    summary_json = out_dir / "summary.json"
    summary_json.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    lines = [
        "# Demo Prime Pipeline Summary",
        "",
        f"- Total primes in `[2, 150000]`: **{total}**",
        f"- Largest prime found: **{largest}**",
        "",
        "| Shard | Range | Count | Largest |",
        "| --- | --- | ---: | ---: |",
    ]
    for r in rows:
        lines.append(f"| {r['shard_id']} | {r['range'][0]}..{r['range'][1]} | {r['count']} | {r['largest']} |")

    report_md = out_dir / "report.md"
    report_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Merged {len(rows)} shards -> total={total}, largest={largest} ({report_md})")


if __name__ == "__main__":
    main()
