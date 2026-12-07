from datetime import datetime, timezone

import httpx
from flask import Blueprint, current_app, request
from sqlalchemy import Boolean, CheckConstraint, Column, ForeignKey, Integer, MetaData, String, Table, select

from common.core import (APIError, RemoteError, body, create_base, fail, fingerprint,
                         label, log_event, transfer_data, verify_accounts, write)

metadata = MetaData()
transfers = Table("transfers", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("idempotency_key", String(96), nullable=False, unique=True),
    Column("payload", String, nullable=False),
    Column("source_account_id", Integer, nullable=False),
    Column("destination_account_id", Integer, nullable=False),
    Column("amount_minor", Integer, nullable=False),
    Column("currency", String(3), nullable=False),
    Column("status", String(12), nullable=False),
    Column("error_code", String(64)),
    Column("posting_started", Boolean, nullable=False, default=False),
    CheckConstraint("status IN ('pending','completed','rejected','unknown')"),
    CheckConstraint("amount_minor > 0 AND amount_minor <= 1000000000000"),
    sqlite_autoincrement=True,
)
audit = Table("status_audit", metadata,
    Column("id", Integer, primary_key=True),
    Column("transfer_id", ForeignKey("transfers.id"), nullable=False),
    Column("from_status", String(12)),
    Column("to_status", String(12), nullable=False),
    Column("error_code", String(64)),
    Column("correlation_id", String(64), nullable=False),
    Column("created_at", String(40), nullable=False),
)
api = Blueprint("transfers", __name__)


def find(connection, transfer_id):
    return connection.execute(select(transfers).where(transfers.c.id == transfer_id)).mappings().first()


def add_audit(connection, transfer_id, old, new, code):
    from flask import g
    connection.execute(audit.insert().values(transfer_id=transfer_id, from_status=old,
        to_status=new, error_code=code, correlation_id=g.correlation_id,
        created_at=datetime.now(timezone.utc).isoformat()))


def transition(transfer_id, state, code=None, before_posting=False):
    with write(current_app.extensions["engine"]) as connection:
        row = find(connection, transfer_id)
        # A late timeout or concurrent request must never overwrite a final result.
        if row["status"] not in ("completed", "rejected") and not (before_posting and row["posting_started"]):
            if row["status"] != state or row["error_code"] != code:
                connection.execute(transfers.update().where(transfers.c.id == transfer_id).values(status=state, error_code=code))
                add_audit(connection, transfer_id, row["status"], state, code)
        result = dict(find(connection, transfer_id))
    log_event(current_app, "transfer_status", transfer_id=transfer_id, status=result["status"])
    return result


def claim_posting(transfer_id):
    with write(current_app.extensions["engine"]) as connection:
        row = find(connection, transfer_id)
        if row["status"] != "pending" or row["posting_started"]:
            return False, dict(row)
        connection.execute(transfers.update().where(transfers.c.id == transfer_id).values(posting_started=True))
        return True, dict(find(connection, transfer_id))


def output(row, created=False, transient=None):
    result = {field: row[field] for field in ("id", "source_account_id", "destination_account_id", "amount_minor", "currency", "status")}
    code = transient or row["error_code"]
    if code:
        result["error"] = {"code": code, "message": {
            "TRANSFER_RESULT_UNKNOWN": "Результат проводки не подтверждён; повторяйте только исходный ключ",
            "INSUFFICIENT_FUNDS": "Недостаточно средств",
            "ACCOUNTS_UNAVAILABLE": "Accounts недоступен; повторите исходный запрос",
        }.get(code, "Перевод отклонён")}
    status = 201 if created else 200
    if row["status"] == "unknown":
        status = 202
    elif row["status"] == "rejected":
        status = 422
    elif transient:
        status = 503
    return result, status


def reconcile(row):
    try:
        result = current_app.extensions["gateway"].posting(row["id"])
        if result.get("transfer_id") != row["id"]:
            return row
        if result.get("status") == "posted":
            return transition(row["id"], "completed")
        if result.get("status") == "rejected":
            return transition(row["id"], "rejected", result.get("error", {}).get("code", "LEDGER_REJECTED"))
    except (httpx.HTTPError, RemoteError):
        pass
    # 404 cannot prove that an in-flight transaction will never commit.
    return row


