"""Ask one question from the command line without starting a web server."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent import Text2SQLAgent  # noqa: E402
from app.config import Settings  # noqa: E402
from app.errors import Text2SQLError  # noqa: E402
from app.executor import ReadOnlyExecutor  # noqa: E402
from app.providers import build_provider  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ask the local Text-to-SQL agent one question.")
    parser.add_argument("question", nargs="+", help="Chinese question text")
    parser.add_argument("--provider", default="auto", help="auto | offline_rules | openai_compatible")
    parser.add_argument("--json", action="store_true", help="print the full JSON response")
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    try:
        provider = build_provider(args.provider, settings)
        agent = Text2SQLAgent(
            provider,
            ReadOnlyExecutor(
                settings.db_path, max_rows=settings.max_rows, timeout_ms=settings.query_timeout_ms
            ),
            max_retries=settings.max_retries,
            max_question_chars=settings.max_question_chars,
            sql_max_chars=settings.sql_max_chars,
        )
        outcome = agent.ask(" ".join(args.question))
    except Text2SQLError as exc:
        print(f"Request failed: {exc}", file=sys.stderr)
        return 2

    data = outcome.to_dict()
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0 if outcome.ok else 1

    print(f"Provider: {data['provider']['id']} ({data['provider']['kind']}, is_llm={data['provider']['is_llm']})")
    print(f"Status: {data['status']}  attempts={data['attempts']}  elapsed={data['elapsed_ms']} ms")
    if data["sql"]:
        print("\nSQL:\n" + data["sql"])
    print("\nSummary: " + data["summary"])
    print("Explanation: " + data["explanation"])
    if data["result"]:
        print("\nColumns: " + " | ".join(data["result"]["columns"]))
        for row in data["result"]["rows"][:20]:
            print("  " + " | ".join("NULL" if value is None else str(value) for value in row))
        if data["result"]["row_count"] > 20:
            print(f"  ... ({data['result']['row_count']} rows total)")
    print("\nTrace:")
    for entry in data["trace"]:
        print(
            f"  #{entry['attempt']} {entry['status']} {entry['latency_ms']} ms "
            f"template={entry.get('template')}"
        )
        if entry.get("error"):
            print("    error: " + entry["error"])
    return 0 if outcome.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
