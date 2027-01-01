"""Regression tests against the original supplied API and injected faults."""
from math import isclose
import os
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from store_api.app import create_app
from store_agent.agent import investigate
from store_agent.analysis import Proposal, diagnose
from store_agent.client import StoreClient, Trace
from store_agent.safety import execute


def setup(**faults):
    now = [100.0]
    http = TestClient(create_app(clock=lambda: now[0]))
    assert http.post("/admin/reset").status_code == 200
    settings = {"rate_limit_every": 0, "silent_price_fail_mode": "first_write",
                "status_lag_seconds": 2.0, **faults}
    assert http.post("/admin/faults", json=settings).status_code == 200

    def sleep(seconds):
        now[0] += seconds

    return StoreClient(http, Trace(), sleep=sleep)


def price(sku="SKU-001", target=99.0, expected=139.0):
    return Proposal(kind="price", sku=sku, target=target, expected=expected, reason="test")


def writes(client):
    return [e for e in client.trace.events if e["kind"] == "tool_call"
            and e["method"] in ("PATCH", "POST")]


def test_invalid_price_policy_blocks_all_three():
    client = setup()
    # Each case reaches a distinct policy rule.
    for proposal, message in [
        (price("SKU-001", 41, 139), "Below unit cost"),
        (price("SKU-001", 200, 139), "Change exceeds 30%"),
        (price("SKU-019", 17, 18), "Cannot discount out-of-stock product"),
    ]:
        assert execute(client, proposal, True) == ("blocked", message)
    assert not writes(client)
    assert client.product("SKU-001").price == 139
    assert client.product("SKU-019").price == 18


def test_silent_first_write_retries_once():
    client = setup()
    state, _ = execute(client, price(), True)
    assert state == "verified"
    assert client.product("SKU-001").price == 99
    assert len(writes(client)) == 2
    assert any(e["kind"] == "verification_mismatch" for e in client.trace.events)


def test_persistent_silent_failure_is_not_success():
    client = setup(silent_price_fail_mode="always")
    assert execute(client, price(), True)[0] == "failed"
    assert client.product("SKU-001").price == 139
    assert len(writes(client)) == 2


def test_seed_diagnosis_exact_evidence():
    client = setup()
    h, findings, proposals = investigate(client)
    assert h["baseline"] == ["2026-11-01", "2026-11-19"]
    assert h["recent"] == ["2026-11-21", "2026-11-30"]
    assert isclose(h["before"]["revenue"], 16225.368421052632)
    assert isclose(h["after"]["revenue"], 13173.4)
    assert isclose(h["before"]["views"], 3924.578947368421)
    assert isclose(h["after"]["views"], 3865.0)
    f = {r["sku"]: r for r in findings}
    assert set(f) == {"SKU-001", "SKU-008", "SKU-014", "SKU-019"}
    assert f["SKU-001"]["type"] == "price_increase"
    assert isclose(f["SKU-001"]["after"]["orders"], 7)
    assert isclose(f["SKU-001"]["before"]["orders"], 609/19)
    assert f["SKU-014"]["orders_since_hidden"] == 0
    assert f["SKU-008"]["days_cover"] == 3
    assert f["SKU-019"]["open_orders"][0]["id"] == "RO-002"
    assert {(p.sku, p.kind, p.target) for p in proposals} == {
        ("SKU-001", "price", 99), ("SKU-008", "restock", 385), ("SKU-014", "status", "active")}


def test_approval_decline_and_stale_price():
    client = setup()
    assert execute(client, price(), False)[0] == "declined"
    assert execute(client, price(expected=138), True)[0] == "blocked"
    assert not writes(client)


def test_status_propagation():
    client = setup()
    proposal = Proposal(kind="status", sku="SKU-014", target="active",
                        expected="hidden", reason="test")
    assert execute(client, proposal, True)[0] == "verified"
    assert client.product("SKU-014").status == "active"
    assert len(writes(client)) == 1
    reads = [e for e in client.trace.events if e["kind"] == "tool_call"
             and e["path"] == "/products/SKU-014"]
    assert any(e["output"]["status"] == "hidden" for e in reads)
    assert reads[-1]["output"]["status"] == "active"


