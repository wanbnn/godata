"""Public HTTPS relay. Run behind an authorized TLS reverse proxy, one worker."""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import uuid
from dataclasses import dataclass, field

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse

from .relay_protocol import (
    AGENT_ID, CHUNK, MAX_BODY, MAX_FRAME, MAX_INFLIGHT, REQUEST_HEADERS,
    RESPONSE_HEADERS, allowed, headers_subset, pack, unpack,
)


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


@dataclass
class Session:
    socket: WebSocket
    pending: dict[str, asyncio.Queue] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    closed: asyncio.Event = field(default_factory=asyncio.Event)
    ready: bool = False

    async def send(self, frame):
        async with self.lock:
            await asyncio.wait_for(self.socket.send_json(frame), 10)

    async def receive(self, queue, timeout):
        get = asyncio.create_task(queue.get())
        closed = asyncio.create_task(self.closed.wait())
        try:
            done, _ = await asyncio.wait({get, closed}, timeout=timeout,
                                         return_when=asyncio.FIRST_COMPLETED)
            if get in done:
                return get.result()
            raise ConnectionError("Agent unavailable or timed out")
        finally:
            for task in (get, closed):
                if not task.done():
                    task.cancel()
            await asyncio.gather(get, closed, return_exceptions=True)


def create_app(registry=None):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(app):
        entries = registry if registry is not None else json.loads(os.environ.get("GODATA_RELAY_AGENTS", "{}"))
        if not isinstance(entries, dict) or not entries:
            raise RuntimeError("Configure GODATA_RELAY_AGENTS with authorized agents")
        tokens = set()
        keys = set()
        for agent_id, credentials in entries.items():
            if not AGENT_ID.fullmatch(agent_id) or not isinstance(credentials, dict):
                raise RuntimeError("Invalid agent registry")
            token, key = credentials.get("token"), credentials.get("api_key")
            if not isinstance(token, str) or not isinstance(key, str) or min(len(token), len(key)) < 24:
                raise RuntimeError("Agent token and API key must have at least 24 characters")
            if token in tokens or key in keys or token in keys or key in tokens or same(token, key):
                raise RuntimeError("Use a unique agent token, separate from its API key")
            tokens.add(token)
            keys.add(key)
        app.state.registry = entries
        app.state.sessions = {}
        yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    async def health():
        return {"status": "ok", "service": "godata-relay"}

    @app.websocket("/ws/{agent_id}")
    async def agent_socket(ws: WebSocket, agent_id: str):
        entry = app.state.registry.get(agent_id)
        if not entry or not same(ws.headers.get("authorization", ""), "Bearer " + entry["token"]):
            await ws.close(code=1008)
            return
        if agent_id in app.state.sessions:
            await ws.close(code=1008)
            return
        session = Session(ws)
        app.state.sessions[agent_id] = session
        try:
            await ws.accept()
            await session.send({"type": "ready", "version": 1})
            session.ready = True
            while True:
                raw = await ws.receive_text()
                if len(raw) > MAX_FRAME:
                    raise ValueError("Frame too large")
                frame = json.loads(raw)
                queue = session.pending.get(frame.get("id"))
                if queue is None:
                    continue
                kind = frame.get("type")
                if kind == "chunk":
                    frame["data"] = unpack(frame["data"], CHUNK)
                elif kind == "start":
                    if type(frame.get("status")) is not int or not 200 <= frame["status"] <= 599:
                        raise ValueError("Invalid response")
                    frame["headers"] = headers_subset(frame.get("headers", {}), RESPONSE_HEADERS)
                elif kind not in {"end", "error"}:
                    raise ValueError("Invalid frame")
                await asyncio.wait_for(queue.put(frame), 10)
        except (WebSocketDisconnect, ValueError, TypeError, AttributeError, KeyError, ConnectionError, TimeoutError, RuntimeError):
            pass
        finally:
            session.closed.set()
            if app.state.sessions.get(agent_id) is session:
                app.state.sessions.pop(agent_id)
            try:
                await ws.close()
            except (RuntimeError, WebSocketDisconnect):
                pass

    @app.api_route("/agents/{agent_id}/{path:path}", methods=["GET", "POST", "DELETE"])
    async def forward(agent_id: str, path: str, request: Request):
        path = "/" + path
        entry = app.state.registry.get(agent_id)
        if not entry or not same(request.headers.get("x-api-key", ""), entry["api_key"]):
            raise HTTPException(401, "Unauthorized")
        if not allowed(request.method, path):
            raise HTTPException(404, "Unsupported GoData route")
        if len(request.url.query) > 8192:
            raise HTTPException(414, "Query string too long")
        session = app.state.sessions.get(agent_id)
        if session is None or not session.ready or session.closed.is_set():
            raise HTTPException(503, "Agent offline")
        if len(session.pending) >= MAX_INFLIGHT:
            raise HTTPException(429, "Agent busy")
        request_id = uuid.uuid4().hex
        queue = asyncio.Queue(maxsize=8)
        session.pending[request_id] = queue
        started = False

        async def cleanup():
            session.pending.pop(request_id, None)
            if not session.closed.is_set():
                try:
                    await session.send({"type": "cancel", "id": request_id})
                except Exception:
                    session.closed.set()

        try:
            body = bytearray()
            async for part in request.stream():
                if len(body) + len(part) > MAX_BODY:
                    raise HTTPException(413, "Request too large")
                body.extend(part)
            await session.send({
                "type": "request", "id": request_id, "method": request.method,
                "path": path, "query": request.url.query,
                "headers": headers_subset(request.headers, REQUEST_HEADERS), "body": pack(body),
            })
            frame = await session.receive(queue, 60 if path != "/v1/query" else 3600)
            if frame["type"] != "start":
                raise ConnectionError("Invalid agent response")
            headers = frame["headers"]
            if "location" in headers:
                location = headers["location"]
                if location.startswith("/v1/queries/") and JOB.fullmatch(location):
                    headers["location"] = f"/agents/{agent_id}{location}"
                else:
                    headers.pop("location")
            headers["x-accel-buffering"] = "no"

            async def stream():
                try:
                    while True:
                        chunk = await session.receive(queue, 120)
                        if chunk["type"] == "end":
                            break
                        if chunk["type"] != "chunk":
                            raise ConnectionError("Incomplete agent response")
                        yield chunk["data"]
                finally:
                    await cleanup()

            started = True
            return StreamingResponse(stream(), status_code=frame["status"], headers=headers)
        except (ConnectionError, TimeoutError, RuntimeError, WebSocketDisconnect):
            raise HTTPException(502, "Agent response unavailable; execution status may be unknown") from None
        finally:
            if not started:
                await cleanup()

    return app


app = create_app()
