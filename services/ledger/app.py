import httpx
from flask import Blueprint, current_app, request
from sqlalchemy import CheckConstraint, Column, ForeignKey, Integer, MetaData, String, Table, select

from common.core import (MAX_BALANCE, APIError, RemoteError, body, create_base, currency,
                         fail, fingerprint, integer, internal_only, label, log_event,
                         transfer_data, verify_accounts, write)

metadata = MetaData()
operations = Table("operations", metadata,
    Column("id", Integer, primary_key=True),
    Column("operation_key", String(128), nullable=False, unique=True),
    Column("payload", String, nullable=False),
    Column("status", String(10), nullable=False),
    Column("error_code", String(64)),
    CheckConstraint("status IN ('posted','rejected')"),
)
entries = Table("entries", metadata,
    Column("id", Integer, primary_key=True),
    Column("operation_id", ForeignKey("operations.id"), nullable=False, index=True),
    Column("account_id", String(64), nullable=False, index=True),
    Column("direction", String(6), nullable=False),
    Column("amount_minor", Integer, nullable=False),
    Column("currency", String(3), nullable=False),
    CheckConstraint("amount_minor > 0 AND amount_minor <= 1000000000000"),
    CheckConstraint("direction IN ('debit','credit')"),
    CheckConstraint("currency IN ('RUB','USD','EUR')"),
)
api = Blueprint("ledger", __name__)


def balance(connection, account_id, curr):
    # Python integer sum cannot overflow SQLite SUM's signed 64-bit accumulator.
    rows = connection.execute(select(entries.c.direction, entries.c.amount_minor).where(
        entries.c.account_id == str(account_id), entries.c.currency == curr))
    return sum(amount if direction == "credit" else -amount for direction, amount in rows)


def representation(connection, operation, transfer_id=None):
    result = {"operation_id": operation["id"], "status": operation["status"], "entries": []}
    if transfer_id is not None:
        result["transfer_id"] = transfer_id
    if operation["error_code"]:
        result["error"] = {"code": operation["error_code"], "message": "Проводка отклонена"}
    for row in connection.execute(select(entries).where(entries.c.operation_id == operation["id"]).order_by(entries.c.id)).mappings():
        item = dict(row)
        if item["account_id"].isdigit():
            item["account_id"] = int(item["account_id"])
        result["entries"].append(item)
    return result


def lookup(connection, key):
    return connection.execute(select(operations).where(operations.c.operation_key == key)).mappings().first()


@api.before_request
def protect_internal():
    if request.path.startswith("/internal/"):
        internal_only(current_app)


def check_account(account_id):
    try:
        return current_app.extensions["gateway"].account(account_id)
    except RemoteError as error:
        if error.status == 404:
            fail("ACCOUNT_NOT_FOUND", "Счёт не найден", 404)
        fail("ACCOUNTS_UNAVAILABLE", "Accounts временно недоступен", 503)
    except httpx.HTTPError:
        fail("ACCOUNTS_UNAVAILABLE", "Accounts временно недоступен", 503)


@api.get("/api/v1/accounts/<int:account_id>/balance")
def get_balance(account_id):
    account = check_account(account_id)
    with current_app.extensions["engine"].connect() as connection:
        value = balance(connection, account_id, account["currency"])
    return {"account_id": account_id, "currency": account["currency"], "balance_minor": value}


@api.get("/api/v1/accounts/<int:account_id>/entries")
def get_entries(account_id):
    check_account(account_id)
    with current_app.extensions["engine"].connect() as connection:
        result = [dict(row) for row in connection.execute(select(entries).where(
            entries.c.account_id == str(account_id)).order_by(entries.c.id)).mappings()]
    for item in result:
        item["account_id"] = int(item["account_id"])
    return {"account_id": account_id, "entries": result}


def save_pair(connection, operation_id, source, destination, amount, curr):
    for direction, account in (("debit", source), ("credit", destination)):
        connection.execute(entries.insert().values(operation_id=operation_id,
            account_id=str(account), direction=direction, amount_minor=amount, currency=curr))


