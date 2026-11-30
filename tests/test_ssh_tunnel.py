import subprocess
from types import SimpleNamespace

import pytest

from godata import ssh_tunnel


def test_candidate_domains():
    assert ssh_tunnel.candidates("localhostrun", "\x1b[32mhttps://abc.lhr.life\x1b[0m https://abc.lhr.life https://localhost.run.evil.test") == ["https://abc.lhr.life"]
    assert ssh_tunnel.candidates("serveo", "Forwarding HTTPS from https://test.serveousercontent.com") == ["https://test.serveousercontent.com"]
    assert ssh_tunnel.candidates("serveo", "https://serveo.net https://fake-serveo.net") == []


def test_reject_unverified_host_key():
    with pytest.raises(RuntimeError):
        ssh_tunnel.verified_host_key("localhostrun", "localhost.run ssh-ed25519 YWJj")


def test_keep_first_success(monkeypatch, tmp_path):
    calls = []
    process = object()
    def start(provider, directory, app):
        calls.append(provider)
        return process, "https://a.lhr.life"
    monkeypatch.setattr(ssh_tunnel, "start", start)
    assert ssh_tunnel.select(["localhostrun", "serveo"], tmp_path, SimpleNamespace(poll=lambda: None)) == (process, "https://a.lhr.life", "localhostrun")
    assert calls == ["localhostrun"]


def test_fallback(monkeypatch, tmp_path):
    calls = []
    process = object()
    def start(provider, directory, app):
        calls.append(provider)
        if provider == "localhostrun":
            raise subprocess.TimeoutExpired("ssh", 10)
        return process, "https://a.serveousercontent.com"
    monkeypatch.setattr(ssh_tunnel, "start", start)
    assert ssh_tunnel.select(["localhostrun", "serveo"], tmp_path, SimpleNamespace(poll=lambda: None))[2] == "serveo"
    assert calls == ["localhostrun", "serveo"]


def test_no_provider_returns_local(monkeypatch, tmp_path):
    def start(*args):
        raise OSError("Unavailable")
    monkeypatch.setattr(ssh_tunnel, "start", start)
    assert ssh_tunnel.select(["localhostrun", "serveo"], tmp_path, SimpleNamespace(poll=lambda: None)) == (None, None, None)
