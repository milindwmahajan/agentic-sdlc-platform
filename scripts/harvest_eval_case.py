"""CLI for harvesting failing production runs into scrubbed draft eval fixtures."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from sdlc_platform.evals.harvester import harvest_from_langsmith, harvest_from_records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Harvest scrubbed failure cases for offline eval review")
    parser.add_argument("--from-json", default="", help="Optional synthetic/exported trace records JSON file")
    parser.add_argument("--project", default=None, help="LangSmith project name when querying live traces")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--out-dir", default="evals/harvested")
    args = parser.parse_args(argv)

    out_dir = Path(args.out_dir)
    if args.from_json:
        records = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        harvested = harvest_from_records(records, out_dir=out_dir)
    else:
        harvested = harvest_from_langsmith(project=args.project, limit=args.limit, out_dir=out_dir)

    print(f"Harvested {len(harvested)} sanitized draft eval case(s) into {out_dir}")
    for item in harvested:
        print(f"- {item['id']} ({item['suite']} · {item['trigger']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
