from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from godata.relay_protocol import MAX_BODY, allowed, pack, unpack
from godata.relay_server import create_app

TOKEN = "t" * 32
KEY = "k" * 32
REGISTRY = {
    "one": {"token": TOKEN, "api_key": KEY},
    "two": {"token": "b" * 32, "api_key": "c" * 32},
}


def test_protocol():
    assert allowed("POST", "/v1/queries")
    assert allowed("GET", "/v1/queries/01234567-0123-0123-0123-0123456789ab/events")
    assert not allowed("POST", "/health")
    assert not allowed("GET", "/docs")
    assert not allowed("GET", "//otherhost")
    assert unpack(pack(b"\x00\xff"), 2) == b"\x00\xff"
    with pytest.raises(ValueError):
        unpack(pack(b"abc"), 2)


def test_auth_offline_and_scope():
    with TestClient(create_app(REGISTRY)) as client:
        assert client.get("/agents/one/health").status_code == 401
        assert client.get("/agents/one/health", headers={"X-API-Key": "c" * 32}).status_code == 401
        assert client.get("/agents/one/health", headers={"X-API-Key": KEY}).status_code == 503
        assert client.get("/agents/one/docs", headers={"X-API-Key": KEY}).status_code == 404
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/one", headers={"Authorization": "Bearer wrong"}):
                pass


def test_streamed_query_and_location():
    with TestClient(create_app(REGISTRY)) as client:
        with client.websocket_connect("/ws/one", headers={"Authorization": "Bearer " + TOKEN}) as ws:
            assert ws.receive_json() == {"type": "ready", "version": 1}
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(client.post, "/agents/one/v1/queries",
                                     headers={"X-API-Key": KEY, "Idempotency-Key": "unique"},
                                     json={"query": "SELECT 1"})
                request = ws.receive_json()
                assert request["path"] == "/v1/queries"
                assert request["headers"]["idempotency-key"] == "unique"
                assert b"SELECT 1" in unpack(request["body"], MAX_BODY)
                rid = request["id"]
                location = "/v1/queries/01234567-0123-0123-0123-0123456789ab"
                ws.send_json({"type": "start", "id": rid, "status": 202,
                              "headers": {"content-type": "application/json", "location": location}})
                ws.send_json({"type": "chunk", "id": rid, "data": pack(b'{"ok":')})
                ws.send_json({"type": "chunk", "id": rid, "data": pack(b'true}')})
                ws.send_json({"type": "end", "id": rid})
                response = future.result(timeout=5)
                assert response.status_code == 202
                assert response.json() == {"ok": True}
                assert response.headers["location"] == "/agents/one" + location
                assert ws.receive_json()["type"] == "cancel"
            assert client.get("/agents/two/health", headers={"X-API-Key": "c" * 32}).status_code == 503


def test_duplicate_credentials_rejected():
    with pytest.raises(RuntimeError):
        with TestClient(create_app({"a": REGISTRY["one"], "b": REGISTRY["one"]})):
            pass
