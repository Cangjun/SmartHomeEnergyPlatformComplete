"""Shared SQLite connection and transaction handling."""

import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime


class RequestError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


@contextmanager
def database(path, *, write=False):
    with closing(sqlite3.connect(path, timeout=5)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield connection
            if write:
                connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise


def rows(connection, sql, parameters=()):
    return [dict(row) for row in connection.execute(sql, parameters)]


def now():
    return datetime.now().isoformat(" ", timespec="seconds")


def integer(value, label, *, minimum=1, maximum=2**63-1):
    try:
        result = int(str(value))
    except (TypeError, ValueError):
        raise RequestError(f"{label} must be an integer") from None
    if not minimum <= result <= maximum:
        raise RequestError(f"{label} is outside the supported range")
    return result


def text(value, label, limit=120):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
        raise RequestError(f"{label} must contain 1 to {limit} characters")
    return value.strip()


def page_window(connection, count_sql, params, query, size=20):
    requested = integer(query.get("page", ["1"])[0], "Page")
    total = connection.execute(count_sql, params).fetchone()[0]
    pages = max(1, (total + size - 1) // size)
    page = min(requested, pages)
    return {"page": page, "pages": pages, "total": total}, (size, (page - 1) * size)


def execute_scene(connection, home_id, scene_id, user_id):
    scene = connection.execute(
        "SELECT published FROM scenes WHERE scene_id = ? AND home_id = ?", (scene_id, home_id)
    ).fetchone()
    if scene is None:
        raise RequestError("Scene is outside the selected home", 403)
    if not scene["published"]:
        raise RequestError("This scene is unpublished", 409)
    actions = connection.execute(
        """SELECT a.device_id, a.target_status, d.connection_status, d.enabled, r.home_id
           FROM scene_actions a JOIN devices d USING(device_id) JOIN rooms r USING(room_id)
           WHERE a.scene_id = ? ORDER BY a.action_no""", (scene_id,)
    ).fetchall()
    if any(action["home_id"] != home_id for action in actions):
        raise RequestError("A scene action targets a different home", 409)
    if any(not action["enabled"] for action in actions):
        raise RequestError("A scene action targets a disabled device", 409)
    if any(action["connection_status"] == "OFFLINE" for action in actions):
        raise RequestError("A scene action targets an offline device", 409)
    connection.executemany("UPDATE devices SET power_state=? WHERE device_id=?", [
        (action["target_status"], action["device_id"]) for action in actions
    ])
    connection.execute(
        "INSERT INTO scene_runs(scene_id,executed_by,executed_at,result) VALUES(?,?,?,'SUCCESS')",
        (scene_id, user_id, now()),
    )
    return len(actions)
