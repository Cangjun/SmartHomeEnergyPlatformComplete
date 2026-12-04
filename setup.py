"""Create or explicitly reset the synthetic Smart Home SQLite database."""

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from budgets import save_budget
from database import database
from generator import seed
from schema import migrate


ROOT = Path(__file__).resolve().parent
DB = ROOT / "data" / "smart_home.db"


def build_database(path, days):
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript((ROOT/"sql"/"01_schema.sql").read_text(encoding="utf-8"))
        with connection:
            seed(connection, days)
        connection.executescript((ROOT/"sql"/"02_indexes.sql").read_text(encoding="utf-8"))
    migrate(path)
    # Include a household budget alert alongside device alerts in the teaching dataset.
    with database(path,write=True) as connection:
        save_budget(connection,1,{"limit_kwh":0.25,"warn_ratio":0.8})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=90, help="Number of days of hourly samples")
    parser.add_argument("--database", type=Path, default=DB, help="Path to the SQLite database")
    parser.add_argument("--reset", action="store_true", help="Replace an existing database with demo data")
    args = parser.parse_args()
    if args.days < 1:
        parser.error("--days must be at least 1")
    path = args.database.resolve()
    if path.exists() and not args.reset:
        parser.error("Database already exists. Start with python app.py, or run setup.py --reset to replace it.")
    path.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=path.parent, prefix="smart-home-setup-") as folder:
        staged = Path(folder) / "demo.db"
        build_database(staged, args.days)
        if path.exists():
            with closing(sqlite3.connect(staged)) as source, closing(sqlite3.connect(path)) as destination:
                source.backup(destination)
        else:
            staged.replace(path)
    print(f"Created {path} with {args.days} days of sample data.")


if __name__ == "__main__":
    main()
