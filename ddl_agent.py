# /// script
# requires-python = ">=3.12"
# dependencies = ["psycopg[binary]>=3.2"]
# ///
"""The control, made visible: give an AI model only the table definitions (DDL), ask it a business question,
run the SQL it writes, and print what comes back. No ontology, no descriptions, no examples.

    NVIDIA_API_KEY=nvapi-... PGPASSWORD=... PGDATABASE=legacy_sales uv run ddl_agent.py --ddl
    NVIDIA_API_KEY=nvapi-... PGPASSWORD=... PGDATABASE=legacy_sales uv run ddl_agent.py "How many wholesale customers do we have?" --runs 3

Each run prints the SQL the model wrote and the row it got back. Connection settings come from the usual PG*
variables. The SQL runs read-only.
"""
from __future__ import annotations

import argparse
import os
import textwrap
import time
from concurrent.futures import ThreadPoolExecutor

import psycopg

from ask_without_ontology import ask_model, connect, extract_sql


def ddl(conn: psycopg.Connection) -> str:
    """The schema as plain CREATE TABLE statements, one per table: all the agent is told about the data."""
    rows = conn.execute(
        "select table_name, column_name, data_type from information_schema.columns "
        "where table_schema = 'public' order by table_name, ordinal_position").fetchall()
    tables: dict[str, list[str]] = {}
    for table, column, kind in rows:
        tables.setdefault(table, []).append(f"{column} {kind}")
    return "\n".join(f"create table {name} ({', '.join(columns)});" for name, columns in tables.items())


def show(text: str, indent: str = "  ") -> None:
    print(textwrap.fill(" ".join(text.split()), width=104, initial_indent=indent, subsequent_indent=indent + "  "))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("question", nargs="?")
    parser.add_argument("--ddl", action="store_true", help="print the definitions the agent is given, then stop")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--parallel", type=int, default=3)
    args = parser.parse_args()
    conn = connect()
    schema = ddl(conn)
    if args.ddl or not args.question:
        print(schema)
        return
    key = os.environ["NVIDIA_API_KEY"]
    print(f"Question: {args.question}\n")
    started = time.time()
    with ThreadPoolExecutor(args.parallel) as pool:
        replies = list(pool.map(lambda _: ask_model(schema, args.question, key), range(args.runs)))
    for number, reply in enumerate(replies, 1):
        sql = extract_sql(reply)
        print(f"run {number}:")
        if not sql:
            print("  (no SQL: the model said it cannot answer)" if reply else "  (the model call failed)")
            continue
        show(sql)
        try:
            row = conn.execute(sql).fetchone()
            print(f"  -> {row}")
        except psycopg.Error as error:
            print(f"  -> SQL error: {str(error).splitlines()[0][:80]}")
    print(f"\n{args.runs} run(s) in {time.time() - started:.0f}s")


if __name__ == "__main__":
    main()
