"""Migrate an existing demo database while preserving its rows and history."""

import sqlite3
from pathlib import Path
from sqlite3 import complete_statement

from billing import EFFECTIVE_PLAN, MINUTE
from budgets import install_budget_checks
from database import database


ROOT = Path(__file__).resolve().parent
VERSION = 6


def summary_insert(scope="", *, legacy=False):
    # Pre-v6 summaries required a numeric amount even when coverage was missing.
    cost = ("ROUND(SUM(e.energy_kwh*COALESCE(p.price_per_kwh,0)),2)" if legacy else
            "CASE WHEN COUNT(p.price_per_kwh)=COUNT(*) THEN ROUND(SUM(e.energy_kwh*p.price_per_kwh),2) END")
    return f"""INSERT INTO daily_energy_summary(home_id,summary_date,total_kwh,estimated_cost,plan_id)
               SELECT r.home_id,substr(e.recorded_at,1,10),SUM(e.energy_kwh),
                      {cost},plan.plan_id
               FROM energy_consumption e JOIN devices d USING(device_id) JOIN rooms r USING(room_id)
               LEFT JOIN pricing_plans plan ON plan.plan_id={EFFECTIVE_PLAN}
               LEFT JOIN pricing_periods p ON p.plan_id=plan.plan_id AND {MINUTE}>=p.start_minute
                 AND {MINUTE}<p.end_minute
               {scope} GROUP BY r.home_id,substr(e.recorded_at,1,10),plan.plan_id"""


def refresh_summary_from(connection, day):
    connection.execute("DELETE FROM daily_energy_summary WHERE summary_date>=?", (day,))
    connection.execute(summary_insert("WHERE e.recorded_at>=?"), (day,))


def refresh_bucket(ref, *, legacy=False):
    home = f"(SELECT home_id FROM devices JOIN rooms USING(room_id) WHERE device_id={ref}.device_id)"
    day = f"substr({ref}.recorded_at,1,10)"
    delete = f"DELETE FROM daily_energy_summary WHERE home_id={home} AND summary_date={day}"
    scope = f"WHERE r.home_id={home} AND e.recorded_at>={day} AND e.recorded_at<date({day},'+1 day')"
    return f"{delete};\n{summary_insert(scope, legacy=legacy)};"


def execute_ddl(connection, script):
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if complete_statement(statement):
            connection.execute(statement)
            statement = ""
    if statement.strip():
        raise ValueError("Incomplete database migration statement")


def migrate(path):
    with database(path) as connection:
        if connection.execute("PRAGMA user_version").fetchone()[0] >= VERSION:
            return
    with database(path, write=True) as connection:
        current=connection.execute("PRAGMA user_version").fetchone()[0]
        if current<1:
            connection.execute("ALTER TABLE scenes ADD COLUMN archived_at TEXT")
            connection.execute("ALTER TABLE automation_rules ADD COLUMN archived_at TEXT")
            connection.execute("ALTER TABLE daily_energy_summary ADD COLUMN plan_id INTEGER REFERENCES pricing_plans")
            execute_ddl(connection, (ROOT/"sql"/"04_integrity.sql").read_text(encoding="utf-8"))
        if current<2:
            execute_ddl(connection, (ROOT/"sql"/"05_billing.sql").read_text(encoding="utf-8"))
            for event, refs in (("INSERT",("NEW",)),("UPDATE",("OLD","NEW")),("DELETE",("OLD",))):
                name=f"daily_energy_after_{event.lower()}"
                connection.execute(f"DROP TRIGGER IF EXISTS {name}")
                refresh = "\n".join(refresh_bucket(ref, legacy=True) for ref in refs)
                connection.execute(f"""CREATE TRIGGER {name} AFTER {event} ON energy_consumption
                                       BEGIN {refresh} END""")
            connection.execute("DELETE FROM daily_energy_summary")
            connection.execute(summary_insert(legacy=True))
            connection.execute("PRAGMA user_version=2")
        if current<3:
            execute_ddl(connection, (ROOT/"sql"/"06_budgets_and_rules.sql").read_text(encoding="utf-8"))
            install_budget_checks(connection)
            connection.execute("PRAGMA user_version=3")
        if current<4:
            execute_ddl(connection, (ROOT/"sql"/"07_device_name.sql").read_text(encoding="utf-8"))
            connection.execute("PRAGMA user_version=4")
    with database(path) as connection:
        current=connection.execute("PRAGMA user_version").fetchone()[0]
    if current<5:
        allow_device_type_powers(path)
    with database(path, write=True) as connection:
        if connection.execute("PRAGMA user_version").fetchone()[0] == 5:
            execute_ddl(connection, (ROOT/"sql"/"08_state_and_energy.sql").read_text(encoding="utf-8"))
            for event, refs in (("INSERT",("NEW",)),("UPDATE",("OLD","NEW")),("DELETE",("OLD",))):
                refresh = "\n".join(refresh_bucket(ref) for ref in refs)
                connection.execute(f"""CREATE TRIGGER daily_energy_after_{event.lower()} AFTER {event}
                                       ON energy_consumption BEGIN {refresh} END""")
            install_budget_checks(connection)
            refresh_summary_from(connection, "0000-01-01")
            if connection.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("Foreign key validation failed during v6 migration")
            connection.execute("PRAGMA user_version=6")


def device_type_allows_powers(connection):
    for index in connection.execute("PRAGMA index_list('device_types')"):
        if not index["unique"]:
            continue
        name=index["name"]
        if not name.replace("_","").isalnum():
            continue
        columns=[row["name"] for row in connection.execute(f"PRAGMA index_info('{name}')")]
        if set(columns)=={"type_name","rated_power_w"}:
            return True
    return False


def allow_device_type_powers(path):
    """Let one type name keep several rated powers. The old unique name constraint cannot be dropped inside the normal write transaction."""
    connection=sqlite3.connect(path, timeout=5)
    try:
        connection.row_factory=sqlite3.Row
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute("PRAGMA user_version").fetchone()[0]>=5:
            return
        if not device_type_allows_powers(connection):
            connection.execute("""CREATE TABLE device_types_new (
                type_id INTEGER PRIMARY KEY AUTOINCREMENT,
                type_name TEXT NOT NULL,
                icon TEXT NOT NULL,
                rated_power_w REAL NOT NULL CHECK(rated_power_w>=0),
                UNIQUE(type_name, rated_power_w)
            )""")
            connection.execute("""INSERT INTO device_types_new(type_id,type_name,icon,rated_power_w)
                                  SELECT type_id,type_name,icon,rated_power_w FROM device_types""")
            connection.execute("DROP TABLE device_types")
            connection.execute("ALTER TABLE device_types_new RENAME TO device_types")
            if connection.execute("PRAGMA foreign_key_check").fetchall():
                raise RuntimeError("Device type migration left broken references")
        connection.execute("PRAGMA user_version=5")
        connection.commit()
    except BaseException:
        if connection.in_transaction:
            connection.rollback()
        raise
    finally:
        connection.close()
