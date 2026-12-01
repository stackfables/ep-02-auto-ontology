# /// script
# requires-python = ">=3.12"
# dependencies = ["psycopg[binary]>=3.2"]
# ///
"""Create a deliberately messy, legacy-style sales database to test a text-to-SQL tool against.

It is invented (nothing here comes from a real company) and it breaks the habits that make a schema easy:

  * cryptic abbreviations: `ord_hdr`, `cust_mst`, `cd_tbl`, `ln_amt`
  * one-letter codes whose meaning lives in a lookup table (`sts = 'X'`, `cust_typ = 'W'`)
  * money stored as whole cents, dates stored as integers like 20230314
  * soft deletes (`del_flg = 'Y'`), returns stored as ordinary lines (`ln_typ = 'R'`)
  * three currencies with their rates in another table
  * a billing customer that can differ from the ordering customer

The data is random but seeded, so everyone gets the same rows.

    PGPASSWORD=... uv run make_legacy_db.py            # creates database `legacy_sales`
    PGPASSWORD=... uv run make_legacy_db.py --database other_name

Connection settings come from the usual PG* variables (PGHOST, PGPORT, PGUSER, PGPASSWORD).
"""
from __future__ import annotations

import argparse
import os
import random
from datetime import date, timedelta

import psycopg
from psycopg import sql

DDL = """
create table cd_tbl   (tbl_nm text, cd_val text, cd_dsc text);
create table reg_mst  (reg_cd char(2) primary key, reg_nm text, ctry_cd char(2));
create table cust_mst (cust_id int primary key, cust_nm text, cust_typ char(1), reg_cd char(2), cr_lmt int, sts char(1), crt_dt int);
create table prd_mst  (prd_cd text primary key, prd_dsc text, cat_cd char(1), uom char(2), unt_cst int, act_flg char(1));
create table fx_rt    (cur_cd char(3) primary key, rt numeric(8,4));
create table ord_hdr  (ord_no int primary key, cust_id int, bill_cust_id int, ord_dt int, ship_dt int, sts char(1), chn_cd char(2), cur_cd char(3), del_flg char(1));
create table ord_dtl  (ord_no int, ln_no int, prd_cd text, qty int, unt_prc int, dsc_pct numeric(5,2), ln_amt int, tax_amt int, ln_typ char(1), primary key (ord_no, ln_no));
"""

CODES = [
    ("ord_hdr.sts", "N", "new"), ("ord_hdr.sts", "P", "packed"), ("ord_hdr.sts", "S", "shipped"),
    ("ord_hdr.sts", "D", "delivered"), ("ord_hdr.sts", "X", "cancelled"),
    ("ord_hdr.chn_cd", "WB", "web shop"), ("ord_hdr.chn_cd", "ST", "store"), ("ord_hdr.chn_cd", "PH", "phone"),
    ("cust_mst.cust_typ", "R", "retail"), ("cust_mst.cust_typ", "W", "wholesale"), ("cust_mst.cust_typ", "G", "government"),
    ("cust_mst.sts", "A", "active"), ("cust_mst.sts", "I", "inactive"),
    ("ord_dtl.ln_typ", "S", "sale"), ("ord_dtl.ln_typ", "R", "return"),
    ("prd_mst.cat_cd", "E", "electronics"), ("prd_mst.cat_cd", "H", "home"), ("prd_mst.cat_cd", "T", "toys"), ("prd_mst.cat_cd", "O", "office"),
]
REGIONS = [("NE", "North East", "US"), ("SO", "South", "US"), ("MW", "Midwest", "US"), ("WE", "West", "US"),
           ("UK", "United Kingdom", "GB"), ("DE", "Germany", "DE"), ("FR", "France", "FR")]
CURRENCY = {"NE": "USD", "SO": "USD", "MW": "USD", "WE": "USD", "UK": "GBP", "DE": "EUR", "FR": "EUR"}
RATES = [("USD", "1.0000"), ("EUR", "1.0800"), ("GBP", "1.2700")]
FIRST = ["Acme", "Birch", "Cedar", "Delta", "Ember", "Fjord", "Granite", "Harbor", "Iris", "Juniper", "Kestrel", "Lumen",
         "Maple", "Nimbus", "Onyx", "Pioneer", "Quartz", "Ridge", "Summit", "Tundra", "Umbra", "Vertex", "Willow", "Zenith"]
