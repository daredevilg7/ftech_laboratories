"""Bounded, read-only SQLite inspection and consistent online snapshots."""
import math
from pathlib import Path
import sqlite3
import tempfile
import time
from contextlib import contextmanager

from flask import Blueprint, current_app, request, Response, jsonify

TABLES = {"accounts": ("accounts",), "ledger": ("operations", "entries"),
          "transfers": ("transfers", "status_audit")}
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024


def identifier(name):
    return '"' + name.replace('"', '""') + '"'


@contextmanager
def readonly(path):
    # Never use immutable=1 on a live WAL database: that would ignore its WAL.
    connection = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
    deadline = time.monotonic() + 5
    connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
    try:
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        yield connection
    finally:
        connection.close()


def table_names(connection, allowed=None):
    names = [r[0] for r in connection.execute(
        "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name LIMIT 101")]
    if allowed is not None:
        names = [name for name in names if name in allowed]
    if len(names) > 100:
        raise ValueError("В базе более 100 таблиц; выберите меньшую учебную базу")
    return names


def columns(connection, table):
    return [{"name": row[1], "type": row[2], "not_null": bool(row[3]), "primary_key": bool(row[5])}
            for row in connection.execute(f"PRAGMA table_info({identifier(table)})")]


def inspect_tables(path, allowed=None):
    with readonly(path) as connection:
        result = []
        for name in table_names(connection, allowed):
            result.append({"name": name, "columns": columns(connection, name),
                "row_count": connection.execute(f"SELECT count(*) FROM {identifier(name)}").fetchone()[0]})
        return {"tables": result}


def display_value(value):
    if isinstance(value, bytes):
        suffix = f"… ({len(value)} bytes)" if len(value) > 128 else ""
        return "0x" + value[:128].hex() + suffix
    if isinstance(value, int) and abs(value) > 2**53 - 1:
        return str(value)  # Preserve exact values in JavaScript.
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, str) and len(value) > 8192:
        return value[:8192] + f"… ({len(value)} символов)"
    return value


def inspect_rows(path, table, limit=50, offset=0, allowed=None):
    if not 1 <= limit <= 100 or not 0 <= offset <= 10**9:
        raise ValueError("limit: 1-100; offset: 0-1000000000")
    with readonly(path) as connection:
        if table not in table_names(connection, allowed):
            raise LookupError("Таблица не найдена")
        info = columns(connection, table)
        # Explicit column selection avoids hidden/generated fields and preserves order.
        names = ", ".join(identifier(c["name"]) for c in info)
        if not names:
            raise ValueError("У таблицы нет доступных столбцов")
        primary = [identifier(c["name"]) for c in info if c["primary_key"]]
        order = " ORDER BY " + ", ".join(primary) if primary else ""
        total = connection.execute(f"SELECT count(*) FROM {identifier(table)}").fetchone()[0]
        rows = connection.execute(f"SELECT {names} FROM {identifier(table)}{order} LIMIT ? OFFSET ?", (limit, offset)).fetchall()
        return {"table": table, "columns": info, "rows": [[display_value(v) for v in row] for row in rows],
                "total": total, "limit": limit, "offset": offset}


def snapshot(path):
    deadline = time.monotonic() + 5

    def progress(status, remaining, total):
        if time.monotonic() > deadline:
            raise TimeoutError("Не удалось получить снимок за отведённое время")
        if total * 4096 > MAX_SNAPSHOT_BYTES * 16:
            raise ValueError("База слишком велика для учебной выгрузки")

    with tempfile.TemporaryDirectory(prefix="fintech-snapshot-") as directory:
        destination = Path(directory) / "snapshot.db"
        with readonly(path) as source:
            target = sqlite3.connect(destination)
            try:
                source.backup(target, pages=128, progress=progress, sleep=0.01)
            finally:
                target.close()
        if destination.stat().st_size > MAX_SNAPSHOT_BYTES:
            raise ValueError("Снимок превышает 64 МиБ")
        return destination.read_bytes()


def pagination():
    try:
        return int(request.args.get("limit", "50")), int(request.args.get("offset", "0"))
    except ValueError:
        raise ValueError("limit и offset должны быть целыми числами") from None


def register_database_api(app, name):
    from common.core import internal_only
    api = Blueprint("database_inspection", __name__, url_prefix="/internal/v1/database")

    @api.before_request
    def protect():
        internal_only(current_app)

    def own_path():
        # The path is from this service's own engine, never a client parameter.
        return current_app.extensions["engine"].url.database

    @api.get("/tables")
    def tables():
        return inspect_tables(own_path(), TABLES[name])

    @api.get("/tables/<path:table>")
    def rows(table):
        limit, offset = pagination()
        return inspect_rows(own_path(), table, limit, offset, TABLES[name])

    @api.get("/snapshot")
    def download():
        data = snapshot(own_path())
        return Response(data, mimetype="application/vnd.sqlite3", headers={
            "Content-Disposition": f'attachment; filename="{name}.db"'})

    @api.errorhandler(LookupError)
    def missing(error):
        return jsonify(error={"code": "TABLE_NOT_FOUND", "message": "Таблица не найдена"}), 404

    @api.errorhandler(ValueError)
    def invalid(error):
        return jsonify(error={"code": "INVALID_DATABASE_REQUEST", "message": str(error)}), 400

    @api.errorhandler(sqlite3.Error)
    @api.errorhandler(TimeoutError)
    def unavailable(error):
        return jsonify(error={"code": "DATABASE_VIEW_UNAVAILABLE", "message": "Не удалось прочитать базу; повторите запрос"}), 503

    app.register_blueprint(api)
