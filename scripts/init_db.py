"""Create (or rebuild) the synthetic campus retail database."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.seed import DEFAULT_SEED, build_database  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Build data/campus_store.db")
    parser.add_argument("--db", default=str(ROOT / "data" / "campus_store.db"))
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    counts = build_database(args.db, seed=args.seed)
    print(f"Built database: {args.db}")
    print(f"Seed: {args.seed}")
    for table, count in counts.items():
        print(f"  {table}: {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
