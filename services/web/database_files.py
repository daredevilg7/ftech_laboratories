"""Temporary user-selected SQLite files, isolated from all service databases."""
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time
import uuid

from flask import Blueprint, current_app, jsonify, request

from common.database_view import inspect_rows, inspect_tables, pagination


def register_file_viewer(app):
    api = Blueprint("database_files", __name__, url_prefix="/database/files")
    storage = tempfile.TemporaryDirectory(prefix="fintech-upload-")
    app.extensions["database_uploads"] = storage

    def uploaded_path(token):
        try:
            if str(uuid.UUID(token)) != token:
                raise ValueError()
        except ValueError:
            raise LookupError("Файл не найден") from None
        folder = Path(storage.name) / token
        path = folder / "database.db"
        if not path.is_file() or time.time() - folder.stat().st_mtime > 3600:
            raise LookupError("Файл больше недоступен; выберите его заново")
        return path

    @api.post("")
    def upload():
        # Expired files are removed opportunistically, not kept as project data.
        for folder in Path(storage.name).iterdir():
            if folder.is_dir() and time.time() - folder.stat().st_mtime > 3600:
                shutil.rmtree(folder)
        files = request.files.getlist("files")
        mains = [file for file in files if file.filename and not file.filename.lower().endswith(("-wal", "-shm"))]
        if len(mains) != 1 or len(files) > 3:
            raise ValueError("Выберите один SQLite-файл и, при необходимости, его -wal и -shm")
        main = mains[0]
        if any(file.filename not in (main.filename, main.filename + "-wal", main.filename + "-shm") for file in files):
            raise ValueError("Файлы -wal и -shm должны относиться к выбранной базе")
        token = str(uuid.uuid4())
        folder = Path(storage.name) / token
        folder.mkdir(mode=0o700)
        try:
            path = folder / "database.db"
            main.save(path)
            with path.open("rb") as stream:
                if stream.read(16) != b"SQLite format 3\x00":
                    raise ValueError("Выбранный файл не является базой SQLite")
            for file in files:
                if file.filename == main.filename + "-wal":
                    file.save(folder / "database.db-wal")
                # SHM is a machine-specific index and is safely reconstructed.
            result = inspect_tables(path)
            return {"id": token, "filename": Path(main.filename).name, **result}, 201
        except Exception:
            shutil.rmtree(folder)
            raise

    @api.get("/<token>/tables")
    def tables(token):
        return inspect_tables(uploaded_path(token))

    @api.get("/<token>/tables/<path:table>")
    def rows(token, table):
        limit, offset = pagination()
        return inspect_rows(uploaded_path(token), table, limit, offset)

    @api.errorhandler(LookupError)
    def missing(error):
        return jsonify(error={"code": "FILE_OR_TABLE_NOT_FOUND", "message": str(error)}), 404

    @api.errorhandler(ValueError)
    def invalid(error):
        return jsonify(error={"code": "INVALID_DATABASE_FILE", "message": str(error)}), 400

    @api.errorhandler(sqlite3.Error)
    def unreadable(error):
        return jsonify(error={"code": "DATABASE_FILE_UNREADABLE", "message": "Не удалось прочитать SQLite. Выберите согласованный снимок или добавьте соответствующий -wal."}), 400

    app.register_blueprint(api)
