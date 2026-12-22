"""Run the real offline evaluation and archive JSON/Markdown evidence."""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.errors import Text2SQLError  # noqa: E402
from app.evaluation import run_evaluation, write_report  # noqa: E402


def _pct(value: float) -> str:
    return f"{value:.2f}%"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Compare baseline_direct (max_retries=0) with agent_loop on the fixed "
            "self-contained Chinese benchmark and write evidence/ reports."
        )
    )
    parser.add_argument(
        "--provider",
        default="offline_rules",
        choices=["offline_rules", "openai_compatible", "auto"],
        help="offline_rules is the default deterministic, non-LLM provider",
    )
    parser.add_argument("--repetitions", type=int, default=5, help="measured runs per question (1..20)")
    parser.add_argument("--evidence-dir", default=None, help="override evidence output directory")
    parser.add_argument("--no-safety", action="store_true", help="skip safety probes")
    parser.add_argument("--no-warmup", action="store_true", help="skip the discarded warm-up pass")
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    if args.evidence_dir:
        settings = replace(settings, evidence_dir=Path(args.evidence_dir).resolve())

    try:
        report = run_evaluation(
            settings,
            provider_name=args.provider,
            repetitions=args.repetitions,
            include_safety=not args.no_safety,
            warmup=not args.no_warmup,
        )
    except Text2SQLError as exc:
        print(f"Evaluation failed: {exc}", file=sys.stderr)
        return 2

    paths = write_report(report, settings.evidence_dir)
    print(f"Provider: {report['provider']['id']} ({report['provider']['kind']}, is_llm={report['provider']['is_llm']})")
    print(
        f"Benchmark: {report['benchmark']['question_count']} questions, "
        f"label={report['benchmark']['label']}"
    )
    for name in ("baseline_direct", "agent_loop"):
        metrics = report["methods"][name]["metrics"]
        print(
            f"{name}: EA={_pct(metrics['execution_accuracy_pct'])}, "
            f"first_attempt={_pct(metrics['first_attempt_execution_success_rate_pct'])}, "
            f"avg_attempts={metrics['average_attempts']}, "
            f"P50={metrics['p50_latency_ms']} ms, P95={metrics['p95_latency_ms']} ms"
        )
    safety = report.get("safety")
    if safety:
        print(
            f"Safety: blocked={safety['dangerous_cases_blocked']}/{safety['dangerous_cases_total']}, "
            f"executed_unsafe={safety['dangerous_cases_executed_unsafe']}, "
            f"timeout_blocked={safety['timeout_probe']['blocked']}, "
            f"row_limit_enforced={safety['row_limit_probe']['enforced']}, "
            f"db_unchanged={report['db_sha256']['unchanged_after_all_evaluation']}"
        )
    for label, path in paths.items():
        print(f"{label}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
