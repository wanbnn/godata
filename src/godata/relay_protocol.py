"""Versioned, restricted GoData Relay wire protocol."""
import base64
import re

MAX_BODY = 1024 * 1024
CHUNK = 64 * 1024
MAX_FRAME = 2 * 1024 * 1024
MAX_INFLIGHT = 16
AGENT_ID = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
JOB = re.compile(r"^/v1/queries/[0-9a-fA-F-]{36}(?:/(?:result|events))?$")
REQUEST_HEADERS = {"x-api-key", "content-type", "accept", "idempotency-key", "x-request-id"}
RESPONSE_HEADERS = {"content-type", "retry-after", "x-request-id", "cache-control", "location"}


def allowed(method: str, path: str) -> bool:
    if path in {"/v1/query", "/v1/queries"}:
        return method == "POST"
    if path in {"/health", "/v1/discovery/databases", "/v1/discovery/schemas",
                "/v1/discovery/tables", "/v1/discovery/columns"}:
        return method == "GET"
    if JOB.fullmatch(path):
        return method == "GET" or (method == "DELETE" and path.count("/") == 3)
    return False


def headers_subset(headers, allowed_names):
    return {str(k).lower(): str(v) for k, v in headers.items()
            if str(k).lower() in allowed_names and "\r" not in str(v) and "\n" not in str(v)}


def pack(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def unpack(data: str, limit: int) -> bytes:
    if not isinstance(data, str) or len(data) > ((limit + 2) // 3) * 4:
        raise ValueError("Invalid frame size")
    raw = base64.b64decode(data, validate=True)
    if len(raw) > limit:
        raise ValueError("Invalid frame size")
    return raw