def test_delayed_status_reports_unverified():
    client = setup(status_lag_seconds=10)
    proposal = Proposal(kind="status", sku="SKU-014", target="active",
                        expected="hidden", reason="test")
    assert execute(client, proposal, True)[0] == "unverified"
    assert client.product("SKU-014").status == "hidden"
    assert len(writes(client)) == 1


def test_rate_limit_recovers():
    client = setup(rate_limit_every=2)
    h, _, _ = investigate(client)
    assert h["revenue_change_pct"] < -18
    assert any(e["kind"] == "backoff" for e in client.trace.events)
    assert execute(client, price(), True)[0] == "verified"


def test_restock_and_duplicate_prevention():
    client = setup()
    proposal = Proposal(kind="restock", sku="SKU-008", target=385, expected=105, reason="test")
    assert execute(client, proposal, True)[0] == "verified"
    assert execute(client, proposal, True)[0] == "blocked"
    existing = Proposal(kind="restock", sku="SKU-019", target=10, expected=0, reason="test")
    assert execute(client, existing, True)[0] == "blocked"
    assert len(writes(client)) == 1
    assert client.product("SKU-008").stock == 105


def test_reject_incomplete_metrics():
    client = setup()
    try:
        diagnose(client.products(), client.metrics()[:-1], client.changes(), client.orders())
    except ValueError as exc:
        assert "Missing" in str(exc)
    else:
        raise AssertionError("Incomplete data accepted")
    assert not writes(client)


def test_model_tool_calls_are_read_only_and_validated():
    client = setup()
    turns = [0]

    def fake(request):
        import json
        payload = json.loads(request.content)
        assert {t["function"]["name"] for t in payload["tools"]} == {
            "products", "metrics", "changes", "orders"}
        turns[0] += 1
        calls = [{"id": "bad", "type": "function", "function":
                  {"name": "price", "arguments": "{}"}},
                 {"id": "badarg", "type": "function", "function":
                  {"name": "products", "arguments": '{"x":1}'}},
                 {"id": "ok", "type": "function", "function":
                  {"name": "products", "arguments": "{}"}}] if turns[0] == 1 else []
        return httpx.Response(200, json={"choices": [{"message": {"content": None,
                             "tool_calls": calls}}], "usage": {"total_tokens": 100}})

    with patch.dict(os.environ, {"OPENAI_API_KEY": "fake-for-test"}):
        with httpx.Client(transport=httpx.MockTransport(fake)) as model:
            h, _, _ = investigate(client, llm=True, model_http=model)
    assert h["revenue_change_pct"] < -18
    assert not writes(client)
    assert turns[0] == 2


def test_model_selects_all_read_tools():
    client = setup()

    def fake(request):
        calls = [{"id": f"call_{i}", "type": "function",
                  "function": {"name": name, "arguments": "{}"}}
                 for i, name in enumerate(("products", "metrics", "changes", "orders"))]
        return httpx.Response(200, json={"choices": [{"message": {"content": None,
                             "tool_calls": calls}}], "usage": {"total_tokens": 100}})

    with patch.dict(os.environ, {"OPENAI_API_KEY": "fake-for-test"}):
        with httpx.Client(transport=httpx.MockTransport(fake)) as model:
            headline, _, _ = investigate(client, llm=True, model_http=model)
    status = next(e for e in client.trace.events if e["kind"] == "model_read_status")
    assert len(status["model_tools"]) == 4
    assert status["fallback_tools"] == []
    assert headline["revenue_change_pct"] < -18
    assert not writes(client)


def test_model_provider_failure_reports_fallback():
    client = setup()

    def fake(request):
        return httpx.Response(503, json={"error": "test outage"})

    with patch.dict(os.environ, {"OPENAI_API_KEY": "fake-for-test"}):
        with httpx.Client(transport=httpx.MockTransport(fake)) as model:
            headline, _, _ = investigate(client, llm=True, model_http=model)
    status = next(e for e in client.trace.events if e["kind"] == "model_read_status")
    assert status["model_tools"] == []
    assert len(status["fallback_tools"]) == 4
    assert any(e["kind"] == "model_fallback" for e in client.trace.events)
    assert headline["revenue_change_pct"] < -18
    assert not writes(client)
