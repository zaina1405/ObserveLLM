import json
import time

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def client(settings):
    app = create_app(settings, start_loop=False)
    with TestClient(app) as c:
        yield c


ADMIN = {"Authorization": "Bearer dev-admin-token-change-me-please-0000000000"}


def test_health_and_state(client):
    assert client.get("/api/health").json()["ok"]
    st = client.get("/api/state").json()
    assert st["generation"] == 1 and len(st["creatures"]) == 1
    # internal spend numbers are not public
    assert "spent_usd" not in st["creatures"][0]


def test_security_headers(client):
    r = client.get("/api/state")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "no-store"


def test_rejects_unknown_host(client):
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400


def test_body_size_limit(client):
    r = client.post("/api/gifts/checkout", content=b"x" * 20_000, headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_index_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "THE" in r.text


def test_dev_checkout_delivers_gift(client):
    r = client.post("/api/gifts/checkout", json={"gift_id": "shiny_ring", "display_name": "Zee"})
    assert r.status_code == 200 and r.json()["completed"]
    sim = client.app.state.runtime.sim
    assert any(o.kind == "item_pile" and o.data.get("gift") for o in sim.world.objects.values())
    gifts = client.get("/api/gifts").json()
    assert gifts["recent"][0]["display_name"] == "Zee"


def test_checkout_rejects_unknown_and_unavailable(client):
    assert client.post("/api/gifts/checkout", json={"gift_id": "nope"}).status_code == 404
    assert client.post("/api/gifts/checkout", json={"gift_id": "friend"}).status_code == 404


def test_bad_display_name_is_dropped(client):
    client.post("/api/gifts/checkout", json={"gift_id": "berry_basket", "display_name": "<img src=x>"})
    assert client.get("/api/gifts").json()["recent"][0]["display_name"] is None


def _order(client):
    rt = client.app.state.runtime
    oid = rt.new_order_id()
    rt.db.create_order(oid, "wood_bundle", None, 200, "usd")
    return rt, oid


def _signed(client, payload, ts=None):
    body = json.dumps(payload).encode()
    sig = client.app.state.payments.sign(body, ts)
    return client.post("/api/payments/webhook", content=body, headers={"X-Signature": sig, "content-type": "application/json"})


def test_webhook_fulfils_once(client):
    rt, oid = _order(client)
    ev = {"id": "evt_1", "type": "payment.succeeded", "order_id": oid}
    assert _signed(client, ev).json() == {"ok": True}
    assert rt.db.get_order(oid)["status"] == "fulfilled"
    assert _signed(client, ev).json()["duplicate"] is True
    piles = [o for o in rt.sim.world.objects.values() if o.kind == "item_pile" and o.data.get("items", {}).get("log")]
    assert len(piles) == 1


def test_webhook_rejects_bad_and_stale_signatures(client):
    rt, oid = _order(client)
    body = json.dumps({"id": "evt_2", "type": "payment.succeeded", "order_id": oid}).encode()
    r = client.post("/api/payments/webhook", content=body, headers={"X-Signature": "t=1,v1=deadbeef"})
    assert r.status_code == 400
    assert _signed(client, {"id": "evt_3", "type": "payment.succeeded", "order_id": oid}, ts=int(time.time()) - 3600).status_code == 400
    assert rt.db.get_order(oid)["status"] == "pending"


def test_admin_requires_token(client):
    assert client.get("/api/admin/stats").status_code == 401
    assert client.get("/api/admin/stats", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/admin/stats", headers=ADMIN).status_code == 200


def test_admin_controls(client):
    assert client.post("/api/admin/pause", headers=ADMIN).json()["paused"]
    r = client.post("/api/admin/friend", json={"budget_usd": 2}, headers=ADMIN)
    assert r.status_code == 200
    assert len(client.get("/api/state").json()["creatures"]) == 2
    assert client.post("/api/admin/friend", json={"budget_usd": 9999}, headers=ADMIN).status_code == 422
    assert client.post("/api/admin/reset", json={"confirm": "yes"}, headers=ADMIN).status_code == 422
    assert client.post("/api/admin/reset", json={"confirm": "RESET THE WORLD"}, headers=ADMIN).status_code == 200


def test_mind_endpoint(client):
    cid = client.get("/api/state").json()["creatures"][0]["id"]
    assert "recent" in client.get(f"/api/creatures/{cid}/mind").json()
    assert client.get("/api/creatures/999/mind").status_code == 404


def test_websocket_hello_and_viewer_count(client):
    with client.websocket_connect("/ws", headers={"origin": "http://localhost:8000"}) as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello" and hello["world"]["tiles"]
        assert client.app.state.runtime.ws.unique_viewers == 1


def test_websocket_rejects_foreign_origin(client):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws", headers={"origin": "https://evil.example"}) as ws:
            ws.receive_json()


def test_production_refuses_unsafe_defaults(settings):
    settings.environment = "production"
    with pytest.raises(RuntimeError, match="ADMIN_TOKEN"):
        settings.validate_for_production()


def test_brain_endpoint_and_thought_log(client):
    import asyncio

    rt = client.app.state.runtime
    cid = rt.sim.alive()[0].id

    async def think():
        await rt._think(cid, "testing the brain view")

    asyncio.run(think())
    data = client.get(f"/api/creatures/{cid}/brain").json()
    t = data["traces"][0]
    assert t["reason"] == "testing the brain view" and t["source"] == "instinct"
    assert "Needs:" in t["perception"] and "heart_rate" in t["body"]
    assert data["memory_map"]
    assert client.get("/api/admin/thoughts", headers=ADMIN).json()[0]["creature_id"] == cid
    assert client.get("/api/creatures/999/brain").status_code == 404