@api.post("/internal/v1/opening-balances")
def opening():
    if not current_app.config["ENABLE_DEMO_SEED"]:
        fail("DEMO_SEED_DISABLED", "Учебное начисление отключено", 403)
    data = body(("account_id", "amount_minor", "currency", "reference"))
    integer(data["account_id"], "account_id", 2**63 - 1)
    integer(data["amount_minor"], "amount_minor")
    currency(data["currency"])
    label(data["reference"], "reference")
    account = check_account(data["account_id"])
    if account["currency"] != data["currency"]:
        fail("CURRENCY_MISMATCH", "Валюта счёта отличается", 422)
    if account["status"] != "active":
        fail("ACCOUNT_NOT_ACTIVE", "Счёт неактивен", 422)
    key, payload = "opening:" + data["reference"], fingerprint(data)
    with write(current_app.extensions["engine"]) as connection:
        existing = lookup(connection, key)
        if existing:
            if existing["payload"] != payload:
                fail("IDEMPOTENCY_CONFLICT", "Параметры начального остатка изменились", 409)
            return representation(connection, existing), 200
        curr, amount = data["currency"], data["amount_minor"]
        if balance(connection, data["account_id"], curr) + amount > MAX_BALANCE or balance(connection, "system:opening_balance", curr) - amount < -MAX_BALANCE:
            fail("BALANCE_LIMIT", "Превышен предел учебного баланса", 422)
        operation_id = connection.execute(operations.insert().values(operation_key=key, payload=payload, status="posted")).inserted_primary_key[0]
        save_pair(connection, operation_id, "system:opening_balance", data["account_id"], amount, curr)
        result = representation(connection, lookup(connection, key))
    log_event(current_app, "opening_posted", operation_id=operation_id)
    return result, 201


@api.post("/internal/v1/transfer-postings")
def post_transfer():
    data = body(("transfer_id", "source_account_id", "destination_account_id", "amount_minor", "currency"))
    integer(data["transfer_id"], "transfer_id", 2**63 - 1)
    transfer_data(data)
    key, payload = f"transfer:{data['transfer_id']}", fingerprint(data)
    # Return the durable receipt even if Accounts later becomes unavailable.
    with current_app.extensions["engine"].connect() as connection:
        existing = lookup(connection, key)
        if existing:
            if existing["payload"] != payload:
                fail("POSTING_CONFLICT", "transfer_id уже использован с другими параметрами", 409)
            result = representation(connection, existing, data["transfer_id"])
            return result, 200 if existing["status"] == "posted" else 422
    try:
        source, _ = verify_accounts(current_app.extensions["gateway"], data)
    except RemoteError as error:
        if error.status == 404:
            fail("ACCOUNT_NOT_FOUND", "Счёт не найден", 404)
        fail("ACCOUNTS_UNAVAILABLE", "Accounts временно недоступен", 503)
    except httpx.HTTPError:
        fail("ACCOUNTS_UNAVAILABLE", "Accounts временно недоступен", 503)

    with write(current_app.extensions["engine"]) as connection:
        # Recheck under the database write lock: another worker may have committed.
        existing = lookup(connection, key)
        if existing:
            if existing["payload"] != payload:
                fail("POSTING_CONFLICT", "Параметры проводки изменились", 409)
            result = representation(connection, existing, data["transfer_id"])
            return result, 200 if existing["status"] == "posted" else 422
        src = balance(connection, data["source_account_id"], data["currency"])
        dst = balance(connection, data["destination_account_id"], data["currency"])
        amount = data["amount_minor"]
        error_code = None
        if not source["allow_overdraft"] and src < amount:
            error_code = "INSUFFICIENT_FUNDS"
        elif src - amount < -MAX_BALANCE or dst + amount > MAX_BALANCE:
            error_code = "BALANCE_LIMIT"
        operation_id = connection.execute(operations.insert().values(operation_key=key,
            payload=payload, status="rejected" if error_code else "posted", error_code=error_code)).inserted_primary_key[0]
        if not error_code:
            save_pair(connection, operation_id, data["source_account_id"], data["destination_account_id"], amount, data["currency"])
        result = representation(connection, lookup(connection, key), data["transfer_id"])
    log_event(current_app, "transfer_rejected" if error_code else "transfer_posted", transfer_id=data["transfer_id"])
    return result, 422 if error_code else 201


@api.get("/internal/v1/transfer-postings/<int:transfer_id>")
def get_posting(transfer_id):
    with current_app.extensions["engine"].connect() as connection:
        operation = lookup(connection, f"transfer:{transfer_id}")
        if operation is None:
            fail("POSTING_NOT_FOUND", "Результат проводки пока не найден", 404)
        return representation(connection, operation, transfer_id)


def create_app(config=None):
    app = create_base("ledger", config)
    engine = app.extensions["engine"]
    metadata.create_all(engine)
    with write(engine) as connection:
        for table in ("entries", "operations"):
            for action in ("UPDATE", "DELETE"):
                connection.exec_driver_sql(f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT, 'Published ledger data is immutable'); END")
        # A finalized receipt may only have its pair inserted once.
        connection.exec_driver_sql("CREATE TRIGGER IF NOT EXISTS pair_limit BEFORE INSERT ON entries WHEN (SELECT count(*) FROM entries WHERE operation_id=NEW.operation_id) >= 2 OR (SELECT status FROM operations WHERE id=NEW.operation_id) != 'posted' BEGIN SELECT RAISE(ABORT, 'Invalid journal pair'); END")
    app.register_blueprint(api)
    return app
