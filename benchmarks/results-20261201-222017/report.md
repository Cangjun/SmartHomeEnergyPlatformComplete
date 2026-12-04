# SQLite query performance measurements

Household 1, billing month 2026-11, report cutoff 2026-11-30. Each scenario
was warmed up 6 times and then timed 60 times. Values in the tables are
median / P95, in milliseconds.

| Scenario | S · 2 households | M · 20 households | L · 100 households |
|---|---:|---:|---:|
| Latest power · default index | 0.0172 / 0.0471 | 0.0471 / 0.0892 | 0.0611 / 0.0740 |
| Latest power · forced full scan | 1.4211 / 2.5535 | 17.0269 / 23.4188 | 78.4609 / 83.1105 |
| Household energy report · 7 days | 2.7577 / 3.5402 | 17.0755 / 23.3464 | 11.5401 / 12.1232 |
| Household energy report · 30 days | 11.5895 / 14.3985 | 79.0140 / 95.5091 | 15.9599 / 16.7882 |
| Daily energy · read from summary | 0.0572 / 0.0812 | 0.0765 / 0.1444 | 0.0570 / 0.0897 |
| Daily energy · aggregate from details | 2.3340 / 2.7209 | 14.0048 / 17.9237 | 3.4962 / 3.6888 |
| Monthly bill preview | 6.1711 / 7.2874 | 6.2570 / 9.6849 | 5.9663 / 6.2477 |

| Actual data | S | M | L |
|---|---:|---:|---:|
| Devices | 11 | 110 | 550 |
| Device readings | 21,600 | 216,000 | 1,080,000 |
| Energy rows | 17,280 | 172,800 | 864,000 |
| Household daily summaries | 182 | 1,820 | 9,100 |
| Latest power, scan / index (median ratio) | 82.6× | 361.9× | 1,283.1× |
| Daily energy, details / summary (median ratio) | 40.8× | 183.1× | 61.3× |

All three scales return the same readings, reports, daily usage and bill
lines. Household 1 consumed 615.3950 kWh in the full month, billed at 381.54
yuan. Every scale passes SQLite integrity, foreign-key, sample-attribution
and daily-usage checks.

Environment: Windows-11-10.0.26200-SP0, Python 3.14.7, SQLite 3.53.4. A
single local database, one connection, read-only timing after warmup,
including Python row fetching and business-result assembly. `ANALYZE` runs
after each scale is loaded. Cache settings, query parameters and database
sizes are recorded in environment.json.

Scales M and L are expanded from a two-household template that preserves
every measurement of the original households. While an increment is loaded,
daily summaries are computed in bulk for the new households, after which the
original triggers are restored and the schema is validated. Loading and
validation happen outside the timed sections. This round measures read
latency only; write performance, concurrent throughput and HTTP latency are
measured separately.

`samples.csv` holds the individual timings; `summary.csv` the aggregates;
`query_plans.json` the actual execution plans at each scale;
`reference_results.json` the full business results used for cross-scale
comparison.
