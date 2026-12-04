# Smart Home Energy Platform

A full-stack database application for a database systems course project
(Track 1: Database Application Development). Residents register, monitor and
control household energy use — devices, sensor readings, scenes, automation
rules, tariffs, monthly bills and energy budgets — while an administrator
maintains the device catalogue, tariffs, scene publication and alert
thresholds. The application is built on a SQLite database (28 tables,
versioned schema migrations), a Python standard-library backend, and a
dependency-free browser frontend.

## Repository structure

```
├── app.py                     # HTTP server and JSON API (ThreadingHTTPServer)
├── database.py                # Connection/transaction helpers, input validation
├── schema.py                  # Versioned schema migrations, user_version 1 → 6
├── setup.py                   # Demo database builder (seed + migrate)
├── generator.py               # Synthetic data generator (hourly samples)
├── energy.py                  # Energy aggregation and metric-reading queries
├── billing.py                 # Tariff schedules, bill preview and issuance
├── budgets.py                 # Monthly energy budgets and budget alerts
├── automation.py              # Scenes and automation rules
├── operations.py              # Threshold evaluation and alert generation
├── verify_project.py          # HTTP + SQL regression suite
├── sql/
│   ├── 01_schema.sql          # Base tables
│   ├── 02_indexes.sql         # Initial indexes
│   ├── 03_queries.sql         # Example queries: joins, Top-K, window function
│   ├── 04_integrity.sql       # Household-boundary and rule-cycle triggers
│   ├── 05_billing.sql         # Tariff periods, monthly bills, immutability
│   ├── 06_budgets_and_rules.sql  # Budgets, XOR alerts, rule-run metadata
│   ├── 07_device_name.sql     # Device-name constraints
│   └── 08_state_and_energy.sql   # connection/power split, energy_sample_context
├── static/                    # Browser frontend (index.html, app.js)
├── prototype/register.html    # Early UI prototype
├── docs/ER/                   # ER diagrams of the migrated schema (PNG, Chen notation)
├── benchmarks/
│   ├── prepare_datasets.py    # Builds the S/M/L dataset packages
│   ├── run_benchmarks.py      # Loads each scale, times queries, writes reports
│   ├── datasets/              # Included packages; benchmarks run out of the box
│   ├── results-*/             # Archived runs: CSV samples, query plans, metadata
│   └── README.md              # Benchmark methodology
├── data/                      # Local SQLite databases (git-ignored)
├── V5_CHANGELOG.md            # v4 → v5 change list
└── V6_CHANGELOG.md            # v5 → v6 change list
```

## Dependencies

- Python **3.10** or newer (standard library only — no packages to install)
- SQLite **3.35** or newer (bundled with CPython)
- A browser for the UI; no Node.js or build tools required

## How to run

From the project root:

```powershell
# First time only: create the demo database (90 days of hourly samples)
python setup.py

# Start the application
python app.py
```

The server applies pending schema migrations at startup and listens on
`127.0.0.1:8000` by default; use `--port` to change it and `--database` to use
a different SQLite file. Stop with `Ctrl+C`.

Sign in with the seeded accounts:

| Page | Address | Account | Password |
| --- | --- | --- | --- |
| Resident | <http://127.0.0.1:8000/> | 13800000001 | user123 |
| Resident with two homes | <http://127.0.0.1:8000/> | 13800000002 | user123 |
| Administrator | <http://127.0.0.1:8000/admin> | admin | admin123 |

New residents can also register on the sign-in page; registration creates the
account and default notification preferences but does not assign a home.

Local databases live in `data/` and are excluded from Git (`.gitignore`), so
each machine generates its own:

```powershell
python setup.py --reset                                        # regenerate default data
python setup.py --days 90 --database data/smart_home_demo.db   # separate demo file
python app.py --database data/smart_home_demo.db
```

The generator defaults to 90 days of hourly samples and always includes the
latest elapsed whole hour, an offline device, two Light power ratings and a
household budget alert, so the billing and alert workflows can be exercised
immediately. Select the previous calendar month in the admin console to
preview or issue a completed bill.

## Testing

```powershell
python verify_project.py                 # default database
python verify_project.py --database data/smart_home_demo.db
```

The regression suite runs against a temporary copy of the database (the demo
data is never modified), applies pending migrations, and exercises the HTTP
endpoints and schema constraints end to end, finishing with SQLite
`integrity_check` and `foreign_key_check`.

## Benchmarks

```powershell
python -B benchmarks/run_benchmarks.py --output "benchmarks/results-$(Get-Date -Format yyyyMMdd-HHmmss)"
```

The harness loads the same workload at three scales (2 / 20 / 100 households)
into a temporary database and reports median/P95 query latency; the required
dataset packages are included in `benchmarks/datasets/`. See
[`benchmarks/README.md`](benchmarks/README.md) for the methodology.
