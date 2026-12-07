from io import BytesIO
from pathlib import Path
import sqlite3

import pytest

from common.database_view import inspect_rows, readonly
from tests.test_web import web


def database_bytes(tmp_path, count=3, filename="sample.db"):
    path = tmp_path / filename
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY, value TEXT, empty TEXT, large INTEGER)")
        connection.executemany("INSERT INTO sample(value, empty, large) VALUES (?, NULL, ?)",
            [(f"row-{i}", 2**63-1) for i in range(count)])
    return path.read_bytes()


@pytest.mark.parametrize("service,names", [
    ("accounts", {"accounts"}), ("ledger", {"operations", "entries"}),
    ("transfers", {"transfers", "status_audit"}),
])
def test_service_inspector_only_owns_its_tables(system, service, names):
    with system.apps[service].test_client() as client:
        assert client.get("/internal/v1/database/tables").status_code == 401
        result = client.get("/internal/v1/database/tables", headers=system.auth)
        assert result.status_code == 200
        assert {t["name"] for t in result.json["tables"]} == names
        foreign = "accounts" if service != "accounts" else "entries"
        assert client.get(f"/internal/v1/database/tables/{foreign}", headers=system.auth).status_code == 404
        assert client.post("/internal/v1/database/tables", headers=system.auth).status_code == 405


def test_inspection_does_not_change_or_lock_future_financial_writes(funded):
    with funded.apps["ledger"].test_client() as client:
        result = client.get("/internal/v1/database/tables/entries?limit=1&offset=1", headers=funded.auth)
        assert result.status_code == 200 and len(result.json["rows"]) == 1
        assert result.json["total"] == 2 and result.json["offset"] == 1
        assert {c["name"] for c in result.json["columns"]} >= {"id", "amount_minor", "direction"}
        posted = client.post("/internal/v1/transfer-postings", headers=funded.auth, json=funded.posting)
        assert posted.status_code == 201
        refreshed = client.get("/internal/v1/database/tables/entries", headers=funded.auth)
        assert refreshed.json["total"] == 4


@pytest.mark.parametrize("query", ["limit=0", "limit=101", "offset=-1", "limit=abc", "offset=1000000001"])
def test_inspection_pagination_is_bounded(system, query):
    with system.apps["accounts"].test_client() as client:
        response = client.get(f"/internal/v1/database/tables/accounts?{query}", headers=system.auth)
        assert response.status_code == 400


def test_readonly_connection_rejects_mutations(tmp_path):
    path = tmp_path / "readonly.db"
    path.write_bytes(database_bytes(tmp_path, filename="source.db"))
    with readonly(path) as connection:
        with pytest.raises(sqlite3.OperationalError):
            connection.execute("DELETE FROM sample")
    assert inspect_rows(path, "sample")["total"] == 3


def test_live_snapshot_contains_committed_wal_without_stopping_service(funded, tmp_path):
    # Keep another connection open so the WAL is not checkpointed on last close.
    path = funded.apps["ledger"].extensions["engine"].url.database
    writer = sqlite3.connect(path)
    try:
        with funded.apps["ledger"].test_client() as client:
            assert client.post("/internal/v1/transfer-postings", headers=funded.auth, json=funded.posting).status_code == 201
            response = client.get("/internal/v1/database/snapshot", headers=funded.auth)
            assert response.status_code == 200
            saved = tmp_path / "snapshot.db"
            saved.write_bytes(response.data)
            with sqlite3.connect(saved) as snapshot:
                assert snapshot.execute("SELECT count(*) FROM entries").fetchone()[0] == 4
                assert snapshot.execute("SELECT sum(CASE direction WHEN 'credit' THEN amount_minor ELSE -amount_minor END) FROM entries").fetchone()[0] == 0
            assert client.get("/health").status_code == 200
    finally:
        writer.close()


