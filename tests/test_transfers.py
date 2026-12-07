from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import func, select

from services.ledger.app import entries
from services.transfers.app import transfers


def send(system, payload=None, key="transfer-request-test-001"):
    with system.apps["transfers"].test_client() as client:
        return client.post("/api/v1/transfers", json=payload or system.payload,
            headers={"Idempotency-Key": key, "X-Correlation-ID": "req-test-defense"})


def test_success_idempotency_conflict_audit_and_correlation(funded):
    funded.headers.clear()
    first = send(funded)
    assert first.status_code == 201 and first.json["status"] == "completed"
    second = send(funded)
    assert second.status_code == 200 and second.json == first.json
    assert funded.post_calls == 1
    assert send(funded, {**funded.payload, "amount_minor": 1}).status_code == 409
    with funded.apps["transfers"].test_client() as client:
        assert client.get("/api/v1/transfers/1").json == first.json
        assert client.get("/api/v1/transfers/999").status_code == 404
        audit = client.get("/api/v1/transfers/1/audit").json["events"]
        assert [e["to_status"] for e in audit] == ["pending", "completed"]
        assert all(e["correlation_id"] == "req-test-defense" for e in audit)
    assert funded.headers
    assert all(headers["x-correlation-id"] == "req-test-defense" for _, _, headers in funded.headers)


@pytest.mark.parametrize("status", ["blocked", "closed"])
def test_inactive_account(funded, status):
    account = funded.account("account-test-inactive", status=status)
    response = send(funded, {**funded.payload, "destination_account_id": account["id"]})
    assert response.status_code == 422 and response.json["error"]["code"] == "ACCOUNT_NOT_ACTIVE"
    assert funded.post_calls == 0


def test_nonexistent_account(funded):
    response = send(funded, {**funded.payload, "destination_account_id": 999})
    assert response.status_code == 422 and response.json["error"]["code"] == "ACCOUNT_NOT_FOUND"


def test_same_account(funded):
    response = send(funded, {**funded.payload, "destination_account_id": 1})
    assert response.status_code == 422 and response.json["error"]["code"] == "SAME_ACCOUNT"


def test_cross_currency(funded):
    account = funded.account("account-test-usd", currency="USD")
    response = send(funded, {**funded.payload, "destination_account_id": account["id"]})
    assert response.status_code == 422 and response.json["error"]["code"] == "CURRENCY_MISMATCH"


def test_insufficient_funds(funded):
    response = send(funded, {**funded.payload, "amount_minor": 200000})
    assert response.status_code == 422 and response.json["status"] == "rejected"
    assert response.json["error"]["code"] == "INSUFFICIENT_FUNDS"
    with funded.apps["ledger"].extensions["engine"].connect() as connection:
        assert connection.scalar(select(func.count()).select_from(entries)) == 2


@pytest.mark.parametrize("mode", ["timeout_after_commit", "failure_after_commit"])
def test_unknown_then_reconcile_after_committed_posting(funded, mode):
    funded.mode = mode
    first = send(funded)
    assert first.status_code == 202 and first.json["status"] == "unknown"
    assert first.json["error"]["code"] == "TRANSFER_RESULT_UNKNOWN"
    funded.mode = None
    with funded.apps["transfers"].test_client() as client:
        result = client.get("/api/v1/transfers/1")
        assert result.json["status"] == "completed"
        assert [e["to_status"] for e in client.get("/api/v1/transfers/1/audit").json["events"]] == ["pending", "unknown", "completed"]
    assert send(funded).json["status"] == "completed"
    assert funded.post_calls == 1


def test_404_after_timeout_remains_unknown_and_never_posts_new_id(funded):
    funded.mode = "timeout_before_commit"
    response = send(funded)
    assert response.status_code == 202
    funded.mode = None
    again = send(funded)
    assert again.json["status"] == "unknown" and again.json["id"] == response.json["id"]
    assert funded.post_calls == 1


def test_lost_rejection_response_is_reconciled_as_rejected(funded):
    funded.mode = "timeout_after_commit"
    response = send(funded, {**funded.payload, "amount_minor": 200000})
    assert response.status_code == 202 and response.json["status"] == "unknown"
    funded.mode = None
    with funded.apps["transfers"].test_client() as client:
        recovered = client.get("/api/v1/transfers/1").json
        assert recovered["status"] == "rejected"
        assert recovered["error"]["code"] == "INSUFFICIENT_FUNDS"


def test_accounts_unavailable_remains_pending_and_retry_succeeds(funded):
    funded.mode = "accounts_down"
    first = send(funded)
    assert first.status_code == 503 and first.json["status"] == "pending"
    assert funded.post_calls == 0
    funded.mode = None
    assert send(funded).json["status"] == "completed"


@pytest.mark.parametrize("mode", ["ledger_down", "invalid_response"])
def test_ledger_unavailable_or_invalid_response_is_unknown(funded, mode):
    funded.mode = mode
    response = send(funded)
    assert response.status_code == 202 and response.json["status"] == "unknown"


@pytest.mark.parametrize("amount", [0, -5, 25.0, True, 2**63, "100"])
def test_bad_amount(funded, amount):
    assert send(funded, {**funded.payload, "amount_minor": amount}).status_code == 400


def test_missing_key(funded):
    with funded.apps["transfers"].test_client() as client:
        assert client.post("/api/v1/transfers", json=funded.payload).status_code == 400


def test_concurrent_same_key_posts_once(funded):
    barrier = Barrier(2)

    def worker(_):
        barrier.wait(timeout=5)
        return send(funded).json

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, (0, 1)))
    assert results[0]["id"] == results[1]["id"]
    assert funded.post_calls == 1
    with funded.apps["transfers"].test_client() as client:
        assert client.get("/api/v1/transfers/1").json["status"] == "completed"
    with funded.apps["ledger"].extensions["engine"].connect() as connection:
        assert connection.scalar(select(func.count()).select_from(entries)) == 4


def test_crash_after_ledger_commit_recovers_pending(funded, monkeypatch):
    import services.transfers.app as module
    original = module.transition

    def crash(transfer_id, status, *args, **kwargs):
        if status == "completed":
            raise RuntimeError("simulated process crash before updating Transfers")
        return original(transfer_id, status, *args, **kwargs)

    monkeypatch.setattr(module, "transition", crash)
    with pytest.raises(RuntimeError, match="simulated process crash"):
        send(funded)
    monkeypatch.setattr(module, "transition", original)
    with funded.apps["transfers"].test_client() as client:
        assert client.get("/api/v1/transfers/1").json["status"] == "completed"
    assert funded.post_calls == 1
