"""Opt-in GoData agent; never forwards arbitrary hosts or ports."""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import random
from urllib.parse import urlsplit

import httpx
from dotenv import load_dotenv
from websockets.asyncio.client import connect

from .relay_protocol import (
    AGENT_ID, CHUNK, MAX_BODY, MAX_FRAME, MAX_INFLIGHT, REQUEST_HEADERS,
    RESPONSE_HEADERS, allowed, headers_subset, pack, unpack,
)


def configuration():
    load_dotenv(override=False)
    url = os.environ.get("GODATA_RELAY_URL", "").rstrip("/")
    agent = os.environ.get("GODATA_RELAY_AGENT_ID", "")
    token = os.environ.get("GODATA_RELAY_TOKEN", "")
    key = os.environ.get("GODATA_API_KEY", "")
    parts = urlsplit(url)
    if (parts.scheme != "wss" or not parts.hostname or parts.username or parts.password
            or parts.query or parts.fragment or not AGENT_ID.fullmatch(agent)
            or min(len(token), len(key)) < 24 or token == key):
        raise ValueError("Configure WSS URL, agent ID and separate agent token/API key")
    return f"{url}/ws/{agent}", token, key


async def session(url: str, token: str, key: str):
    tasks = {}
    lock = asyncio.Lock()
    async with connect(url, additional_headers={"Authorization": "Bearer " + token},
                       max_size=MAX_FRAME, open_timeout=10, ping_interval=20,
                       ping_timeout=20, close_timeout=5) as ws:
        ready = json.loads(await asyncio.wait_for(ws.recv(), 10))
        if ready != {"type": "ready", "version": 1}:
            raise ValueError("Unsupported relay protocol")
        print("GoData Relay conectado.", flush=True)

        async def send(frame):
            async with lock:
                await asyncio.wait_for(ws.send(json.dumps(frame, separators=(",", ":"))), 15)

        timeout = httpx.Timeout(None, connect=5, write=30, pool=5)
        async with httpx.AsyncClient(timeout=timeout, trust_env=False, follow_redirects=False,
                                     limits=httpx.Limits(max_connections=MAX_INFLIGHT)) as http:
            async def handle(frame):
                request_id = frame["id"]
                try:
                    method, path = frame["method"], frame["path"]
                    headers = headers_subset(frame.get("headers", {}), REQUEST_HEADERS)
                    if not allowed(method, path) or not hmac.compare_digest(
                            headers.get("x-api-key", "").encode(), key.encode()):
                        raise ValueError("Unauthorized relay request")
                    query = frame.get("query", "")
                    if not isinstance(query, str) or len(query) > 8192 or "#" in query:
                        raise ValueError("Invalid query string")
                    body = unpack(frame["body"], MAX_BODY)
                    target = "http://127.0.0.1:4400" + path
                    if query:
                        target += "?" + query
                    async with http.stream(method, target, headers=headers, content=body) as response:
                        await send({"type": "start", "id": request_id, "status": response.status_code,
                                    "headers": headers_subset(response.headers, RESPONSE_HEADERS)})
                        # aiter_bytes() decodes transport compression; SSE chunks must not be buffered.
                        async for data in response.aiter_bytes():
                            for offset in range(0, len(data), CHUNK):
                                await send({"type": "chunk", "id": request_id,
                                            "data": pack(data[offset:offset + CHUNK])})
                    await send({"type": "end", "id": request_id})
                except asyncio.CancelledError:
                    raise
                except Exception:
                    try:
                        await send({"type": "error", "id": request_id})
                    except Exception:
                        await ws.close()
                finally:
                    tasks.pop(request_id, None)

            try:
                async for raw in ws:
                    frame = json.loads(raw)
                    request_id = frame.get("id")
                    if not isinstance(request_id, str) or len(request_id) != 32:
                        raise ValueError("Invalid request identifier")
                    if frame.get("type") == "cancel":
                        task = tasks.get(request_id)
                        if task:
                            task.cancel()
                    elif frame.get("type") == "request":
                        if request_id in tasks:
                            raise ValueError("Duplicate request")
                        if len(tasks) >= MAX_INFLIGHT:
                            await send({"type": "error", "id": request_id})
                        else:
                            tasks[request_id] = asyncio.create_task(handle(frame))
                    else:
                        raise ValueError("Invalid relay message")
            finally:
                pending = list(tasks.values())
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)


async def run():
    url, token, key = configuration()
    delay = 1
    while True:
        started = asyncio.get_running_loop().time()
        try:
            await session(url, token, key)
        except Exception as exc:
            # Never print headers, payloads, query text or credentials.
            print(f"Relay indisponível ({type(exc).__name__}); modo local continua ativo.", flush=True)
        if asyncio.get_running_loop().time() - started > 60:
            delay = 1
        await asyncio.sleep(delay + random.random())
        delay = min(delay * 2, 60)


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
