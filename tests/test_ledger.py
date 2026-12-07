from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError

from common.core import MAX_BALANCE
from services.ledger.app import balance, create_app, entries, operations


def post(system, payload=None, app=None):
    with (app or system.apps["ledger"]).test_client() as client:
        return client.post("/internal/v1/transfer-postings", json=payload or system.posting, headers=system.auth)


def count(system, table):
    with system.apps["ledger"].extensions["engine"].connect() as connection:
        return connection.scalar(select(func.count()).select_from(table))


def test_opening_double_entry_and_repeat(funded):
    assert count(funded, entries) == 2
    assert funded.seed(funded.source["id"]).status_code == 200
    assert count(funded, entries) == 2
    assert funded.seed(funded.source["id"], amount=1).status_code == 409
    with funded.apps["ledger"].extensions["engine"].connect() as conn:
        assert balance(conn, "system:opening_balance", "RUB") == -100000
        assert balance(conn, funded.source["id"], "RUB") == 100000


def test_transfer_balances_and_equal_sides(funded):
    response = post(funded)
    assert response.status_code == 201
    pair = response.json["entries"]
    assert len(pair) == 2 and {e["direction"] for e in pair} == {"debit", "credit"}
    assert pair[0]["amount_minor"] == pair[1]["amount_minor"] == 25000
    with funded.apps["ledger"].test_client() as client:
        assert client.get("/api/v1/accounts/1/balance").json["balance_minor"] == 75000
        assert client.get("/api/v1/accounts/2/balance").json["balance_minor"] == 25000
        assert len(client.get("/api/v1/accounts/1/entries").json["entries"]) == 2
        assert client.get("/api/v1/accounts/999/balance").status_code == 404


def test_insufficient_funds_creates_no_entries_and_durable_refusal(funded):
    before = count(funded, entries)
    payload = {**funded.posting, "amount_minor": 200000}
    response = post(funded, payload)
    assert response.status_code == 422 and response.json["error"]["code"] == "INSUFFICIENT_FUNDS"
    assert count(funded, entries) == before
    assert funded.seed(1, amount=300000, reference="seed-test-later").status_code == 201
    # Replenishing funds must not turn an already rejected transfer into a posting.
    assert post(funded, payload).status_code == 422
    assert count(funded, entries) == before + 2
    with funded.apps["ledger"].test_client() as client:
        receipt = client.get("/internal/v1/transfer-postings/15", headers=funded.auth)
        assert receipt.json["status"] == "rejected" and receipt.json["entries"] == []


def test_repeat_and_conflict(funded):
    first = post(funded)
    second = post(funded)
    assert first.status_code == 201 and second.status_code == 200
    assert first.json == second.json and count(funded, entries) == 4
    assert post(funded, {**funded.posting, "amount_minor": 1}).status_code == 409


@pytest.mark.parametrize("amount", [0, -1, 1.2, True, "25000", 10**12 + 1, 2**63])
def test_invalid_money(funded, amount):
    assert post(funded, {**funded.posting, "amount_minor": amount}).status_code == 400
    assert count(funded, entries) == 2


def test_mismatched_currency_and_blocked_account(funded):
    assert post(funded, {**funded.posting, "currency": "USD"}).status_code == 422
    blocked = funded.account("account-test-blocked", status="blocked")
    assert post(funded, {**funded.posting, "destination_account_id": blocked["id"]}).status_code == 422
    assert count(funded, entries) == 2


def test_second_insert_failure_rolls_back_first_insert_and_receipt(funded):
    engine = funded.apps["ledger"].extensions["engine"]

    def break_credit(conn, cursor, statement, params, context, many):
        if statement.startswith("INSERT INTO entries") and "credit" in params:
            raise IntegrityError("injected second insert failure", {}, Exception("synthetic"))

    event.listen(engine, "before_cursor_execute", break_credit)
    try:
        response = post(funded)
        assert response.status_code == 503
        assert "synthetic" not in response.get_data(as_text=True)
    finally:
        event.remove(engine, "before_cursor_execute", break_credit)
    assert count(funded, entries) == 2
    assert count(funded, operations) == 1
    # Same transfer_id can be safely processed after rollback.
    assert post(funded).status_code == 201


@pytest.mark.parametrize("table", [entries, operations])
@pytest.mark.parametrize("mutation", ["update", "delete"])
def test_published_rows_immutable(funded, table, mutation):
    with pytest.raises(IntegrityError):
        with funded.apps["ledger"].extensions["engine"].begin() as connection:
            statement = table.delete() if mutation == "delete" else table.update().values(id=100)
            connection.execute(statement)


@pytest.mark.parametrize("same_id", [False, True])
def test_concurrent_writers_on_independent_engines_no_overspend(funded, same_id):
    # Two app instances share only Ledger's own file, like separate WSGI workers.
    second = create_app({**funded.config, "DATABASE_URL": funded.apps["ledger"].config["DATABASE_URL"]})
    barrier = Barrier(2)

    def worker(index):
        barrier.wait(timeout=5)
        payload = {**funded.posting, "amount_minor": 80000, "transfer_id": 15 if same_id else 15 + index}
        response = post(funded, payload, [funded.apps["ledger"], second][index])
        return response.status_code

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, (0, 1)))
        assert sorted(results) == ([200, 201] if same_id else [201, 422])
        assert count(funded, entries) == 4
        with funded.apps["ledger"].extensions["engine"].connect() as connection:
            assert balance(connection, 1, "RUB") == 20000
    finally:
        second.extensions["gateway"].client.close()
        second.extensions["engine"].dispose()


def test_overdraft_is_read_from_accounts(system):
    system.account(allow_overdraft=True)
    system.account("account-test-002")
    system.posting = {"transfer_id": 1, "source_account_id": 1, "destination_account_id": 2, "amount_minor": 100, "currency": "RUB"}
    assert post(system).status_code == 201
    with system.apps["ledger"].extensions["engine"].connect() as connection:
        assert balance(connection, 1, "RUB") == -100


def test_internal_token_and_seed_switch(funded):
    with funded.apps["ledger"].test_client() as client:
        assert client.post("/internal/v1/transfer-postings", json=funded.posting).status_code == 401
        assert client.get("/internal/v1/transfer-postings/15").status_code == 401
        assert client.get("/internal/v1/transfer-postings/999", headers=funded.auth).status_code == 404
    funded.apps["ledger"].config["ENABLE_DEMO_SEED"] = False
    assert funded.seed(1).status_code == 403


def test_account_service_unavailable_before_posting(funded):
    funded.mode = "accounts_down"
    assert post(funded).status_code == 503
    assert count(funded, entries) == 2