def test_web_proxies_live_tables_and_snapshot_without_mounting_databases(web, system):
    app, observed = web
    system.account()
    with app.test_client() as client:
        headers = {"X-Lab-UI":"1"}
        tables = client.get("/bridge/accounts/internal/v1/database/tables", headers=headers)
        assert tables.status_code == 200 and tables.json["tables"][0]["row_count"] == 1
        rows = client.get("/bridge/accounts/internal/v1/database/tables/accounts?limit=1&offset=1", headers=headers)
        assert rows.status_code == 200 and rows.json["rows"] == [] and rows.json["total"] == 1
        snapshot = client.get("/bridge/accounts/internal/v1/database/snapshot", headers=headers)
        assert snapshot.status_code == 200 and snapshot.data.startswith(b"SQLite format 3\x00")
        assert client.get("/database").status_code == 200
    assert "engine" not in app.extensions
    assert observed[-1].headers["X-Internal-Token"] == system.auth["X-Internal-Token"]


def test_upload_sqlite_and_page_rows_preserving_large_integers(web, tmp_path):
    app, _ = web
    data = database_bytes(tmp_path, 120)
    assert len(data) > 0
    with app.test_client() as client:
        headers = {"X-Lab-UI":"1"}
        response = client.post("/database/files", headers=headers, data={"files":(BytesIO(data),"sample.db")})
        assert response.status_code == 201
        token = response.json["id"]
        assert response.json["tables"][0]["row_count"] == 120
        rows = client.get(f"/database/files/{token}/tables/sample?limit=50&offset=100", headers=headers)
        assert rows.status_code == 200 and len(rows.json["rows"]) == 20
        assert rows.json["rows"][0][2] is None
        assert rows.json["rows"][0][3] == str(2**63-1)
        assert client.get(f"/database/files/{token}/tables/sample%22%3BDROP%20TABLE%20sample", headers=headers).status_code == 404
        assert client.get(f"/database/files/{token}/tables/sample?limit=0", headers=headers).status_code == 400


def test_upload_invalid_and_foreign_origin_rejected(web):
    app, _ = web
    with app.test_client() as client:
        assert client.post("/database/files", data={"files":(BytesIO(b"no"),"a.db")}).status_code == 403
        headers = {"X-Lab-UI":"1"}
        invalid = client.post("/database/files", headers=headers, data={"files":(BytesIO(b"not a database"),"a.db")})
        assert invalid.status_code == 400
        assert client.post("/database/files", headers={**headers,"Origin":"https://example.com"}).status_code == 403
        assert client.get("/database/files/not-a-token/tables", headers=headers).status_code == 404


def test_upload_can_exceed_api_json_limit_without_relaxing_api_limit(web, tmp_path):
    app, _ = web
    data = database_bytes(tmp_path, count=1500)
    assert len(data) > 16 * 1024
    with app.test_client() as client:
        headers = {"X-Lab-UI":"1"}
        uploaded = client.post("/database/files", headers=headers, data={"files":(BytesIO(data),"large.db")})
        assert uploaded.status_code == 201 and uploaded.json["tables"][0]["row_count"] == 1500
        assert client.post("/bridge/accounts/api/v1/accounts", headers=headers,
            content_type="application/json", data="x" * 17000).status_code == 413


def test_upload_wal_includes_new_rows_and_does_not_modify_original(web, tmp_path):
    app, _ = web
    path = tmp_path / "wal.db"
    source = sqlite3.connect(path)
    try:
        source.execute("PRAGMA journal_mode=WAL")
        source.execute("PRAGMA wal_autocheckpoint=0")
        source.execute("CREATE TABLE live (id INTEGER PRIMARY KEY, value TEXT)")
        source.commit()
        source.execute("INSERT INTO live VALUES (1, 'committed in WAL')")
        source.commit()
        with app.test_client() as client:
            response = client.post("/database/files", headers={"X-Lab-UI":"1"}, data={"files":[
                (BytesIO(path.read_bytes()),"wal.db"),
                (BytesIO(Path(str(path)+"-wal").read_bytes()),"wal.db-wal"),
            ]})
            assert response.status_code == 201
            assert response.json["tables"][0]["row_count"] == 1
        assert source.execute("SELECT value FROM live").fetchone()[0] == "committed in WAL"
    finally:
        source.close()
