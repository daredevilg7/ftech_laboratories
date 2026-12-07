"""Repeatable real-HTTP demonstration. All account references are synthetic."""
import argparse
import json
import os
import urllib.error
import urllib.request


def call(port, method, path, data=None, key=None, internal=False):
    headers = {"Content-Type": "application/json", "X-Correlation-ID": "req-test-defense"}
    if key:
        headers["Idempotency-Key"] = key
    if internal:
        headers["X-Internal-Token"] = os.getenv("INTERNAL_API_TOKEN", "lab-internal-only-not-a-secret")
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
        data=json.dumps(data).encode() if data is not None else None, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--prefix", default="defense-001", help="New prefix creates a fresh synthetic scenario")
    parser.add_argument("--save", help="Write the observed JSON results")
    args = parser.parse_args()
    observed = {}
    for port in (8001, 8002, 8003):
        status, result = call(port, "GET", "/health")
        assert status == 200, (port, result)
    ids = []
    for suffix in ("alice", "bob"):
        external = f"account-test-{args.prefix}-{suffix}"
        status, account = call(8001, "POST", "/api/v1/accounts", {
            "external_id": external, "owner_reference": f"customer-test-{suffix}", "currency": "RUB"})
        if status == 409:
            _, listing = call(8001, "GET", "/api/v1/accounts")
            account = next(a for a in listing["accounts"] if a["external_id"] == external)
        else:
            assert status == 201, account
        ids.append(account["id"])
    source, destination = ids
    observed["accounts"] = ids
    status, opening = call(8002, "POST", "/internal/v1/opening-balances", {
        "account_id": source, "amount_minor": 100000, "currency": "RUB", "reference": f"seed-{args.prefix}"}, internal=True)
    assert status in (200, 201), opening
    observed["opening"] = opening
    payload = {"source_account_id": source, "destination_account_id": destination, "amount_minor": 25000, "currency": "RUB"}
    key = f"transfer-request-test-{args.prefix}"
    status, transfer = call(8003, "POST", "/api/v1/transfers", payload, key)
    assert status in (200, 201) and transfer["status"] == "completed", transfer
    observed["transfer"] = transfer
    status, lookup = call(8003, "GET", f"/api/v1/transfers/{transfer['id']}")
    assert status == 200 and lookup["status"] == "completed", lookup
    _, posting = call(8002, "GET", f"/internal/v1/transfer-postings/{transfer['id']}", internal=True)
    assert len(posting["entries"]) == 2
    assert sum(e["amount_minor"] * (1 if e["direction"] == "credit" else -1) for e in posting["entries"]) == 0
    observed["double_entry"] = posting
    before = [call(8002, "GET", f"/api/v1/accounts/{i}/balance")[1] for i in ids]
    assert [b["balance_minor"] for b in before] == [75000, 25000], before
    status, repeated = call(8003, "POST", "/api/v1/transfers", payload, key)
    after = [call(8002, "GET", f"/api/v1/accounts/{i}/balance")[1] for i in ids]
    assert repeated["id"] == transfer["id"] and before == after
    observed["repeat"] = repeated
    observed["balances_after_repeat"] = after
    status, conflict = call(8003, "POST", "/api/v1/transfers", {**payload, "amount_minor": 100}, key)
    assert status == 409, conflict
    observed["conflict"] = {"http_status": status, **conflict}
    status, rejected = call(8003, "POST", "/api/v1/transfers", {**payload, "amount_minor": 999999}, f"rejected-{args.prefix}")
    assert status == 422 and rejected["status"] == "rejected", rejected
    assert after == [call(8002, "GET", f"/api/v1/accounts/{i}/balance")[1] for i in ids]
    observed["insufficient_funds"] = rejected
    status, denied = call(8002, "GET", f"/internal/v1/transfer-postings/{transfer['id']}")
    assert status == 401
    observed["internal_without_token"] = {"http_status": status, **denied}
    _, observed["audit"] = call(8003, "GET", f"/api/v1/transfers/{transfer['id']}/audit")
    output = json.dumps(observed, ensure_ascii=False, indent=2)
    print(output)
    print("\nPASS: 1000.00 RUB -> перевод 250.00 RUB -> остатки 750.00 / 250.00 RUB; повтор не списывает деньги.")
    if args.save:
        with open(args.save, "w", encoding="utf-8") as stream:
            stream.write(output + "\n")


if __name__ == "__main__":
    main()
