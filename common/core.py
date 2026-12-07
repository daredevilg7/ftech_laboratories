"""Shared infrastructure only. Each service owns its engine and schema."""
import hmac
import json
import os
import re
import uuid
from contextlib import contextmanager
from pathlib import Path

import httpx
from flask import Flask, g, jsonify, request
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import HTTPException

CURRENCIES = {"RUB", "USD", "EUR"}
MAX_AMOUNT = 10**12
MAX_BALANCE = 10**15
DEMO_TOKEN = "lab-internal-only-not-a-secret"


class APIError(Exception):
    def __init__(self, code, message, status=400):
        self.code, self.message, self.status = code, message, status


class RemoteError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code


def fail(code, message, status=400):
    raise APIError(code, message, status)


def integer(value, name, maximum=MAX_AMOUNT):
    if type(value) is not int or not 0 < value <= maximum:
        fail("INVALID_INPUT", f"{name}: ожидается целое число от 1 до {maximum}")
    return value


def currency(value):
    if not isinstance(value, str) or value not in CURRENCIES:
        fail("UNSUPPORTED_CURRENCY", "Поддерживаются RUB, USD, EUR")
    return value


def label(value, name):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}", value):
        fail("INVALID_INPUT", f"{name}: требуется технический идентификатор до 96 символов")
    return value


def body(required, optional=()):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not set(required) <= data.keys() or data.keys() - set(required) - set(optional):
        fail("INVALID_INPUT", "Неверные или лишние поля JSON")
    return data


def transfer_data(data):
    for field in ("source_account_id", "destination_account_id"):
        integer(data.get(field), field, 2**63 - 1)
    integer(data.get("amount_minor"), "amount_minor")
    currency(data.get("currency"))
    if data["source_account_id"] == data["destination_account_id"]:
        fail("SAME_ACCOUNT", "Счета отправителя и получателя должны различаться", 422)
    return data


def fingerprint(data):
    # Store canonical request itself: no hash collision and no float conversion.
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def make_engine(url):
    if not url.startswith("sqlite:///") or url.endswith(":memory:"):
        raise ValueError("Учебная реализация требует файловую SQLite-базу")
    Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 10})

    @event.listens_for(engine, "connect")
    def setup(connection, _):
        connection.isolation_level = None
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=10000")

    @event.listens_for(engine, "begin")
    def begin(connection):
        mode = connection.get_execution_options().get("sqlite_write", False)
        connection.exec_driver_sql("BEGIN IMMEDIATE" if mode else "BEGIN")

    # WAL is persistent; run outside any SQLAlchemy transaction.
    raw = engine.raw_connection()
    try:
        raw.execute("PRAGMA journal_mode=WAL")
    finally:
        raw.close()
    return engine


@contextmanager
def write(engine):
    with engine.connect().execution_options(sqlite_write=True) as connection:
        with connection.begin():
            yield connection


