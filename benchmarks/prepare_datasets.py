"""Prepare three nested v6 telemetry datasets before any timed run (stdlib only)."""

import argparse
import csv
import gzip
import hashlib
import io
import json
import random
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parent
DEFAULT_V6 = ROOT.parent
SEED = 5003
BASE_COUNTS = {
    "homes": 2, "rooms": 5, "devices": 11, "device_readings": 21600,
    "energy_consumption": 17280, "energy_sample_context": 17280, "daily_energy_summary": 182,
}
COLUMNS = {
    "homes": "home_id,home_name,address,created_at",
    "rooms": "room_id,home_id,floor_no,room_name",
    "devices": "device_id,room_id,type_id,device_name,enabled,installed_at,connection_status,power_state",
    "home_members": "user_id,home_id,member_role",
    "device_readings": "reading_id,device_id,recorded_at,metric,metric_value",
    "energy_consumption": "energy_id,device_id,recorded_at,energy_kwh",
}


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def counts(db):
    return {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in BASE_COUNTS}


def home_digest(db):
    digest = hashlib.sha256()
    for table, pk in (("device_readings", "reading_id"), ("energy_consumption", "energy_id")):
        sql = f"""SELECT f.* FROM {table} f JOIN devices d USING(device_id)
                  JOIN rooms r USING(room_id) WHERE r.home_id=1 ORDER BY f.{pk}"""
        for row in db.execute(sql):
            digest.update((json.dumps(list(row), separators=(",", ":")) + "\n").encode())
    return digest.hexdigest()


def increment_rows(table, templates, strides, group, factors, power):
    # Allocate explicit, disjoint primary keys while retaining the source devices' time grid.
    offset = {name: limit * group for name, limit in strides.items()}
    for row in templates[table]:
        if table == "homes":
            ident, name, address, created = row
            yield ident + offset[table], f"{name} {group}", f"{address} / {group}", created
        elif table == "rooms":
            ident, home, floor, name = row
            yield ident + offset[table], home + offset["homes"], floor, name
        elif table == "devices":
            ident, room, *fields = row
            yield ident + offset[table], room + offset["rooms"], *fields
        elif table == "home_members":
            user, home, role = row
            yield user, home + offset["homes"], role
        elif table == "device_readings":
            ident, device, stamp, metric, value = row
            value = round(value * factors[device], 2)
            yield ident + offset[table], device + offset["devices"], stamp, metric, value
        elif table == "energy_consumption":
            ident, device, stamp, _ = row
            watts = round(power[device, stamp] * factors[device], 2)
            yield ident + offset[table], device + offset["devices"], stamp, round(watts / 1000, 4)


def make_increment(path, templates, groups):
    strides = {t: max(row[0] for row in data) for t, data in templates.items() if t != "home_members"}
    power = {(d, ts): v for _, d, ts, m, v in templates["device_readings"] if m == "power_w"}
    scales = {}
    for group in groups:
        rng = random.Random(SEED + group)
        scales[group] = {d[0]: rng.uniform(0.90, 1.10) for d in templates["devices"]}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
        for table, columns in COLUMNS.items():
            with archive.open(table + ".csv", "w") as raw, io.TextIOWrapper(raw, encoding="utf8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(columns.split(","))
                for group in groups:
                    for row in increment_rows(table, templates, strides, group, scales[group], power):
                        writer.writerow([r"\N" if value is None else value for value in row])
    with zipfile.ZipFile(path) as archive:
        if archive.testzip():
            raise ValueError(f"ZIP checksum failed for {path}")


def prepare(source, folder):
    # Acquire a static image without opening SQLite on the original (including its WAL sidecars).
    if not source.is_file() or any(Path(str(source) + ext).exists() for ext in ("-wal", "-journal")):
        raise ValueError("Use a closed, checkpointed v6 main database.")
    source_hash = sha256(source)
    snapshot = folder / "snapshot.tmp"
    shutil.copyfile(source, snapshot)
    if sha256(snapshot) != source_hash or sha256(source) != source_hash:
        raise ValueError("Source changed during snapshot.")
    with closing(sqlite3.connect(snapshot)) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] != 6 or counts(db) != BASE_COUNTS:
            raise ValueError("Expected the supplied v6 two-home, 90-day baseline.")
        db.execute("PRAGMA secure_delete=ON")
        db.execute("DELETE FROM sessions")
        db.commit()
        db.execute("VACUUM")
        templates = {t: db.execute(f"SELECT {cols} FROM {t} ORDER BY 1,2").fetchall() for t, cols in COLUMNS.items()}
        manifest = {
            "source_sha256": source_hash, "seed": SEED, "home1_sha256": home_digest(db),
            "period": list(db.execute("SELECT MIN(recorded_at),MAX(recorded_at) FROM device_readings").fetchone()),
            "stages": [],
        }
    for name, groups, copies in (("S", range(0), 1), ("M", range(1, 10), 10), ("L", range(10, 50), 50)):
        if name == "S":
            pack = folder / "S-base.db.gz"
            with snapshot.open("rb") as src, gzip.open(pack, "wb", compresslevel=5) as dst:
                shutil.copyfileobj(src, dst)
            snapshot.unlink()
        else:
            pack = folder / f"{name}-increment.zip"
            make_increment(pack, templates, groups)
        manifest["stages"].append({
            "name": name, "file": pack.name, "sha256": sha256(pack),
            "counts": {t: n * copies for t, n in BASE_COUNTS.items()},
        })
        print(f"Prepared {pack.name} ({pack.stat().st_size:,} bytes)", flush=True)
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--v6", type=Path, default=DEFAULT_V6)
    parser.add_argument("--output", type=Path, default=ROOT / "datasets")
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists():
        parser.error("Choose a new output folder. Existing datasets can be tested directly.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as workspace:
        staged = Path(workspace) / "datasets"
        staged.mkdir()
        prepare(args.v6 / "data" / "smart_home.db", staged)
        staged.rename(output)


if __name__ == "__main__":
    main()
