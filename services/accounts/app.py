from flask import Blueprint, current_app
from sqlalchemy import Boolean, CheckConstraint, Column, Integer, MetaData, String, Table, select
from sqlalchemy.exc import IntegrityError

from common.core import body, create_base, currency, fail, integer, label, write

metadata = MetaData()
accounts = Table("accounts", metadata,
    Column("id", Integer, primary_key=True),
    Column("external_id", String(96), nullable=False, unique=True),
    Column("owner_reference", String(96), nullable=False),
    Column("currency", String(3), nullable=False),
    Column("status", String(10), nullable=False),
    Column("allow_overdraft", Boolean, nullable=False),
    CheckConstraint("status IN ('active','blocked','closed')"),
    CheckConstraint("currency IN ('RUB','USD','EUR')"),
)
api = Blueprint("accounts", __name__)


def validate_owner(value):
    owner = label(value, "owner_reference")
    if not owner.startswith(("customer-test-", "test-", "demo-")):
        fail("SYNTHETIC_DATA_ONLY", "Используйте синтетическую ссылку customer-test-*, test-* или demo-*")


def find_account(connection, account_id):
    integer(account_id, "account_id", 2**63 - 1)
    row = connection.execute(select(accounts).where(accounts.c.id == account_id)).mappings().first()
    if row is None:
        fail("ACCOUNT_NOT_FOUND", "Счёт не найден", 404)
    return dict(row)


@api.get("/api/v1/accounts")
def listing():
    with current_app.extensions["engine"].connect() as connection:
        return {"accounts": [dict(row) for row in connection.execute(select(accounts).order_by(accounts.c.id)).mappings()]}


@api.get("/api/v1/accounts/<int:account_id>")
def get_account(account_id):
    with current_app.extensions["engine"].connect() as connection:
        return find_account(connection, account_id)


@api.post("/api/v1/accounts")
def create_account():
    data = body(("external_id", "owner_reference", "currency"), ("status", "allow_overdraft"))
    label(data["external_id"], "external_id")
    validate_owner(data["owner_reference"])
    currency(data["currency"])
    data.setdefault("status", "active")
    data.setdefault("allow_overdraft", False)
    if data["status"] not in ("active", "blocked", "closed") or type(data["allow_overdraft"]) is not bool:
        fail("INVALID_INPUT", "Неверный статус или allow_overdraft")
    try:
        with write(current_app.extensions["engine"]) as connection:
            account_id = connection.execute(accounts.insert().values(**data)).inserted_primary_key[0]
    except IntegrityError:
        fail("DUPLICATE_EXTERNAL_ID", "external_id уже существует", 409)
    return {"id": account_id, **data}, 201


@api.patch("/api/v1/accounts/<int:account_id>")
def update_account(account_id):
    data = body((), ("owner_reference", "status"))
    if not data:
        fail("INVALID_INPUT", "Укажите owner_reference или status")
    if "owner_reference" in data:
        validate_owner(data["owner_reference"])
    if "status" in data and data["status"] not in ("active", "blocked", "closed"):
        fail("INVALID_INPUT", "Допустимые статусы: active, blocked, closed")
    with write(current_app.extensions["engine"]) as connection:
        account = find_account(connection, account_id)
        if account["status"] == "closed" and any(account[key] != value for key, value in data.items()):
            fail("ACCOUNT_CLOSED", "Закрытый счёт нельзя изменять или открывать заново", 409)
        connection.execute(accounts.update().where(accounts.c.id == account_id).values(**data))
        return find_account(connection, account_id)


@api.delete("/api/v1/accounts/<int:account_id>")
def close_account(account_id):
    # Logical deletion preserves account identifiers and all financial history.
    with write(current_app.extensions["engine"]) as connection:
        find_account(connection, account_id)
        connection.execute(accounts.update().where(accounts.c.id == account_id).values(status="closed"))
        return find_account(connection, account_id)


def create_app(config=None):
    app = create_base("accounts", config)
    metadata.create_all(app.extensions["engine"])
    app.register_blueprint(api)
    return app