def create_base(name, config=None):
    app = Flask(name)
    app.config.update(
        DATABASE_URL=os.getenv("DATABASE_URL", f"sqlite:///data-local/{name}.db"),
        ACCOUNTS_SERVICE_URL=os.getenv("ACCOUNTS_SERVICE_URL", "http://127.0.0.1:8001"),
        LEDGER_SERVICE_URL=os.getenv("LEDGER_SERVICE_URL", "http://127.0.0.1:8002"),
        REQUEST_TIMEOUT_SECONDS=float(os.getenv("REQUEST_TIMEOUT_SECONDS", "2")),
        INTERNAL_API_TOKEN=os.getenv("INTERNAL_API_TOKEN", DEMO_TOKEN),
        ENABLE_DEMO_SEED=os.getenv("ENABLE_DEMO_SEED", "false").lower() == "true",
        MAX_CONTENT_LENGTH=16 * 1024,
    )
    app.config.update(config or {})
    if not app.config["INTERNAL_API_TOKEN"]:
        raise ValueError("INTERNAL_API_TOKEN cannot be empty")
    if not 0 < app.config["REQUEST_TIMEOUT_SECONDS"] <= 60:
        raise ValueError("REQUEST_TIMEOUT_SECONDS must be in (0, 60]")
    app.extensions["engine"] = make_engine(app.config["DATABASE_URL"])
    app.extensions["gateway"] = Gateway(app.config)
    from common.database_view import register_database_api
    register_database_api(app, name)

    @app.before_request
    def correlate():
        value = request.headers.get("X-Correlation-ID", "")
        g.correlation_id = value if re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", value) else str(uuid.uuid4())

    @app.after_request
    def add_correlation(response):
        response.headers["X-Correlation-ID"] = g.correlation_id
        return response

    @app.get("/health")
    def health():
        with app.extensions["engine"].connect() as connection:
            connection.execute(text("SELECT 1"))
        return {"status": "ok", "service": name}

    @app.errorhandler(APIError)
    def handle_api(error):
        return jsonify(error={"code": error.code, "message": error.message}), error.status

    @app.errorhandler(HTTPException)
    def handle_http(error):
        return jsonify(error={"code": f"HTTP_{error.code}", "message": error.name}), error.code

    @app.errorhandler(SQLAlchemyError)
    def handle_database(error):
        log_event(app, "database_failure")
        return jsonify(error={"code": "DATABASE_UNAVAILABLE", "message": "База временно недоступна"}), 503

    @app.errorhandler(Exception)
    def handle_unexpected(error):
        if app.testing:
            raise error
        log_event(app, "internal_failure")
        return jsonify(error={"code": "INTERNAL_ERROR", "message": "Внутренняя ошибка сервиса"}), 500

    return app


def log_event(app, event_name, **technical_ids):
    app.logger.warning(json.dumps({"event": event_name, "correlation_id": g.correlation_id, **technical_ids}))


def internal_only(app):
    supplied = request.headers.get("X-Internal-Token", "")
    if not hmac.compare_digest(supplied.encode(), app.config["INTERNAL_API_TOKEN"].encode()):
        fail("UNAUTHORIZED", "Требуется внутренний токен", 401)


class Gateway:
    def __init__(self, config):
        self.accounts_url = config["ACCOUNTS_SERVICE_URL"].rstrip("/")
        self.ledger_url = config["LEDGER_SERVICE_URL"].rstrip("/")
        self.token = config["INTERNAL_API_TOKEN"]
        self.client = httpx.Client(timeout=config["REQUEST_TIMEOUT_SECONDS"],
                                   transport=config.get("HTTP_TRANSPORT"), trust_env=False)

    def call(self, method, url, data=None, internal=False):
        headers = {"X-Correlation-ID": g.correlation_id}
        if internal:
            headers["X-Internal-Token"] = self.token
        response = self.client.request(method, url, json=data, headers=headers)
        if not 200 <= response.status_code < 300:
            try:
                code = response.json().get("error", {}).get("code", "UPSTREAM_ERROR")
            except (ValueError, AttributeError):
                code = "UPSTREAM_ERROR"
            raise RemoteError(response.status_code, code)
        try:
            result = response.json()
            if not isinstance(result, dict):
                raise ValueError("Not an object")
            return result
        except ValueError as exc:
            raise httpx.ProtocolError("Invalid upstream response") from exc

    def account(self, account_id):
        return self.call("GET", f"{self.accounts_url}/api/v1/accounts/{account_id}")

    def post(self, data):
        return self.call("POST", f"{self.ledger_url}/internal/v1/transfer-postings", data, True)

    def posting(self, transfer_id):
        return self.call("GET", f"{self.ledger_url}/internal/v1/transfer-postings/{transfer_id}", internal=True)


def verify_accounts(gateway, data):
    accounts = [gateway.account(data[field]) for field in ("source_account_id", "destination_account_id")]
    for account, field in zip(accounts, ("source_account_id", "destination_account_id")):
        if account.get("id") != data[field] or type(account.get("allow_overdraft")) is not bool:
            raise httpx.ProtocolError("Invalid Accounts response")
        if account.get("status") != "active":
            fail("ACCOUNT_NOT_ACTIVE", "Перевод возможен только между активными счетами", 422)
        if account.get("currency") != data["currency"]:
            fail("CURRENCY_MISMATCH", "Валюты счетов и операции должны совпадать", 422)
    return accounts