SECOND = ["Trading", "Supply", "Holdings", "Retail", "Partners", "Goods", "Imports", "Works", "Group", "Outfitters"]
PRODUCT_WORDS = {"E": ["Charger", "Headset", "Speaker", "Webcam", "Router"], "H": ["Kettle", "Lamp", "Blender", "Toaster"],
                 "T": ["Puzzle", "Robot", "Blocks", "Kite"], "O": ["Stapler", "Notebook", "Marker", "Shredder"]}


def yyyymmdd(day: date) -> int:
    return day.year * 10000 + day.month * 100 + day.day


def build(rng: random.Random, customers: int, orders: int):
    regions = [r[0] for r in REGIONS]
    cust = []
    for cid in range(1001, 1001 + customers):
        typ = rng.choices("RWG", [70, 22, 8])[0]
        cust.append((cid, f"{rng.choice(FIRST)} {rng.choice(SECOND)} {cid % 97}", typ, rng.choice(regions),
                     rng.choice([50000, 100000, 250000, 500000]) * (4 if typ != "R" else 1), rng.choices("AI", [92, 8])[0],
                     yyyymmdd(date(2019, 1, 1) + timedelta(days=rng.randrange(1500)))))
    prods = []
    for i, (cat, words) in enumerate(PRODUCT_WORDS.items()):
        for j, word in enumerate(words):
            for k in range(1, 5):
                prods.append((f"{cat}{i}{j}{k}", f"{rng.choice(FIRST)} {word} {k}", cat, rng.choice(["EA", "PK"]),
                              rng.choice([450, 900, 1550, 2400, 3900, 6100]) , rng.choices("YN", [95, 5])[0]))
    headers, lines = [], []
    start = date(2022, 1, 1)
    for no in range(500001, 500001 + orders):
        c = rng.choice(cust)
        day = start + timedelta(days=rng.randrange(730))
        sts = rng.choices("NPSDX", [2, 3, 15, 74, 6])[0] if day > date(2023, 12, 1) else rng.choices("SDX", [4, 90, 6])[0]
        bill = c[0] if rng.random() > 0.2 else rng.choice(cust)[0]
        ship = 0 if sts in "NPX" else yyyymmdd(day + timedelta(days=rng.randrange(1, 6)))
        headers.append((no, c[0], bill, yyyymmdd(day), ship, sts, rng.choices(["WB", "ST", "PH"], [55, 30, 15])[0],
                        CURRENCY[c[3]], "Y" if rng.random() < 0.01 else "N"))
        for ln in range(1, rng.randint(1, 5) + 1):
            p = rng.choice(prods)
            price = int(p[4] * rng.uniform(1.35, 1.9))
            qty, dsc = rng.randint(1, 12), rng.choice([0, 0, 0, 5, 10, 15])
            amount = round(qty * price * (1 - dsc / 100))
            kind = "R" if rng.random() < 0.03 else "S"
            lines.append((no, ln, p[0], qty, price, dsc, amount, round(amount * 0.08), kind))
    return cust, prods, headers, lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--database", default="legacy_sales")
    parser.add_argument("--customers", type=int, default=600)
    parser.add_argument("--orders", type=int, default=20000)
    args = parser.parse_args()
    base = dict(host=os.environ.get("PGHOST", "127.0.0.1"), port=os.environ.get("PGPORT", "5432"),
                user=os.environ.get("PGUSER", "postgres"), password=os.environ["PGPASSWORD"])
    with psycopg.connect(dbname="postgres", autocommit=True, **base) as admin:
        admin.execute(sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(args.database)))
        admin.execute(sql.SQL("create database {}").format(sql.Identifier(args.database)))
    cust, prods, headers, lines = build(random.Random(2023), args.customers, args.orders)
    with psycopg.connect(dbname=args.database, **base) as conn:
        conn.execute(DDL)
        with conn.cursor() as cur:
            cur.executemany("insert into cd_tbl values (%s,%s,%s)", CODES)
            cur.executemany("insert into reg_mst values (%s,%s,%s)", REGIONS)
            cur.executemany("insert into fx_rt values (%s,%s)", RATES)
            cur.executemany("insert into cust_mst values (%s,%s,%s,%s,%s,%s,%s)", cust)
            cur.executemany("insert into prd_mst values (%s,%s,%s,%s,%s,%s)", prods)
            cur.executemany("insert into ord_hdr values (%s,%s,%s,%s,%s,%s,%s,%s,%s)", headers)
            cur.executemany("insert into ord_dtl values (%s,%s,%s,%s,%s,%s,%s,%s,%s)", lines)
    print(f"database {args.database}: {len(cust)} customers, {len(prods)} products, {len(headers)} orders, {len(lines)} order lines")


if __name__ == "__main__":
    main()
