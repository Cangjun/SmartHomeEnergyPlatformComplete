# Database performance benchmarks

The same temporary SQLite database is loaded with data for 2, 20 and 100
households in turn, and four workloads are compared at each scale: the
latest-power query, the household energy report, the daily summary and the
monthly bill preview. All three scales query Household 1 over the same time
ranges, and its raw samples and expected results stay identical.

## Running

Open PowerShell in the **project root directory** and use the project's
Python 3.10 or newer. The scripts use only the Python standard library and
the project's own business modules, and the three included dataset packages
are already generated, so it runs out of the box.

```powershell
python -B benchmarks/run_benchmarks.py --output "benchmarks/results-$(Get-Date -Format yyyyMMdd-HHmmss)"
```

Use a new output directory each time so runs can be compared side by side. By
default each scenario warms up 6 times and is then timed 60 times; add
`--rounds 100` to change the timed rounds (minimum 50). The script validates
the dataset packages, loads S, M and L in sequence, runs `ANALYZE`, and
cross-checks the business results across all three scales.

| Scale | Households | Devices | Device readings | Energy rows |
|---|---:|---:|---:|---:|
| S | 2 | 11 | 21,600 | 17,280 |
| M | 20 | 110 | 216,000 | 172,800 |
| L | 100 | 550 | 1,080,000 | 864,000 |

**The benchmark database exists only during the run.** The script creates a
temporary subdirectory inside the output folder and runs all three scales
against the same `benchmark.db`. At scale L the database is about 255 MiB,
and loading also uses temporary SQLite journal space. After the report is
written and the connection closed, the script deletes the temporary
directory, the database and the journals automatically. The next run rebuilds
everything from `datasets/`. The application's main database remains at
`data/smart_home.db`.

## Reading the results

Open `report.md` in the run's output directory to compare the median and P95
of each scenario (95% of the timed samples complete within the P95 value).
Timing covers query execution, row fetching and Python-side result assembly
on a single connection; data loading and integrity checks complete before
timing starts. [Archived measurement report](results-20261201-222017/report.md)

| File | Contents |
|---|---|
| `summary.csv`, `samples.csv` | Median and P95 per scale and scenario, plus every individual timed sample |
| `query_plans.json` | The actual SQL of each scale and SQLite's `EXPLAIN QUERY PLAN` output |
| `environment.json`, `reference_results.json` | Python and SQLite versions, database sizes, query parameters, and the full business results cross-checked across scales |

## Why is the 30-day report slower at 20 households than at 100?

In the archived report, Household 1's November 2026 report takes a median of
**76.99 ms** at 20 households but **16.34 ms** at 100 households. Both scales
aggregate the same **3,600** current-month energy rows of Household 1 and
return the same trend, total, Top 5 devices and type mix. The difference in
elapsed time is visible in which records each plan reads first.

| Scale | Access order chosen by SQLite | Effect on this query |
|---|---|---|
| 20 households | The trend, total and type-mix branches first use `idx_energy_time` to fetch November's records, then filter to the household by room. The device-ranking branch looks up by device and time. | The whole database holds **57,600** energy rows for that month. Time-first branches touch samples from the other 19 households before narrowing down to Household 1. |
| 100 households | All four branches first use `idx_rooms_home` to find Household 1's rooms, then `idx_energy_context_room` for those rooms' samples, and finally fetch energy rows by primary key and filter by date. | Household 1 has only **10,800** energy rows across the full 90 days. Restricting to the household first yields a smaller candidate set than taking one month of the whole database first at 20 households. |

The `ANALYZE` run at each scale updates the index statistics. As the
household count grows, a single household's share of the database drops, and
SQLite switched to a household-first join order in this run. 57,600 and
10,800 are the row counts under the respective filter conditions; the actual
access order of each branch can be checked under `M → report_30d` and
`L → report_30d`. Different SQLite versions or data distributions may choose
different plans. [Archived query plans](results-20261201-222017/query_plans.json)

## Regenerating the dataset packages

Close any application using the main database, make sure you are working from
the included two-household v6 baseline, then run the following two commands
from the project root. The first writes the base package, the two increment
packages and the checksum manifest into a new directory; the second runs the
benchmark against that set of packages.

```powershell
python -B benchmarks/prepare_datasets.py --output benchmarks/datasets-new
python -B benchmarks/run_benchmarks.py --datasets benchmarks/datasets-new --output benchmarks/results-new
```
