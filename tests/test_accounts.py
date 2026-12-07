import pytest


def test_create_list_get_and_no_balance_or_personal_fields(system):
    account = system.account()
    assert set(account) == {"id", "external_id", "owner_reference", "currency", "status", "allow_overdraft"}
    assert account["status"] == "active" and account["allow_overdraft"] is False
    with system.apps["accounts"].test_client() as client:
        assert client.get("/api/v1/accounts").json == {"accounts": [account]}
        assert client.get(f"/api/v1/accounts/{account['id']}").json == account
        assert client.get("/api/v1/accounts/999").status_code == 404


def test_duplicate_external_id(system):
    account = system.account()
    with system.apps["accounts"].test_client() as client:
        response = client.post("/api/v1/accounts", json={k: v for k, v in account.items() if k != "id"})
        assert response.status_code == 409


@pytest.mark.parametrize("status", ["blocked", "closed"])
def test_nonactive_account_can_be_read(system, status):
    account = system.account(status=status)
    with system.apps["accounts"].test_client() as client:
        assert client.get(f"/api/v1/accounts/{account['id']}").json["status"] == status


@pytest.mark.parametrize("extra", [
    {"currency": "BTC"}, {"currency": []}, {"status": "deleted"}, {"allow_overdraft": 1},
    {"card_number": "4111111111111111"}, {"owner_reference": "person@example.com"},
])
def test_invalid_fields_rejected(system, extra):
    with system.apps["accounts"].test_client() as client:
        response = client.post("/api/v1/accounts", json={"external_id": "account-test-001",
            "owner_reference": "customer-test-001", "currency": "RUB", **extra})
        assert response.status_code == 400


def test_request_size_and_malformed_json(system):
    with system.apps["accounts"].test_client() as client:
        assert client.post("/api/v1/accounts", data="x" * 17000, content_type="application/json").status_code == 413
        assert client.post("/api/v1/accounts", data="{", content_type="application/json").status_code == 400


def test_health_and_correlation_id(system):
    for app in system.apps.values():
        with app.test_client() as client:
            response = client.get("/health", headers={"X-Correlation-ID": "req-test-001"})
            assert response.status_code == 200
            assert response.headers["X-Correlation-ID"] == "req-test-001"


def test_patch_updates_owner_and_status_but_preserves_account_identity(system):
    account = system.account()
    with system.apps["accounts"].test_client() as client:
        result = client.patch(f"/api/v1/accounts/{account['id']}",
            json={"owner_reference":"customer-test-updated", "status":"blocked"})
        assert result.status_code == 200
        assert result.json == {**account,"owner_reference":"customer-test-updated","status":"blocked"}
        assert client.get(f"/api/v1/accounts/{account['id']}").json == result.json


@pytest.mark.parametrize("patch", [
    {}, {"status":"deleted"}, {"currency":"USD"}, {"external_id":"account-test-new"},
    {"allow_overdraft":True}, {"owner_reference":"person@example.com"},
])
def test_patch_invalid_or_financial_fields_do_not_change_account(system, patch):
    account = system.account()
    with system.apps["accounts"].test_client() as client:
        assert client.patch(f"/api/v1/accounts/{account['id']}", json=patch).status_code == 400
        assert client.get(f"/api/v1/accounts/{account['id']}").json == account


@pytest.mark.parametrize("method", ["patch", "delete"])
def test_account_mutations_return_404_for_missing_account(system, method):
    with system.apps["accounts"].test_client() as client:
        kwargs = {"json":{"status":"blocked"}} if method == "patch" else {}
        assert getattr(client, method)("/api/v1/accounts/999", **kwargs).status_code == 404


def test_delete_closes_account_idempotently_and_preserves_record(system):
    account = system.account()
    with system.apps["accounts"].test_client() as client:
        first = client.delete(f"/api/v1/accounts/{account['id']}")
        second = client.delete(f"/api/v1/accounts/{account['id']}")
        assert first.status_code == second.status_code == 200
        assert first.json == second.json == {**account,"status":"closed"}
        assert client.get(f"/api/v1/accounts/{account['id']}").json == first.json
        assert client.get("/api/v1/accounts").json["accounts"] == [first.json]


@pytest.mark.parametrize("patch", [{"status":"active"}, {"owner_reference":"customer-test-new"}])
def test_closed_account_cannot_be_reopened_or_edited(system, patch):
    account = system.account()
    with system.apps["accounts"].test_client() as client:
        client.delete(f"/api/v1/accounts/{account['id']}")
        response = client.patch(f"/api/v1/accounts/{account['id']}", json=patch)
        assert response.status_code == 409 and response.json["error"]["code"] == "ACCOUNT_CLOSED"


def test_block_unblock_affects_new_transfers_and_preserves_rejected_request(funded):
    with funded.apps["accounts"].test_client() as client:
        assert client.patch("/api/v1/accounts/1", json={"status":"blocked"}).status_code == 200
    with funded.apps["transfers"].test_client() as client:
        response = client.post("/api/v1/transfers", json=funded.payload, headers={"Idempotency-Key":"blocked-test"})
        assert response.status_code == 422 and response.json["error"]["code"] == "ACCOUNT_NOT_ACTIVE"
    assert funded.post_calls == 0
    with funded.apps["accounts"].test_client() as client:
        assert client.patch("/api/v1/accounts/1", json={"status":"active"}).status_code == 200
    with funded.apps["transfers"].test_client() as client:
        original = client.post("/api/v1/transfers", json=funded.payload, headers={"Idempotency-Key":"blocked-test"})
        assert original.status_code == 422
        new = client.post("/api/v1/transfers", json=funded.payload, headers={"Idempotency-Key":"unblocked-test"})
        assert new.status_code == 201 and new.json["status"] == "completed"


def test_closed_account_keeps_money_and_published_entries(funded):
    with funded.apps["ledger"].test_client() as client:
        before = client.get("/api/v1/accounts/1/entries").json
    with funded.apps["accounts"].test_client() as client:
        assert client.delete("/api/v1/accounts/1").json["status"] == "closed"
    with funded.apps["ledger"].test_client() as client:
        assert client.get("/api/v1/accounts/1/balance").json["balance_minor"] == 100000
        assert client.get("/api/v1/accounts/1/entries").json == before
    with funded.apps["transfers"].test_client() as client:
        result = client.post("/api/v1/transfers", json=funded.payload, headers={"Idempotency-Key":"closed-test"})
        assert result.status_code == 422 and result.json["error"]["code"] == "ACCOUNT_NOT_ACTIVE"
