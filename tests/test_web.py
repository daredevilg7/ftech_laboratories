import httpx
import pytest

from common.core import DEMO_TOKEN
from services.web.app import create_app


@pytest.fixture
def web(system):
    observed = []

    def route(req):
        observed.append(req)
        with system.apps[req.url.host].test_client() as client:
            result = client.open(req.url.path, query_string=req.url.query.decode(),
                                 method=req.method, data=req.content, headers=dict(req.headers))
        return httpx.Response(result.status_code, content=result.data, headers=dict(result.headers))

    app = create_app({"TESTING": True, "ACCOUNTS_SERVICE_URL": "http://accounts",
        "LEDGER_SERVICE_URL": "http://ledger", "TRANSFERS_SERVICE_URL": "http://transfers",
        "HTTP_TRANSPORT": httpx.MockTransport(route)})
    yield app, observed
    app.extensions["http"].close()


def test_web_page_has_no_token_and_no_database(web):
    app, _ = web
    assert "engine" not in app.extensions
    with app.test_client() as client:
        response = client.get("/")
        assert response.status_code == 200
        assert "Методы API" in response.get_data(as_text=True)
        assert DEMO_TOKEN not in response.get_data(as_text=True)
        assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
        assert client.get("/assets/app.js").status_code == 200


def test_web_requires_custom_header_and_same_origin(web):
    app, observed = web
    with app.test_client() as client:
        assert client.post("/bridge/accounts/api/v1/accounts", json={}).status_code == 403
        assert client.post("/bridge/accounts/api/v1/accounts", json={}, headers={"X-Lab-UI":"1", "Origin":"https://example.com"}).status_code == 403
        assert client.post("/bridge/accounts/api/v1/accounts", json={}, headers={"X-Lab-UI":"1", "Origin":"null"}).status_code == 403
    assert observed == []


@pytest.mark.parametrize("path,method", [
    ("/bridge/other/health", "get"), ("/bridge/accounts/admin", "get"),
    ("/bridge/ledger/api/v1/accounts/1/balance", "post"),
    ("/bridge/accounts/http://example.com", "get"),
])
def test_web_proxy_has_fixed_route_allowlist(web, path, method):
    app, observed = web
    with app.test_client() as client:
        assert getattr(client, method)(path, headers={"X-Lab-UI":"1"}).status_code == 404
    assert observed == []


def test_web_preserves_business_errors(web, system):
    app, _ = web
    with app.test_client() as client:
        response = client.get("/bridge/accounts/api/v1/accounts/999", headers={"X-Lab-UI":"1"})
        assert response.status_code == 404 and response.json["error"]["code"] == "ACCOUNT_NOT_FOUND"


def test_web_full_http_workflow_injects_token_and_preserves_key(web, system):
    app, observed = web
    headers = {"X-Lab-UI":"1", "Origin":"http://localhost", "X-Correlation-ID":"req-test-web"}
    with app.test_client() as client:
        for i in (1, 2):
            result = client.post("/bridge/accounts/api/v1/accounts", headers=headers,
                json={"external_id":f"account-test-web-{i}","owner_reference":"customer-test-web","currency":"RUB"})
            assert result.status_code == 201
        seed = client.post("/bridge/ledger/internal/v1/opening-balances", headers=headers,
            json={"account_id":1,"amount_minor":100000,"currency":"RUB","reference":"seed-test-web"})
        assert seed.status_code == 201
        payload = {"source_account_id":1,"destination_account_id":2,"amount_minor":25000,"currency":"RUB"}
        transfer_headers = {**headers, "Idempotency-Key":"transfer-test-web"}
        first = client.post("/bridge/transfers/api/v1/transfers", headers=transfer_headers, json=payload)
        repeat = client.post("/bridge/transfers/api/v1/transfers", headers=transfer_headers, json=payload)
        assert first.status_code == 201 and repeat.status_code == 200
        assert first.json == repeat.json and first.json["status"] == "completed"
        balance = client.get("/bridge/ledger/api/v1/accounts/1/balance", headers=headers)
        assert balance.json["balance_minor"] == 75000
        assert first.headers["X-Correlation-ID"] == "req-test-web"
    internal = [r for r in observed if r.url.path.startswith("/internal/")]
    assert internal and all(r.headers["X-Internal-Token"] == DEMO_TOKEN for r in internal)
    assert all("X-Internal-Token" not in r.headers for r in observed if r.url.host != "ledger")


def test_web_upstream_unavailable_and_size_limit(web):
    app, _ = web

    def offline(req):
        raise httpx.ConnectError("synthetic", request=req)

    app.extensions["http"]._transport = httpx.MockTransport(offline)
    with app.test_client() as client:
        response = client.get("/bridge/accounts/health", headers={"X-Lab-UI":"1"})
        assert response.status_code == 503 and "synthetic" not in response.get_data(as_text=True)
        assert client.post("/bridge/accounts/api/v1/accounts", headers={"X-Lab-UI":"1"}, data="x"*17000, content_type="application/json").status_code == 413


def test_web_forwards_patch_and_delete_and_restricts_other_services(web, system):
    app, observed = web
    account = system.account()
    path = f"/bridge/accounts/api/v1/accounts/{account['id']}"
    headers = {"X-Lab-UI":"1", "X-Correlation-ID":"req-test-edit"}
    with app.test_client() as client:
        patched = client.patch(path, headers=headers, json={"status":"blocked"})
        assert patched.status_code == 200 and patched.json["status"] == "blocked"
        assert patched.headers["X-Correlation-ID"] == "req-test-edit"
        deleted = client.delete(path, headers=headers)
        assert deleted.status_code == 200 and deleted.json["status"] == "closed"
        assert client.delete("/bridge/ledger/internal/v1/transfer-postings/1", headers=headers).status_code == 404
        assert client.patch("/bridge/transfers/api/v1/transfers/1", headers=headers, json={"status":"completed"}).status_code == 404
    assert [req.method for req in observed] == ["PATCH", "DELETE"]


@pytest.mark.parametrize("method", ["patch", "delete"])
def test_web_mutations_require_ui_header_and_same_origin(web, method):
    app, observed = web
    with app.test_client() as client:
        assert getattr(client, method)("/bridge/accounts/api/v1/accounts/1").status_code == 403
        assert getattr(client, method)("/bridge/accounts/api/v1/accounts/1",
            headers={"X-Lab-UI":"1","Origin":"https://example.com"}).status_code == 403
    assert not observed
