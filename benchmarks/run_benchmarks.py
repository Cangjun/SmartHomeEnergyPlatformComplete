"""Measure the v6 read workloads at three sizes in one SQLite file."""

import argparse
import calendar
import csv
import gzip
import io
import json
import math
import os
import platform
import shutil
import sqlite3
import statistics
import sys
import zipfile
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

sys.dont_write_bytecode = True
from prepare_datasets import COLUMNS, DEFAULT_V6, ROOT, counts, home_digest, sha256


LATEST = """SELECT reading_id,recorded_at,metric_value FROM device_readings {hint}
            WHERE device_id=? AND metric='power_w' AND recorded_at<=?
            ORDER BY recorded_at DESC,reading_id DESC LIMIT 1"""
DAILY = """SELECT summary_date,ROUND(total_kwh,4) FROM daily_energy_summary
           WHERE home_id=? AND summary_date>=? AND summary_date<? ORDER BY summary_date"""
DETAIL = """SELECT substr(e.recorded_at,1,10) day,ROUND(SUM(e.energy_kwh),4)
            FROM rooms r JOIN energy_sample_context x USING(room_id)
            JOIN energy_consumption e USING(energy_id)
            WHERE r.home_id=? AND e.recorded_at>=? AND e.recorded_at<? GROUP BY day ORDER BY day"""
LABELS = {
    "latest_index": "最近功率 · 默认索引", "latest_scan": "最近功率 · 强制全表扫描",
    "report_7d": "家庭能耗报表 · 7 天", "report_30d": "家庭能耗报表 · 30 天",
    "daily_summary": "逐日用电 · 读取日汇总", "daily_detail": "逐日用电 · 明细聚合",
    "bill": "月度账单预览",
}


