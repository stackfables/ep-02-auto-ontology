# NVIDIA Auto Ontology on a messy database: demo code

This is the code from the Stack Fables video on NVIDIA Auto Ontology. It covers three things:

1. Building a deliberately messy, invented sales database: cryptic names, one-letter codes, money in cents and soft deletes.
2. Starting NVIDIA's Auto Ontology from its published images.
3. Asking the same model the same business questions with and without the ontology. Every answer is checked by running the SQL against the data.

None of NVIDIA's code is copied here. These are the scripts I wrote around NVIDIA's own repository and images.

## What you need

- A Docker runtime with Compose v2. I used Colima with 2 CPUs and 4 GB; other runtimes are untested.
- A free NVIDIA API key (`nvapi-...`) from [build.nvidia.com](https://build.nvidia.com).
- [uv](https://docs.astral.sh/uv/). Every script declares its own dependencies, so `uv run` is all you need.
- `git`, `openssl` and a browser.

**About your data:** the demo uses NVIDIA's hosted model endpoint, which logs inputs and outputs. Use only the invented database here, not real data.

## Set it up (as in the video)

Clone this repository and set `POC` to its folder. Then, from any empty working folder:

```bash
export POC=/path/to/ep-02-auto-ontology
export NVIDIA_API_KEY=nvapi-...          # better: read it from your password manager, not shell history

git clone --depth 1 --branch v1.3.0 https://github.com/NVIDIA/auto-ontology.git ontology-demo
cd ontology-demo

$POC/write_env.sh                        # writes .env with your key and random passwords, prints none of them
cp $POC/compose.demo.yml docker-compose.override.yml
docker compose up -d --wait postgres

set -a; . ./.env; set +a
PGPASSWORD=$POSTGRES_PASSWORD uv run $POC/make_legacy_db.py   # creates the database legacy_sales

docker compose up -d --wait
```

What each step does:

- **The clone is pinned to `v1.3.0`.** That tag matches NVIDIA's published `1.3.0` images. Newer commits on `main` may need newer images.
- **`write_env.sh`** turns NVIDIA's `.env.example` into `.env`. It points the app at `legacy_sales` and saves the admin password to `.admin-password`, readable only by you.
- **`compose.demo.yml`** makes three changes to NVIDIA's compose file:
  - It uses NVIDIA's prebuilt images (`nvcr.io/nvidia/auto-ontology:1.3.0` and `-frontend:1.3.0`) instead of building from source.
  - It binds every port to `127.0.0.1` only.
  - It keeps pgAdmin off.
- **`make_legacy_db.py`** builds the same 600 customers and 20,000 orders for everyone, because it is seeded. Run it again to start over: it drops and recreates the database.

I used the standalone `docker-compose` command in the video; `docker compose` does the same.

Then open http://localhost:3000 and sign in with the admin email that `write_env.sh` printed (NVIDIA's default, `AUTO_ONTOLOGY_ADMIN_EMAIL` in `.env`) and the password in `.admin-password`. Turn on **Settings > Semantic Compilation** and follow the ingestion service's log to watch the ontology being discovered:

```bash
docker compose logs -f ingestion-service
```

## Ask the questions

The three questions from the video are:

- "How many wholesale customers do we have?"
- "Which region had the most delivered orders in 2023?"
- "How many orders were cancelled in 2023?"

Ask them in the web app's **Chat**.

To run the control (the same model with only the table definitions), run these from this folder. Read the database password from `.env` as above, and keep the API key set:

```bash
export PGDATABASE=legacy_sales PGPASSWORD=$POSTGRES_PASSWORD

uv run ddl_agent.py --ddl                                          # everything the plain agent is told
uv run ddl_agent.py "How many wholesale customers do we have?" --runs 3
uv run ask_without_ontology.py "How many wholesale customers do we have?" --expect 132 --runs 5   # tallies right vs wrong
```

The SQL runs read-only. The true answers are 132 wholesale customers, South for the region (1,380 delivered orders) and 583 cancelled orders.

To check the answers yourself:

```bash
docker exec -it postgres psql -U postgres -d legacy_sales
```

## Repeat the comparison

`benchmark.py --suite legacy` asks six questions with known answers. It asks each one several ways:

- `raw`: the table and column names only.
- `raw-samples`: the names plus three example values per column.
- `ontology`: through Auto Ontology's chat API.

It runs the SQL it gets back and compares the result with the true answer. The ontology runs need an API token: mint one in the web app under the user menu, **API Tokens**.

```bash
AUTO_ONTOLOGY_API_TOKEN=... uv run benchmark.py --suite legacy --runs 5 --out my-runs.json
uv run scoreboard.py my-runs.json
```

`results/` holds my own saved runs:

| File | Runs |
| --- | --- |
| `legacy-raw.json` | names only |
| `legacy-raw-samples.json` | names and samples |
| `legacy-ontology.json` | the ontology as discovered |
| `legacy-ontology-reviewed.json` | after one human fix |

The human fix was this description, entered for `ord_hdr.del_flg` on the Data page: "Soft-delete flag. 'Y' means the order was deleted and must never be counted. Every count, total or list of orders must filter del_flg = 'N'."

To see my saved results:

```bash
uv run scoreboard.py results/legacy-*.json
```

These are small samples with one model and one invented database. The ontology side is a full agent, while the control is a single prompt. Read them as a stress test, not a verdict.

## Clean up

```bash
docker compose down -v     # in ontology-demo/: stops everything and deletes the database volume
```

## Licence

MIT, for the files in this repository. NVIDIA Auto Ontology is NVIDIA's, under its own Apache-2.0 licence.