@api.post("/api/v1/transfers")
def create_transfer():
    data = transfer_data(body(("source_account_id", "destination_account_id", "amount_minor", "currency")))
    key = label(request.headers.get("Idempotency-Key"), "Idempotency-Key")
    payload = fingerprint(data)
    engine = current_app.extensions["engine"]
    with write(engine) as connection:
        row = connection.execute(select(transfers).where(transfers.c.idempotency_key == key)).mappings().first()
        created = row is None
        if row:
            if row["payload"] != payload:
                fail("IDEMPOTENCY_CONFLICT", "Ключ уже использован с другими параметрами", 409)
        else:
            transfer_id = connection.execute(transfers.insert().values(idempotency_key=key, payload=payload, status="pending", **data)).inserted_primary_key[0]
            add_audit(connection, transfer_id, None, "pending", None)
            row = find(connection, transfer_id)
        row = dict(row)
    if row["status"] in ("completed", "rejected"):
        return output(row)
    if row["status"] == "unknown" or row["posting_started"]:
        if row["status"] == "pending":
            row = transition(row["id"], "unknown", "TRANSFER_RESULT_UNKNOWN")
        return output(reconcile(row))
    gateway = current_app.extensions["gateway"]
    try:
        verify_accounts(gateway, data)
    except APIError as error:
        return output(transition(row["id"], "rejected", error.code, before_posting=True))
    except RemoteError as error:
        if error.status == 404:
            return output(transition(row["id"], "rejected", "ACCOUNT_NOT_FOUND", before_posting=True))
        return output(row, transient="ACCOUNTS_UNAVAILABLE")
    except httpx.HTTPError:
        return output(row, transient="ACCOUNTS_UNAVAILABLE")
    claimed, row = claim_posting(row["id"])
    if not claimed:
        if row["status"] == "pending":
            row = transition(row["id"], "unknown", "TRANSFER_RESULT_UNKNOWN")
        return output(reconcile(row) if row["status"] == "unknown" else row)
    try:
        result = gateway.post({"transfer_id": row["id"], **data})
        if result.get("status") != "posted" or result.get("transfer_id") != row["id"]:
            raise httpx.ProtocolError("Unconfirmed posting")
        return output(transition(row["id"], "completed"), created=created)
    except RemoteError as error:
        # Only known deterministic business failures are safe to call rejected.
        if error.status in (400, 404, 422) and error.code in {
            "INSUFFICIENT_FUNDS", "BALANCE_LIMIT", "ACCOUNT_NOT_FOUND",
            "ACCOUNT_NOT_ACTIVE", "CURRENCY_MISMATCH", "SAME_ACCOUNT", "INVALID_INPUT", "UNSUPPORTED_CURRENCY",
        }:
            return output(transition(row["id"], "rejected", error.code))
    except httpx.HTTPError:
        pass
    return output(transition(row["id"], "unknown", "TRANSFER_RESULT_UNKNOWN"))


@api.get("/api/v1/transfers/<int:transfer_id>")
def get_transfer(transfer_id):
    with current_app.extensions["engine"].connect() as connection:
        row = find(connection, transfer_id)
        if row is None:
            fail("TRANSFER_NOT_FOUND", "Перевод не найден", 404)
        row = dict(row)
    if row["status"] == "pending" and row["posting_started"]:
        row = transition(row["id"], "unknown", "TRANSFER_RESULT_UNKNOWN")
    if row["status"] == "unknown":
        row = reconcile(row)
    return output(row)


@api.get("/api/v1/transfers/<int:transfer_id>/audit")
def get_audit(transfer_id):
    with current_app.extensions["engine"].connect() as connection:
        if find(connection, transfer_id) is None:
            fail("TRANSFER_NOT_FOUND", "Перевод не найден", 404)
        return {"transfer_id": transfer_id, "events": [dict(row) for row in connection.execute(
            select(audit).where(audit.c.transfer_id == transfer_id).order_by(audit.c.id)).mappings()]}


def create_app(config=None):
    app = create_base("transfers", config)
    metadata.create_all(app.extensions["engine"])
    app.register_blueprint(api)
    return app
