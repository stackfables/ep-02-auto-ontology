# /// script
# requires-python = ">=3.12"
# dependencies = ["psycopg[binary]>=3.2"]
# ///
"""Six hard business questions about the messy database, each asked up to three ways, judged the same way.

  raw          the model sees only the table and column names (no ontology)
  raw-samples  the same, plus three example values per column
  ontology     the question goes to Auto Ontology's chat API (same model, plus the ontology)

Every approach hands back SQL. This script runs that SQL itself (read-only) and compares the result with the
true answer, which was computed once by hand from the data. Nothing is judged by how confident the text sounds.

    NVIDIA_API_KEY=nvapi-... PGPASSWORD=... \\
    AUTO_ONTOLOGY_API_TOKEN=... uv run benchmark.py --suite legacy --runs 3
    (or --session session.json, a saved browser session, instead of a token)
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import psycopg

from ask_without_ontology import ask_model, connect, extract_sql, raw_schema

API_URL = os.environ.get("AUTO_ONTOLOGY_URL", "http://localhost:3000")


@dataclass
class Question:
    key: str
    skill: str
    text: str
    numbers: list[tuple[float, float]] = field(default_factory=list)   # (value, tolerance), any cell of the first row
    names: list[str] = field(default_factory=list)                     # substrings, any cell of the first row
    answer: str = ""


QUESTIONS = [  # for the database make_legacy_db.py creates; the answers were computed by hand from its data
    Question("w-customers", "a code (customer type)", "How many wholesale customers do we have?",
             numbers=[(132, 0.5)], answer="132"),
    Question("cancelled", "a code (order status)", "How many orders were cancelled in 2023?",
             numbers=[(583, 0.5)], answer="583"),
    Question("returns", "cents and a line type", "What was the total value of returned goods in 2023, in dollars?",
             numbers=[(229835.37, 1.0)], answer="$229,835.37"),
    Question("region", "joins through a lookup", "Which region had the most delivered orders in 2023?",
             names=["south"], answer="South"),
    Question("sales-usd", "currency, cents, status", "What were total sales in 2023 in US dollars, counting only shipped or delivered orders and excluding returns?",
             numbers=[(7319085.21, 5.0)], answer="$7,319,085.21"),
    Question("billed", "billing vs ordering customer", "Which customer was billed for the most orders in 2023, not counting cancelled orders?",
             names=["juniper outfitters 75"], answer="Juniper Outfitters 75"),
]


def judge(conn: psycopg.Connection, sql: str | None, q: Question) -> str:
    """right / wrong answer / SQL error / no answer, by running the SQL and comparing with the truth."""
    if not sql:
        return "no answer"
    try:
        rows = conn.execute(sql).fetchall()
    except psycopg.Error:
        return "SQL error"
    if not rows:
        return "wrong answer"
    for cell in rows[0]:
        if isinstance(cell, (int, float, Decimal)) and any(abs(float(cell) - v) <= tol for v, tol in q.numbers):
            return "right"
        if isinstance(cell, str) and any(name in cell.lower() for name in q.names):
            return "right"
    return "wrong answer"


def ontology_sql(question: str, token: str | None, cookie: str | None) -> str | None:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["x-api-key"] = token
    if cookie:
        headers["Cookie"] = cookie
    request = urllib.request.Request(f"{API_URL}/api/chat/completions", data=json.dumps({"question": question}).encode(),
                                     headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=900) as response:
            for raw in response:
                line = raw.decode().strip()
                if not line.startswith("data:") or line.endswith("[DONE]"):
                    continue
                event = json.loads(line.removeprefix("data:").strip())
                if event.get("type") == "result":
                    return (event.get("answer") or {}).get("sql_code") or None
    except (urllib.error.URLError, TimeoutError, ValueError):
        return None
    return None


def cookie_from_session(path: str) -> str:
    state = json.loads(Path(path).read_text())
    return "; ".join(f"{c['name']}={c['value']}" for c in state["cookies"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=int, default=3, help="how many times each question is asked, per approach")
    parser.add_argument("--only", help="comma-separated question keys")
    parser.add_argument("--approach", choices=["all", "both", "raw", "raw-samples", "ontology"], default="all",
                        help="raw = names only; raw-samples = names plus 3 example values per column; both = raw and ontology")
    parser.add_argument("--suite", choices=["legacy"], default="legacy", help="the question set (one for now: the messy legacy_sales database)")
    parser.add_argument("--raw-parallel", type=int, default=3)
    parser.add_argument("--ontology-parallel", type=int, default=2)
    parser.add_argument("--session", help="a saved browser session (Playwright storage_state JSON) instead of a token")
    parser.add_argument("--out", help="write every run (question, approach, outcome, sql) to this JSON file")
    args = parser.parse_args()
    questions = [q for q in QUESTIONS if not args.only or q.key in args.only.split(",")]
    key = os.environ["NVIDIA_API_KEY"]
    token = os.environ.get("AUTO_ONTOLOGY_API_TOKEN")
    cookie = cookie_from_session(args.session) if args.session else None
    conn = connect()
    schema = raw_schema(conn)
    schema_samples = raw_schema(conn, samples=3)
    jobs = [(q, n) for q in questions for n in range(args.runs)]
    results: list[dict] = []

    def record(approach: str, q: Question, sql: str | None, seconds: float) -> None:
        outcome = judge(conn, sql, q)
        results.append({"approach": approach, "question": q.key, "outcome": outcome, "seconds": round(seconds), "sql": sql})
        print(f"  {approach:8} {q.key:13} {outcome:13} {seconds:5.0f}s", flush=True)

    def raw_job(job, text=None):
        q, _ = job
        start = time.time()
        reply = ask_model(text or schema, q.text, key)
        return q, extract_sql(reply), time.time() - start

    def raw_samples_job(job):
        return raw_job(job, schema_samples)

    def ontology_job(job):
        q, _ = job
        start = time.time()
        return q, ontology_sql(q.text, token, cookie), time.time() - start

    for approach, work, parallel in (("raw", raw_job, args.raw_parallel), ("raw-samples", raw_samples_job, args.raw_parallel),
                                     ("ontology", ontology_job, args.ontology_parallel)):
        wanted = {"all": ("raw", "raw-samples", "ontology"), "both": ("raw", "ontology")}.get(args.approach, (args.approach,))
        if approach not in wanted:
            continue
        print(f"\n{approach}: {len(jobs)} runs", flush=True)
        with ThreadPoolExecutor(parallel) as pool:
            for q, sql, seconds in pool.map(work, jobs):
                record(approach, q, sql, seconds)

    arms = [a for a in ("raw", "raw-samples", "ontology") if any(r["approach"] == a for r in results)]
    print("\nRight answers out of", args.runs, "runs each:")
    print(f"  {'question':26}  {'truth':20}" + "".join(f" {a:>12}" for a in arms))
    totals = {a: 0 for a in arms}
    for q in questions:
        cells = []
        for approach in arms:
            mine = [r for r in results if r["approach"] == approach and r["question"] == q.key]
            right = sum(r["outcome"] == "right" for r in mine)
            totals[approach] += right
            cells.append(f"{right}/{len(mine)}")
        print(f"  {q.skill:26}  {q.answer:20}" + "".join(f" {c:>12}" for c in cells))
    print(f"  {'TOTAL':26}  {'':20}" + "".join(f" {totals[a]:>12}" for a in arms))
    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
