"""Microsoft SQL Server JDBC bridge (JPype, one JVM per process)."""
from __future__ import annotations

import base64
import os
import re
import threading
from pathlib import Path
from typing import Any

from .config import Settings


class JdbcError(RuntimeError):
    pass


_lock = threading.Lock()


def _runtime(settings: Settings):
    try:
        import jpype
        with _lock:
            if not jpype.isJVMStarted():
                jar = Path(settings.jdbc_jar).expanduser().resolve()
                if not jar.is_file():
                    raise JdbcError(f"Driver JDBC não encontrado: {jar}")
                auth_dir = Path(settings.jdbc_auth_dir).expanduser().resolve()
                configured_jvm = os.environ.get("GODATA_JVM_PATH")
                jvm = str(Path(configured_jvm).resolve()) if configured_jvm else jpype.getDefaultJVMPath()
                jpype.startJVM(jvm, f"-Djava.library.path={auth_dir}", classpath=[str(jar)], convertStrings=True)
            driver = jpype.JClass("com.microsoft.sqlserver.jdbc.SQLServerDataSource")
        return jpype, driver
    except Exception as exc:
        raise JdbcError("Não foi possível inicializar o runtime JDBC") from exc


def parse_server(server: str) -> tuple[str, str | None, int | None]:
    # SQL Server conventions: host,port; host:port; host\\instance.
    host, instance, port = server, None, None
    if "," in host:
        host, raw = host.rsplit(",", 1)
        if not raw.isdecimal():
            raise ValueError("Porta SQL Server inválida")
        port = int(raw)
    elif host.count(":") == 1:
        host, raw = host.rsplit(":", 1)
        if not raw.isdecimal():
            raise ValueError("Porta SQL Server inválida")
        port = int(raw)
    if "\\" in host:
        host, instance = host.split("\\", 1)
        if not re.fullmatch(r"[A-Za-z0-9_$-]+", instance):
            raise ValueError("Instância SQL Server inválida")
    if not host or (port is not None and not 1 <= port <= 65535):
        raise ValueError("Servidor ou porta SQL Server inválidos")
    return host, instance, port


def connect(settings: Settings, server: str, database: str, username: str | None, password: str | None):
    host, instance, port = parse_server(server)
    _, data_source = _runtime(settings)
    ds = data_source()
    ds.setServerName(host)
    if instance:
        ds.setInstanceName(instance)
    if port is not None:
        ds.setPortNumber(port)
    ds.setDatabaseName(database)
    ds.setEncrypt(str(settings.encrypt).lower())
    ds.setTrustServerCertificate(settings.trust_server_certificate)
    ds.setLoginTimeout(settings.connection_timeout_seconds)
    ds.setApplicationIntent("ReadWrite")
    if username is None:
        ds.setIntegratedSecurity(True)
        ds.setAuthenticationScheme("NativeAuthentication" if os.name == "nt" else "JavaKerberos")
        return ds.getConnection()
    ds.setIntegratedSecurity(False)
    return ds.getConnection(username, password)


def bind(statement, index: int, value: Any) -> None:
    import jpype
    if value is None:
        statement.setObject(index, None)
    elif isinstance(value, bool):
        statement.setBoolean(index, value)
    elif isinstance(value, int):
        if -(2**63) <= value < 2**63:
            statement.setLong(index, value)
        else:
            statement.setBigDecimal(index, jpype.JClass("java.math.BigDecimal")(str(value)))
    elif isinstance(value, float):
        statement.setDouble(index, value)
    elif isinstance(value, str):
        statement.setNString(index, value)
    else:
        raise JdbcError("Tipo de parâmetro JDBC não suportado")


def read_result(result_set) -> tuple[list[str], list[list[Any]]]:
    metadata = result_set.getMetaData()
    count = metadata.getColumnCount()
    columns = [str(metadata.getColumnLabel(i)) for i in range(1, count + 1)]
    types = [int(metadata.getColumnType(i)) for i in range(1, count + 1)]
    rows = []
    while result_set.next():
        row = []
        for i, kind in enumerate(types, 1):
            if kind in {-2, -3, -4, 2004}:
                raw = result_set.getBytes(i)
                value = None if raw is None else base64.b64encode(bytes(int(b) & 255 for b in raw)).decode("ascii")
            elif kind in {-7, 16}:
                value = bool(result_set.getBoolean(i))
            elif kind in {-6, 5, 4, -5}:
                value = int(result_set.getLong(i))
            elif kind in {6, 7, 8}:
                value = float(result_set.getDouble(i))
            elif kind in {2, 3}:
                raw = result_set.getBigDecimal(i)
                value = None if raw is None else str(raw.toPlainString())
            else:
                raw = result_set.getString(i)
                value = None if raw is None else str(raw)
                if value is not None and kind in {93, -155}:
                    value = value.replace(" ", "T", 1)
            row.append(None if result_set.wasNull() else value)
        rows.append(row)
    return columns, rows


def is_timeout(exc: Exception) -> bool:
    try:
        return str(exc.getSQLState()) in {"HYT00", "HYT01", "S1T00"} or "SQLTimeoutException" in str(type(exc))
    except AttributeError:
        return False


def close_quietly(resource) -> None:
    try:
        resource.close()
    except Exception:
        pass


def rollback_quietly(connection) -> None:
    try:
        connection.rollback()
    except Exception:
        pass