def load_increment(db, archive_path, summary_insert):
    # For fixture loading only, defer the per-row resummation and rebuild each new bucket once.
    # The v6 capture trigger populates context; restore the exact summary trigger before commit.
    trigger_name = "daily_energy_after_insert"
    trigger = db.execute("SELECT sql FROM sqlite_schema WHERE type='trigger' AND name=?", (trigger_name,)).fetchone()[0]
    last_home = db.execute("SELECT MAX(home_id) FROM homes").fetchone()[0]
    with zipfile.ZipFile(archive_path) as archive, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DROP TRIGGER daily_energy_after_insert")
        for table, columns in COLUMNS.items():
            fields = columns.split(",")
            placeholders = ",".join("?" for _ in fields)
            with archive.open(table + ".csv") as raw, io.TextIOWrapper(raw, encoding="utf8", newline="") as stream:
                reader = csv.reader(stream)
                if next(reader) != fields:
                    raise ValueError(f"Unexpected columns for {table}")
                values = (tuple(None if v == r"\N" else v for v in row) for row in reader)
                db.executemany(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", values)
        db.execute(summary_insert("WHERE r.home_id>?"), (last_home,))
        db.execute(trigger)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def validate(db, stage, manifest):
    actual = counts(db)
    check(actual == stage["counts"], f"Invalid row counts: {actual}")
    check(db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "Integrity check failed")
    check(not db.execute("PRAGMA foreign_key_check").fetchone(), "Foreign key failure")
    check(home_digest(db) == manifest["home1_sha256"], "Reference household facts changed")
    bounds = list(db.execute("SELECT MIN(recorded_at),MAX(recorded_at) FROM device_readings").fetchone())
    check(bounds == manifest["period"], "Time span changed")
    mismatch = db.execute("""SELECT 1 FROM energy_consumption e JOIN devices d USING(device_id)
        JOIN device_types t USING(type_id) LEFT JOIN energy_sample_context x USING(energy_id)
        WHERE x.room_id IS NOT d.room_id OR x.type_name IS NOT t.type_name
           OR x.rated_power_w IS NOT t.rated_power_w LIMIT 1""").fetchone()
    check(not mismatch, "Missing or incorrect sample context in the static fixture")
    # Validate all daily totals, not only those used for timed reads.
    days = db.execute("""WITH measured AS (
        SELECT r.home_id,substr(e.recorded_at,1,10) day,ROUND(SUM(e.energy_kwh),4) kwh
        FROM energy_consumption e JOIN energy_sample_context x USING(energy_id) JOIN rooms r USING(room_id)
        GROUP BY r.home_id,day)
        SELECT COUNT(*), SUM(CASE WHEN ROUND(s.total_kwh,4) IS NOT m.kwh
           OR s.estimated_cost IS NULL THEN 1 ELSE 0 END)
        FROM measured m LEFT JOIN daily_energy_summary s ON s.home_id=m.home_id AND s.summary_date=m.day""").fetchone()
    check(tuple(days) == (actual["daily_energy_summary"], 0), "Daily totals or tariff coverage failed")
    return actual


def workload(db, energy, billing, month, day, point_params):
    def rows(sql, params):
        return [tuple(row) for row in db.execute(sql, params)]

    start, end, _ = billing.month_bounds(month)
    params = (1, start, end)
    return {
        "latest_index": lambda i: rows(LATEST.format(hint=""), point_params[i % len(point_params)]),
        "latest_scan": lambda i: rows(LATEST.format(hint="NOT INDEXED"), point_params[i % len(point_params)]),
        "report_7d": lambda i: energy.energy_report(db, 1, "week", day),
        "report_30d": lambda i: energy.energy_report(db, 1, "month", day),
        "daily_summary": lambda i: rows(DAILY, params),
        "daily_detail": lambda i: rows(DETAIL, params),
        "bill": lambda i: billing.estimate(db, 1, month),
    }


def check_outputs(db, cases, n_points, month):
    outputs, plans = {}, {}
    for name, run in cases.items():
        statements = []
        db.set_trace_callback(statements.append)
        try:
            first = run(0)
        finally:
            db.set_trace_callback(None)
        plans[name] = [
            {"sql": sql, "plan": [r[3] for r in db.execute("EXPLAIN QUERY PLAN " + sql)]}
            for sql in statements
        ]
        outputs[name] = [run(i) for i in range(n_points)] if name.startswith("latest") else first
    check(outputs["latest_index"] == outputs["latest_scan"] and all(outputs["latest_index"]), "Latest readings differ or empty")
    check(outputs["daily_summary"] == outputs["daily_detail"], "Daily comparison differs")
    year, number = map(int, month.split("-"))
    check(len(outputs["daily_summary"]) == calendar.monthrange(year, number)[1], "Incomplete month")
    bill = outputs["bill"]
    check(bill["lines"] and not bill["missing_dates"] and bill["total_amount"] is not None, "Incomplete bill")
    check(math.isclose(bill["total_kwh"], sum(row[1] for row in outputs["daily_summary"]), abs_tol=1e-4),
          "Billing and daily kWh differ")
    for key in ("report_7d", "report_30d"):
        check(outputs[key]["has_data"] and outputs[key]["top"], f"Empty {key}")
    return outputs, plans


def measure(cases, stage, rounds, point_params):
    samples = []
    for i in range(6):
        for run in cases.values():
            run(i)
    for i in range(rounds):
        # Alternate paired-query order to share cache/order effects between variants.
        order = list(cases) if i % 2 == 0 else list(reversed(cases))
        for name in order:
            run = cases[name]
            start = perf_counter_ns()
            result = run(i)
            elapsed = perf_counter_ns() - start
            del result
            device, cutoff = point_params[i % len(point_params)] if name.startswith("latest") else ("", "")
            samples.append(dict(stage=stage, scenario=name, iteration=i + 1, device=device,
                                cutoff=cutoff, elapsed_ns=elapsed))
    return samples


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def write_results(folder, raw, meta, plans, reference):
    summary = []
    metrics = {}
    for stage in meta["stages"]:
        for name in LABELS:
            values = sorted(r["elapsed_ns"] / 1e6 for r in raw if r["stage"] == stage and r["scenario"] == name)
            median = statistics.median(values)
            p95 = values[math.ceil(len(values) * 0.95) - 1]
            metrics[stage, name] = median, p95
            summary.append(dict(stage=stage, scenario=name, samples=len(values), median_ms=median, p95_ms=p95))
    write_csv(folder / "samples.csv", raw)
    write_csv(folder / "summary.csv", summary)
    for name, data in (("environment", meta), ("query_plans", plans), ("reference_results", reference)):
        (folder / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    lines = ["# v6 SQLite 查询性能实测", "",
             f"家庭 1，账单月份 {meta['month']}，报表截止 {meta['report_end']}。每项预热 6 次，计时 {meta['rounds']} 次。"
             "表内为中位数 / P95，单位毫秒。", "",
             "| 场景 | S · 2 户 | M · 20 户 | L · 100 户 |", "|---|---:|---:|---:|"]
    for name, label in LABELS.items():
        cells = [" / ".join(f"{x:.4f}" for x in metrics[stage, name]) for stage in meta["stages"]]
        lines.append("| " + " | ".join([label, *cells]) + " |")
    lines += ["", "| 实际数据 | S | M | L |", "|---|---:|---:|---:|"]
    for label, key in (("设备", "devices"), ("设备读数", "device_readings"), ("能耗明细", "energy_consumption"),
                       ("家庭日汇总", "daily_energy_summary")):
        lines.append("| " + label + " | " + " | ".join(f"{v['counts'][key]:,}" for v in meta["stages"].values()) + " |")
    for label, slow, fast in (("最近功率，扫描 / 索引", "latest_scan", "latest_index"),
                              ("逐日用电，明细 / 汇总", "daily_detail", "daily_summary")):
        ratios = [f"{metrics[s,slow][0] / metrics[s,fast][0]:,.1f}×" for s in meta["stages"]]
        lines.append("| " + label + "（中位数比） | " + " | ".join(ratios) + " |")
    bill = reference["bill"]
    lines += ["", f"三档返回相同的读数、报表、逐日用电和账单明细。家庭 1 全月用电 {bill['total_kwh']:.4f} kWh，"
              f"账单金额 {bill['total_amount']/100:.2f} 元。各档均通过 SQLite 完整性、外键、采样归属和逐日用电校验。",
              "", f"运行环境为 {meta['os']}，Python {meta['python']}，SQLite {meta['sqlite']}。"
              "同一个本机数据库、单连接、预热后只读计时，包含 Python 取数及业务结果组装。"
              "每档装载后执行 ANALYZE。缓存配置、查询参数和数据库大小见 environment.json。",
              "", "M、L 按两户模板扩展，保留原家庭的每条测量。加载增量时按新家庭批量计算日汇总，"
              "随后恢复原触发器并校验模式。装载与校验均位于计时区间之外。"
              "本轮衡量读取延迟，写入性能、并发吞吐量和 HTTP 延迟需单独测量。",
              "", "samples.csv 保存逐次耗时；summary.csv 保存汇总；query_plans.json 保存各档实际执行计划；"
              "reference_results.json 保存用于逐档比对的完整业务结果。"]
    (folder / "report.md").write_text("\n".join(lines) + "\n", encoding="utf8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--v6", type=Path, default=DEFAULT_V6)
    parser.add_argument("--datasets", type=Path, default=ROOT / "datasets")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    parser.add_argument("--rounds", type=int, default=60)
    args = parser.parse_args()
    if args.rounds < 50:
        parser.error("Use at least 50 measurement rounds.")
    sys.path.insert(0, str(args.v6.resolve()))
    import billing
    import energy
    from schema import VERSION, summary_insert

    manifest = json.loads((args.datasets / "manifest.json").read_text(encoding="utf8"))
    stages = manifest["stages"]
    check([s["name"] for s in stages] == ["S", "M", "L"] and VERSION == 6, "Expected three v6 stages")
    for stage in stages:
        check(sha256(args.datasets / stage["file"]) == stage["sha256"], "Dataset checksum failed")
    if args.output.exists():
        parser.error("Choose a new --output folder to preserve the previous run.")
    args.output.mkdir(parents=True)
    with TemporaryDirectory(prefix="sqlite-", dir=args.output) as workdir:
        path = Path(workdir) / "benchmark.db"
        with gzip.open(args.datasets / stages[0]["file"], "rb") as src, path.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        day = date.fromisoformat(manifest["period"][1][:10]).replace(day=1) - timedelta(days=1)
        month = day.isoformat()[:7]
        meta = dict(python=platform.python_version(), sqlite=sqlite3.sqlite_version, os=platform.platform(),
                    processor=platform.processor(), logical_cpus=os.cpu_count(), rounds=args.rounds,
                    month=month, report_end=str(day), seed=manifest["seed"], source_sha256=manifest["source_sha256"], stages={})
        raw, plans, reference = [], {}, None
        with closing(sqlite3.connect(path)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            schema_sql = "SELECT type,name,sql FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name"
            original_schema = db.execute(schema_sql).fetchall()
            check(db.execute("PRAGMA user_version").fetchone()[0] == VERSION, "Wrong schema version")
            first = date.fromisoformat(manifest["period"][0][:10])
            point_params = [(device, f"{first + timedelta(days=offset)} 12:00:00")
                            for offset in (5, 45, 85) for device in (1, 4)]
            meta["latest_parameters"] = point_params
            meta["pragmas"] = {key: db.execute("PRAGMA " + key).fetchone()[0] for key in
                               ("cache_size", "page_size", "mmap_size", "journal_mode", "temp_store", "automatic_index")}
            for stage in stages:
                name = stage["name"]
                print(f"{name}: loading and checking", flush=True)
                db.execute("PRAGMA query_only=OFF")
                if name != "S":
                    load_increment(db, args.datasets / stage["file"], summary_insert)
                with db:
                    db.execute("ANALYZE")
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                db.execute("PRAGMA query_only=ON")
                check(db.execute(schema_sql).fetchall() == original_schema, "Schema differs after loading")
                actual = validate(db, stage, manifest)
                meta["stages"][name] = dict(counts=actual, db_bytes=path.stat().st_size)
                cases = workload(db, energy, billing, month, day, point_params)
                outputs, plans[name] = check_outputs(db, cases, len(point_params), month)
                if reference is None:
                    reference = outputs
                check(reference == outputs, "Reference results differ between sizes")
                print(f"{name}: validated {actual['device_readings']:,} readings; timing", flush=True)
                raw.extend(measure(cases, name, args.rounds, point_params))
        write_results(args.output, raw, meta, plans, reference)
    print(args.output / "report.md")


if __name__ == "__main__":
    main()
