from sqlalchemy import func, select

from services.ledger.app import entries


def test_full_synthetic_scenario(system):
    """Three real apps and databases; external HTTP replaced by MockTransport."""
    a = system.account()
    b = system.account("account-test-002")
    assert system.seed(a["id"]).status_code == 201
    payload = {"source_account_id": a["id"], "destination_account_id": b["id"], "amount_minor": 25000, "currency": "RUB"}
    with system.apps["transfers"].test_client() as client:
        first = client.post("/api/v1/transfers", json=payload, headers={"Idempotency-Key": "integration-test-001"})
        assert first.status_code == 201
        assert client.get(f"/api/v1/transfers/{first.json['id']}").json["status"] == "completed"
        second = client.post("/api/v1/transfers", json=payload, headers={"Idempotency-Key": "integration-test-001"})
        assert second.json == first.json
    with system.apps["ledger"].test_client() as client:
        assert client.get(f"/api/v1/accounts/{a['id']}/balance").json["balance_minor"] == 75000
        assert client.get(f"/api/v1/accounts/{b['id']}/balance").json["balance_minor"] == 25000
        pair = client.get(f"/internal/v1/transfer-postings/{first.json['id']}", headers=system.auth).json["entries"]
        assert len(pair) == 2
        assert sum(e["amount_minor"] for e in pair if e["direction"] == "debit") == sum(e["amount_minor"] for e in pair if e["direction"] == "credit")
    with system.apps["ledger"].extensions["engine"].connect() as connection:
        assert connection.scalar(select(func.count()).select_from(entries)) == 4
