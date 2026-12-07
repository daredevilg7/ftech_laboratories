from types import SimpleNamespace

import httpx
import pytest

from common.core import DEMO_TOKEN
from services.accounts.app import create_app as accounts_factory
from services.ledger.app import create_app as ledger_factory
from services.transfers.app import create_app as transfers_factory


@pytest.fixture
def system(tmp_path):
    apps = {}
    state = SimpleNamespace(mode=None, headers=[], post_calls=0)

    def route(req):
        service = req.url.host
        state.headers.append((service, req.url.path, dict(req.headers)))
        posting = service == "ledger" and req.method == "POST"
        if service == "accounts" and state.mode == "accounts_down":
            raise httpx.ConnectError("simulated offline", request=req)
        if service == "ledger" and state.mode == "ledger_down":
            raise httpx.ConnectError("simulated offline", request=req)
        if posting:
            state.post_calls += 1
            if state.mode == "timeout_before_commit":
                raise httpx.ReadTimeout("simulated timeout", request=req)
        with apps[service].test_client() as client:
            response = client.open(req.url.path, method=req.method, data=req.content,
                headers=dict(req.headers))
        if posting and state.mode in ("timeout_after_commit", "failure_after_commit"):
            if state.mode == "timeout_after_commit":
                raise httpx.ReadTimeout("response lost after commit", request=req)
            return httpx.Response(500, json={"error": {"code": "INTERNAL_ERROR"}})
        if posting and state.mode == "invalid_response":
            return httpx.Response(200, json={"status": "maybe"})
        return httpx.Response(response.status_code, content=response.data,
                              headers={"Content-Type": "application/json"})

    transport = httpx.MockTransport(route)
    config = {"TESTING": True, "ACCOUNTS_SERVICE_URL": "http://accounts",
              "LEDGER_SERVICE_URL": "http://ledger", "INTERNAL_API_TOKEN": DEMO_TOKEN,
              "ENABLE_DEMO_SEED": True, "HTTP_TRANSPORT": transport}
    for name, factory in (("accounts", accounts_factory), ("ledger", ledger_factory), ("transfers", transfers_factory)):
        apps[name] = factory({**config, "DATABASE_URL": f"sqlite:///{tmp_path / (name + '.db')}"})

    def account(external="account-test-001", **kwargs):
        with apps["accounts"].test_client() as client:
            response = client.post("/api/v1/accounts", json={"external_id": external,
                "owner_reference": "customer-test-001", "currency": "RUB", **kwargs})
        assert response.status_code == 201, response.json
        return response.json

    def seed(account_id, amount=100000, reference="seed-test-001", curr="RUB"):
        with apps["ledger"].test_client() as client:
            return client.post("/internal/v1/opening-balances", headers={"X-Internal-Token": DEMO_TOKEN},
                json={"account_id": account_id, "amount_minor": amount, "currency": curr, "reference": reference})

    state.apps, state.account, state.seed, state.config = apps, account, seed, config
    state.auth = {"X-Internal-Token": DEMO_TOKEN}
    yield state
    for app in apps.values():
        app.extensions["gateway"].client.close()
        app.extensions["engine"].dispose()


@pytest.fixture
def funded(system):
    system.source = system.account()
    system.destination = system.account("account-test-002")
    assert system.seed(system.source["id"]).status_code == 201
    system.payload = {"source_account_id": system.source["id"],
        "destination_account_id": system.destination["id"], "amount_minor": 25000, "currency": "RUB"}
    system.posting = {"transfer_id": 15, **system.payload}
    return system
