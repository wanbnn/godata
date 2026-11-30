from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


class ConfigurationError(RuntimeError):
    """Configuração ausente ou inválida."""


def _positive_int(name: str, default: int) -> int:
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} deve ser um número inteiro") from exc
    if value <= 0:
        raise ConfigurationError(f"{name} deve ser maior que zero")
    return value


def _non_negative_int(name: str, default: int) -> int:
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} deve ser um número inteiro") from exc
    if value < 0:
        raise ConfigurationError(f"{name} deve ser maior ou igual a zero")
    return value


def _boolean(name: str, default: bool) -> bool:
    raw = os.getenv(name, str(default)).strip().lower()
    if raw in {"1", "true", "yes", "sim"}:
        return True
    if raw in {"0", "false", "no", "nao", "não"}:
        return False
    raise ConfigurationError(f"{name} deve ser true ou false")


@dataclass(frozen=True, slots=True)
class Settings:
    api_key: str
    jdbc_jar: str = "bin/jdbc/mssql-jdbc.jar"
    jdbc_auth_dir: str = "bin/jdbc"
    encrypt: bool = True
    trust_server_certificate: bool = True
    connection_timeout_seconds: int = 2048
    query_timeout_seconds: int = 0
    max_concurrent_queries: int = 10
    query_job_ttl_seconds: int = 3600
    sse_heartbeat_seconds: int = 15

    @classmethod
    def from_env(cls) -> "Settings":
        # Variáveis definidas no processo têm precedência sobre o .env.
        load_dotenv(dotenv_path=Path.cwd() / ".env", override=False)

        api_key = os.getenv("GODATA_API_KEY", "")
        if len(api_key) < 24:
            raise ConfigurationError("GODATA_API_KEY deve possuir ao menos 24 caracteres")

        return cls(
            api_key=api_key,
            jdbc_jar=os.getenv("GODATA_JDBC_JAR", "bin/jdbc/mssql-jdbc.jar"),
            jdbc_auth_dir=os.getenv("GODATA_JDBC_AUTH_DIR", "bin/jdbc"),
            encrypt=_boolean("GODATA_ENCRYPT", True),
            trust_server_certificate=_boolean("GODATA_TRUST_SERVER_CERTIFICATE", True),
            connection_timeout_seconds=_positive_int("GODATA_CONNECTION_TIMEOUT_SECONDS", 2048),
            query_timeout_seconds=_non_negative_int("GODATA_QUERY_TIMEOUT_SECONDS", 0),
            max_concurrent_queries=_positive_int("GODATA_MAX_CONCURRENT_QUERIES", 10),
            query_job_ttl_seconds=_positive_int("GODATA_QUERY_JOB_TTL_SECONDS", 3600),
            sse_heartbeat_seconds=_positive_int("GODATA_SSE_HEARTBEAT_SECONDS", 15),
        )
