"""Start uvicorn for real, call /health /ask /eval /history over HTTP, then stop it.

This is a smoke test only: it uses the offline rule provider and never calls an
external network.  The uvicorn child process is always terminated.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence"
SMOKE_DIR = ROOT / ".smoke_tmp"
UVICORN_LOG = EVIDENCE / "uvicorn_smoke.log"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _port_is_closed(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        return sock.connect_ex(("127.0.0.1", port)) != 0


def main() -> int:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(SMOKE_DIR, ignore_errors=True)
    SMOKE_DIR.mkdir(parents=True, exist_ok=True)
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"

    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    # The smoke test is deliberately offline-only and explicitly labelled.
    for name in ("T2S_LLM_BASE_URL", "T2S_LLM_API_KEY", "T2S_LLM_MODEL"):
        env.pop(name, None)
    env["T2S_PROVIDER"] = "auto"
    env["T2S_HISTORY_DB"] = str(SMOKE_DIR / "history.db")
    env["T2S_EVIDENCE_DIR"] = str(EVIDENCE)

    command = [
        sys.executable, "-m", "uvicorn", "app.main:app",
        "--host", "127.0.0.1", "--port", str(port),
    ]
    started_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    process: subprocess.Popen | None = None
    result: dict = {
        "started_at": started_at,
        "base_url": base_url,
        "command": " ".join(command),
        "python": sys.executable,
        "checks": [],
        "process_terminated": False,
        "port_closed_after_shutdown": False,
    }
    exit_code = 1
    try:
        with open(UVICORN_LOG, "w", encoding="utf-8") as log_handle:
            process = subprocess.Popen(
                command, cwd=str(ROOT), env=env, stdout=log_handle, stderr=subprocess.STDOUT
            )
            deadline = time.time() + 25
            ready = False
            with httpx.Client(base_url=base_url, timeout=15.0) as client:
                while time.time() < deadline:
                    if process.poll() is not None:
                        break
                    try:
                        response = client.get("/health")
                        if response.status_code == 200:
                            ready = True
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.25)
                if not ready:
                    raise RuntimeError("uvicorn did not become ready within 25 seconds")

                home = client.get("/")
                result["checks"].append(
                    {
                        "method": "GET",
                        "path": "/",
                        "status_code": home.status_code,
                        "content_type": home.headers.get("content-type"),
                        "bytes": len(home.content),
                        "contains_title": "Campus Insight" in home.text,
                    }
                )
                health = client.get("/health")
                health_json = health.json()
                result["checks"].append(
                    {
                        "method": "GET",
                        "path": "/health",
                        "status_code": health.status_code,
                        "service_status": health_json.get("status"),
                        "default_provider": health_json.get("providers", {}).get("default"),
                        "llm_configured": health_json.get("providers", {})
                        .get("openai_compatible", {})
                        .get("available"),
                        "table_counts": health_json.get("db", {}).get("table_counts"),
                    }
                )

                question = "2025年9月至12月，每个品类每个月的销售额分别是多少？并计算每个品类当月销售额比上个月的变化量（本月减上月），按品类和月份排列。"
                ask = client.post(
                    "/ask", json={"question": question, "provider": "offline_rules"}
                )
                ask_json = ask.json()
                ask_result = ask_json.get("result") or {}
                result["checks"].append(
                    {
                        "method": "POST",
                        "path": "/ask",
                        "status_code": ask.status_code,
                        "question": question,
                        "status": ask_json.get("status"),
                        "provider": ask_json.get("provider"),
                        "attempts": ask_json.get("attempts"),
                        "sql": ask_json.get("sql"),
                        "row_count": ask_result.get("row_count"),
                        "columns": ask_result.get("columns"),
                        "summary": ask_json.get("summary"),
                        "trace": ask_json.get("trace"),
                        "history_id": ask_json.get("history_id"),
                    }
                )

                eval_get = client.get("/eval")
                eval_get_json = eval_get.json()
                result["checks"].append(
                    {
                        "method": "GET",
                        "path": "/eval",
                        "status_code": eval_get.status_code,
                        "available": eval_get_json.get("available"),
                        "report_path": eval_get_json.get("report_path"),
                        "generated_at": (eval_get_json.get("report") or {}).get("generated_at"),
                    }
                )

                eval_post = client.post(
                    "/eval", json={"provider": "offline_rules", "repetitions": 1}
                )
                eval_post_json = eval_post.json()
                eval_report = eval_post_json.get("report") or {}
                result["checks"].append(
                    {
                        "method": "POST",
                        "path": "/eval",
                        "status_code": eval_post.status_code,
                        "persisted": eval_post_json.get("persisted"),
                        "question_count": (eval_report.get("benchmark") or {}).get("question_count"),
                        "agent_execution_accuracy_pct": (
                            (eval_report.get("methods") or {}).get("agent_loop") or {}
                        ).get("metrics", {}).get("execution_accuracy_pct"),
                        "safety_blocked": (
                            (eval_report.get("safety") or {}).get("dangerous_cases_blocked")
                        ),
                        "safety_total": (
                            (eval_report.get("safety") or {}).get("dangerous_cases_total")
                        ),
                    }
                )

                history = client.get("/history?limit=5")
                history_json = history.json()
                result["checks"].append(
                    {
                        "method": "GET",
                        "path": "/history?limit=5",
                        "status_code": history.status_code,
                        "total": history_json.get("total"),
                        "first_question": (history_json.get("items") or [{}])[0].get("question"),
                    }
                )
                exit_code = 0
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if process is not None:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            result["process_terminated"] = process.poll() is not None
            result["process_exit_code"] = process.returncode
        # Wait briefly for the listening socket to be released and verify.
        closed = False
        for _ in range(20):
            if _port_is_closed(port):
                closed = True
                break
            time.sleep(0.15)
        result["port_closed_after_shutdown"] = closed
        result["finished_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        (EVIDENCE / "api_smoke.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        shutil.rmtree(SMOKE_DIR, ignore_errors=True)

    print(json.dumps({k: result[k] for k in ("base_url", "process_terminated", "port_closed_after_shutdown")}, ensure_ascii=False))
    for check in result["checks"]:
        print(f"{check['method']} {check['path']} -> HTTP {check['status_code']}")
    if "error" in result:
        print("ERROR:", result["error"], file=sys.stderr)
        return 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
