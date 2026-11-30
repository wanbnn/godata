import threading

import pytest

from godata.config import Settings
from godata.gateway import InvalidTargetError, QueryCancelledError, QueryTimeoutError, SqlServerGateway
from godata import jdbc


class Statement:
    def __init__(self, has_rows=True):
        self.has_rows = has_rows
        self.count = 3
        self.bound = []
        self.timeout = None
        self.closed = False

    def setQueryTimeout(self, value):
        self.timeout = value

    def execute(self):
        return self.has_rows

    def getResultSet(self):
        return self

    def getUpdateCount(self):
        return self.count

    def getMoreResults(self):
        self.count = -1
        return False

    def close(self):
        self.closed = True


class Connection:
    def __init__(self, statement):
        self.statement = statement
        self.committed = self.rolled_back = self.closed = False

    def setAutoCommit(self, value):
        assert value is False

    def prepareStatement(self, query):
        return self.statement

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


def setup(monkeypatch, statement):
    connection = Connection(statement)
    monkeypatch.setattr(jdbc, "connect", lambda *args: connection)
    monkeypatch.setattr(jdbc, "bind", lambda stmt, index, value: stmt.bound.append((index, value)))
    monkeypatch.setattr(jdbc, "read_result", lambda rs: (["value"], [[7]]))
    return connection


def test_query_timeout_and_parameters(monkeypatch):
    statement = Statement()
    connection = setup(monkeypatch, statement)
    result = SqlServerGateway(Settings(api_key="a"*32, query_timeout_seconds=42)).execute("sql01", "ERP", "SELECT ?", [7])
    assert result.rows == [[7]]
    assert statement.timeout == 42
    assert statement.bound == [(1, 7)]
    assert connection.committed and connection.closed and statement.closed
    assert not connection.rolled_back


def test_write(monkeypatch):
    connection = setup(monkeypatch, Statement(False))
    result = SqlServerGateway(Settings(api_key="a"*32)).execute("sql01", "ERP", "DELETE FROM clientes", [])
    assert result.rows_affected == 3
    assert result.columns == []
    assert connection.committed


def test_timeout_rollback(monkeypatch):
    class Timeout(Exception):
        def getSQLState(self):
            return "HYT00"
    class Failing(Statement):
        def execute(self):
            raise Timeout()
    connection = setup(monkeypatch, Failing())
    with pytest.raises(QueryTimeoutError):
        SqlServerGateway(Settings(api_key="a"*32)).execute("sql01", "ERP", "SELECT 1", [])
    assert connection.rolled_back and connection.closed and not connection.committed


def test_cancel(monkeypatch):
    started, cancelled = threading.Event(), threading.Event()
    class Cancellable(Statement):
        def execute(self):
            started.set()
            assert cancelled.wait(2)
            raise RuntimeError("cancelled")
        def cancel(self):
            cancelled.set()
    connection = setup(monkeypatch, Cancellable())
    gateway = SqlServerGateway(Settings(api_key="a"*32))
    errors = []
    def run():
        try:
            gateway.execute_job("job", "sql01", "ERP", "WAITFOR", [])
        except Exception as exc:
            errors.append(exc)
    worker = threading.Thread(target=run)
    worker.start()
    assert started.wait(2)
    assert gateway.cancel("job")
    worker.join(2)
    assert not worker.is_alive()
    assert isinstance(errors[0], QueryCancelledError)
    assert connection.rolled_back


@pytest.mark.parametrize("server,expected", [
    ("sql01", ("sql01", None, None)),
    (r"sql01\PROD", ("sql01", "PROD", None)),
    ("sql01,1433", ("sql01", None, 1433)),
    ("sql01:1433", ("sql01", None, 1433)),
])
def test_server_parsing(server, expected):
    assert jdbc.parse_server(server) == expected


def test_invalid_port():
    with pytest.raises(InvalidTargetError):
        SqlServerGateway(Settings(api_key="a"*32)).execute("sql01,99999", "ERP", "SELECT 1", [])
