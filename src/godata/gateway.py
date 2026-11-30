from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Sequence

from .config import Settings
from . import jdbc


class InvalidTargetError(ValueError):
    """Servidor ou banco possui formato inseguro."""


class SqlServerError(RuntimeError):
    """Falha controlada ao carregar o JDBC ou acessar o SQL Server."""


class QueryTimeoutError(SqlServerError):
    """A consulta excedeu o tempo limite configurado."""


class QueryCancelledError(SqlServerError):
    """A consulta foi cancelada explicitamente pelo cliente."""


_SERVER_RE = re.compile(r"^[A-Za-z0-9_.\\,:-]+$")
_DATABASE_RE = re.compile(r"^[A-Za-z0-9_$#@. -]+$")


@dataclass(frozen=True, slots=True)
class QueryResult:
    columns: list[str]
    rows: list[list[Any]]
    rows_affected: int | None
    truncated: bool
    elapsed_ms: int


class SqlServerGateway:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._active_executions: set[str] = set()
        self._active_cursors: dict[str, Any] = {}
        self._cancelled: set[str] = set()
        self._cursor_lock = threading.Lock()
        self._query_slots = threading.BoundedSemaphore(settings.max_concurrent_queries)

    def _validate_target(self, server: str, database: str, username: str | None, password: str | None) -> tuple[str, str]:
        server, database = server.strip(), database.strip()
        if not _SERVER_RE.fullmatch(server) or not _DATABASE_RE.fullmatch(database):
            raise InvalidTargetError("Servidor ou banco possui caracteres inválidos")
        if (username is None) != (password is None) or username == "":
            raise InvalidTargetError("Informe username e password juntos, com username não vazio")
        if username is not None and ("\x00" in username or "\x00" in password):
            raise InvalidTargetError("Credenciais possuem caracteres inválidos")
        try:
            jdbc.parse_server(server)
        except ValueError as exc:
            raise InvalidTargetError(str(exc)) from exc
        return server, database

    def execute(self, server: str, database: str, query: str, parameters: Sequence[Any], *, username: str | None = None, password: str | None = None) -> QueryResult:
        return self._execute(server, database, query, parameters, execution_id=None, username=username, password=password)

    def execute_job(
        self,
        execution_id: str,
        server: str,
        database: str,
        query: str,
        parameters: Sequence[Any],
        *, username: str | None = None, password: str | None = None,
    ) -> QueryResult:
        with self._cursor_lock:
            self._active_executions.add(execution_id)
        try:
            return self._execute(server, database, query, parameters, execution_id=execution_id, username=username, password=password)
        finally:
            with self._cursor_lock:
                self._active_executions.discard(execution_id)
                self._active_cursors.pop(execution_id, None)
                self._cancelled.discard(execution_id)

    def cancel(self, execution_id: str) -> bool:
        with self._cursor_lock:
            if execution_id not in self._active_executions:
                return False
            self._cancelled.add(execution_id)
            cursor = self._active_cursors.get(execution_id)
        if cursor is None:
            return False
        cursor.cancel()
        return True

    def _execute(
        self,
        server: str,
        database: str,
        query: str,
        parameters: Sequence[Any],
        execution_id: str | None,
        username: str | None = None,
        password: str | None = None,
    ) -> QueryResult:
        with self._query_slots:
            return self._execute_with_slot(server, database, query, parameters, execution_id, username, password)

    def _execute_with_slot(
        self,
        server: str,
        database: str,
        query: str,
        parameters: Sequence[Any],
        execution_id: str | None,
        username: str | None = None,
        password: str | None = None,
    ) -> QueryResult:
        started = time.perf_counter()
        server, database = self._validate_target(server, database, username, password)
        connection = statement = None
        committed = False
        try:
            connection = jdbc.connect(self.settings, server, database, username, password)
            connection.setAutoCommit(False)
            statement = connection.prepareStatement(query)
            statement.setQueryTimeout(self.settings.query_timeout_seconds)
            for index, value in enumerate(parameters, 1):
                jdbc.bind(statement, index, value)
            if execution_id is not None:
                with self._cursor_lock:
                    self._active_cursors[execution_id] = statement
                    if execution_id in self._cancelled:
                        raise QueryCancelledError("A consulta foi cancelada")
            has_rows = statement.execute()
            rows_affected = 0
            columns: list[str] = []
            rows: list[list[Any]] = []
            captured = False
            # Drain all results to surface later batch errors before committing,
            # but preserve the API contract of returning the first result set.
            while True:
                if has_rows:
                    result_set = statement.getResultSet()
                    try:
                        if not captured:
                            columns, rows = jdbc.read_result(result_set)
                            captured = True
                    finally:
                        result_set.close()
                else:
                    count = statement.getUpdateCount()
                    if count == -1:
                        break
                    if not captured:
                        rows_affected += int(count)
                has_rows = statement.getMoreResults()
            if execution_id is not None:
                with self._cursor_lock:
                    if execution_id in self._cancelled:
                        raise QueryCancelledError("A consulta foi cancelada")
                    self._active_cursors.pop(execution_id, None)
            connection.commit()
            committed = True
            return QueryResult(columns, rows, rows_affected, False, round((time.perf_counter() - started) * 1000))
        except jdbc.JdbcError as exc:
            if execution_id is not None:
                with self._cursor_lock:
                    if execution_id in self._cancelled:
                        raise QueryCancelledError("A consulta foi cancelada") from exc
            if jdbc.is_timeout(exc):
                raise QueryTimeoutError("O tempo limite da consulta expirou") from exc
            raise SqlServerError("Falha no acesso JDBC ao SQL Server") from exc
        except Exception as exc:
            if isinstance(exc, SqlServerError):
                raise
            if execution_id is not None:
                with self._cursor_lock:
                    if execution_id in self._cancelled:
                        raise QueryCancelledError("A consulta foi cancelada") from exc
            if jdbc.is_timeout(exc):
                raise QueryTimeoutError("O tempo limite da consulta expirou") from exc
            raise SqlServerError("Falha no acesso JDBC ao SQL Server") from exc
        finally:
            if execution_id is not None:
                with self._cursor_lock:
                    self._active_cursors.pop(execution_id, None)
            if statement is not None:
                jdbc.close_quietly(statement)
            if connection is not None:
                if not committed:
                    jdbc.rollback_quietly(connection)
                jdbc.close_quietly(connection)

    def list_databases(self, server: str) -> list[dict[str, Any]]:
        result = self.execute(server, "master", """
            SELECT name FROM sys.databases
            WHERE state = 0 AND HAS_DBACCESS(name) = 1
            ORDER BY name
        """, [])
        return [{"name": row[0]} for row in result.rows]

    def list_schemas(self, server: str, database: str) -> list[dict[str, Any]]:
        result = self.execute(server, database, """
            SELECT name FROM sys.schemas
            WHERE name NOT IN ('sys', 'INFORMATION_SCHEMA')
            ORDER BY name
        """, [])
        return [{"name": row[0]} for row in result.rows]

    def list_tables(self, server: str, database: str, schema: str | None = None) -> list[dict[str, Any]]:
        result = self.execute(server, database, """
            SELECT s.name, o.name, CASE o.type WHEN 'U' THEN 'table' ELSE 'view' END
            FROM sys.objects AS o
            JOIN sys.schemas AS s ON s.schema_id = o.schema_id
            WHERE o.type IN ('U', 'V') AND o.is_ms_shipped = 0
              AND (? IS NULL OR s.name = ?)
            ORDER BY s.name, o.name
        """, [schema, schema])
        return [{"schema_name": row[0], "name": row[1], "type": row[2]} for row in result.rows]

    def list_columns(self, server: str, database: str, schema: str, table: str) -> list[dict[str, Any]]:
        result = self.execute(server, database, """
            SELECT s.name, o.name, c.name, c.column_id, t.name,
                   c.max_length, c.precision, c.scale, c.is_nullable
            FROM sys.columns AS c
            JOIN sys.objects AS o ON o.object_id = c.object_id
            JOIN sys.schemas AS s ON s.schema_id = o.schema_id
            JOIN sys.types AS t ON t.user_type_id = c.user_type_id
            WHERE o.type IN ('U', 'V') AND s.name = ? AND o.name = ?
            ORDER BY c.column_id
        """, [schema, table])
        return [{
            "schema_name": row[0], "table_name": row[1], "name": row[2], "ordinal": row[3],
            "data_type": row[4], "max_length": row[5], "precision": row[6], "scale": row[7],
            "nullable": row[8],
        } for row in result.rows]
