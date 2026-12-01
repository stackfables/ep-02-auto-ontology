# /// script
# requires-python = ">=3.12"
# dependencies = ["psycopg[binary]>=3.2"]
# ///
"""The control: ask the SAME model the SAME question with only the raw table and column names. No ontology.

It lists every table and column of the messy database, sends that plus the question to NVIDIA's hosted
model, runs the SQL it writes (read-only) and prints the number. Repeat it a few times and compare the
spread with the answers Auto Ontology gave. benchmark.py uses these helpers for its `raw` approach.

    NVIDIA_API_KEY=nvapi-... PGPASSWORD=... uv run ask_without_ontology.py "How many wholesale customers do we have?" --expect 132 --runs 5

Connection settings come from the usual PG* variables (PGHOST, PGPORT, PGUSER, PGPASSWORD, PGDATABASE);
the database defaults to legacy_sales, the one make_legacy_db.py creates.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import psycopg

MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
ENDPOINT = "https://integrate.api.nvidia.com/v1/chat/completions"
SYSTEM = ("You write PostgreSQL. Reply with exactly one SELECT query and nothing else. "
          "If the tables cannot answer the question, reply with exactly: CANNOT ANSWER")


def connect() -> psycopg.Connection:
    return psycopg.connect(
        host=os.environ.get("PGHOST", "127.0.0.1"), port=os.environ.get("PGPORT", "5432"),
        user=os.environ.get("PGUSER", "postgres"), password=os.environ["PGPASSWORD"],
        dbname=os.environ.get("PGDATABASE", "legacy_sales"), autocommit=True,
        options="-c default_transaction_read_only=on -c statement_timeout=30000")


def raw_schema(conn: psycopg.Connection, samples: int = 0) -> str:
    """One line per table: schema.table(column type, ...). This is all the model gets to know about the data.

    With `samples` > 0 each column also shows that many example values ("e.g. 'W', 'R'"), what a careful engineer
    would paste into the prompt."""
    rows = conn.execute(
        "select table_schema, table_name, column_name, data_type from information_schema.columns "
        "where table_schema not in ('pg_catalog', 'information_schema') order by 1, 2, ordinal_position").fetchall()
    tables: dict[str, list[str]] = {}
    examples: dict[str, list] = {}
    for schema, table, column, kind in rows:
        name = f"{schema}.{table}"
        if samples and name not in examples:
            examples[name] = conn.execute(f'select * from "{schema}"."{table}" order by random() limit {samples}').fetchall()
        shown = f"{column} {kind}"
        if samples:
            index = len(tables.get(name, []))
            values = ", ".join(repr(row[index]) for row in examples[name] if row[index] is not None)
            shown += f" (e.g. {values})" if values else ""
        tables.setdefault(name, []).append(shown)
    return "\n".join(f"{name}({', '.join(columns)})" for name, columns in tables.items())


def ask_model(schema: str, question: str, key: str) -> str | None:
    body = {"model": MODEL, "temperature": 0, "max_tokens": 8192,
            "messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": f"Tables:\n{schema}\n\nQuestion: {question}"}]}
    request = urllib.request.Request(ENDPOINT, data=json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            return json.load(response)["choices"][0]["message"].get("content")
    except (urllib.error.URLError, TimeoutError, KeyError, ValueError):
        return None


def extract_sql(text: str | None) -> str | None:
    if not text or "CANNOT ANSWER" in text.upper():
        return None
    fenced = re.search(r"```(?:sql)?\s*(.*?)```", text, re.S | re.I)
    sql = (fenced.group(1) if fenced else text).strip().rstrip(";")
    return sql if re.match(r"(?is)\s*(select|with)\b", sql) else None


def run(conn: psycopg.Connection, sql: str) -> Decimal | str:
    try:
        rows = conn.execute(sql).fetchall()
    except psycopg.Error as error:
        return f"SQL error: {str(error).splitlines()[0][:70]}"
    if len(rows) == 1 and len(rows[0]) == 1 and isinstance(rows[0][0], (int, float, Decimal)):
        return Decimal(str(rows[0][0]))
    return f"{len(rows)} row(s), not a single number"


def label(value: Decimal | str, expected: Decimal | None, unanswerable: bool = False) -> str:
    if value == "declined":
        return "said it cannot answer"
    if unanswerable and isinstance(value, Decimal):
        return "gave a number the data cannot support"
    if isinstance(value, Decimal):
        if expected is None:
            return "a number"
        return "right" if abs(value - expected) < Decimal("0.005") else "a different number"
    return "no usable answer"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("question")
    parser.add_argument("--expect", type=Decimal, help="the true answer, if you know it (for example 132)")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--parallel", type=int, default=3, help="model calls in flight at once")
    parser.add_argument("--show-sql", action="store_true")
    parser.add_argument("--unanswerable", action="store_true",
                        help="the data cannot answer this question: any number is made up, declining is right")
    args = parser.parse_args()
    expected = args.expect
    key = os.environ["NVIDIA_API_KEY"]
    conn = connect()
    schema = raw_schema(conn)
    print(f"{schema.count(chr(10)) + 1} tables, {len(schema):,} characters of raw schema, no descriptions, no ontology.")
    print(f"Asking the same model {args.runs} times: {args.question}\n")
    started = time.time()
    with ThreadPoolExecutor(args.parallel) as pool:
        replies = list(pool.map(lambda _: ask_model(schema, args.question, key), range(args.runs)))
    tally: dict[str, int] = {}
    for number, reply in enumerate(replies, 1):
        sql = extract_sql(reply)
        declined = bool(reply) and "CANNOT ANSWER" in reply.upper()
        value = "declined" if declined else (run(conn, sql) if sql else "no usable answer")
        name = label(value, expected, args.unanswerable)
        tally[name] = tally.get(name, 0) + 1
        shown = f"{value:,.2f}" if isinstance(value, Decimal) else str(value)[:44]
        print(f"run {number:2}: {shown:>14}   {name}")
        if args.show_sql and sql:
            print("          " + " ".join(sql.split())[:400])
    print(f"\nSummary after {time.time() - started:.0f}s:")
    for name, count in sorted(tally.items(), key=lambda item: -item[1]):
        print(f"  {count:2} x {name}")


if __name__ == "__main__":
    main()
