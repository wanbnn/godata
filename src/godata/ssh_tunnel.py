"""Optional public SSH tunnels. Only use on explicitly authorized networks."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

# Published Ed25519 fingerprints:
# https://localhost.run/docs/security and https://serveo.net/docs/
PROVIDERS = {
    "localhostrun": ("localhost.run", "nokey", "pG6qrBxubYfWa1Zadu/V0NUgjEDiBds/7e2xzte/QNM",
                     ("lhr.life", "lhr.rocks", "localhost.run")),
    "serveo": ("serveo.net", "godata", "GnmVK+70U6GqbupoV+gg7LnHHUsW1IjrK0cLqvDJxIk",
               ("serveo.net", "serveousercontent.com")),
}
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
URL = re.compile(r"https://([a-z0-9][a-z0-9.-]*[a-z0-9])", re.I)


def candidates(provider: str, text: str) -> list[str]:
    suffixes = PROVIDERS[provider][3]
    hosts = [match.group(1).lower() for match in URL.finditer(ANSI.sub("", text))]
    return list(dict.fromkeys("https://" + host for host in hosts
                             if any(host.endswith("." + suffix) for suffix in suffixes)))


def verified_host_key(provider: str, scan_output: str) -> str:
    host, _, pin, _ = PROVIDERS[provider]
    for line in scan_output.splitlines():
        fields = line.split()
        if len(fields) != 3 or fields[0] != host or fields[1] != "ssh-ed25519":
            continue
        try:
            blob = base64.b64decode(fields[2], validate=True)
        except ValueError:
            continue
        fingerprint = base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")
        if secrets.compare_digest(fingerprint, pin):
            return line + "\n"
    raise RuntimeError("Chave SSH não corresponde à documentação oficial")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def probe(url: str, provider: str) -> bool:
    """No SQL or API key is sent to a public health check."""
    nonce = secrets.token_hex(16)
    headers = {"Accept": "application/json", "X-Request-ID": nonce}
    if provider == "serveo":
        headers["serveo-skip-browser-warning"] = "true"
    request = urllib.request.Request(url + "/health", headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=4) as response:
            return (response.status == 200 and response.headers.get("X-Request-ID") == nonce
                    and json.loads(response.read(4096)).get("service") == "godata")
    except (OSError, ValueError, AttributeError):
        return False


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def start(provider: str, directory: Path, app):
    """Returns (process, HTTPS URL) only after the public health check succeeds."""
    ssh = shutil.which("ssh.exe") or shutil.which("ssh")
    if not ssh:
        raise RuntimeError("Cliente OpenSSH não encontrado")
    scan = Path(ssh).with_name("ssh-keyscan.exe" if os.name == "nt" else "ssh-keyscan")
    if not scan.is_file():
        raise RuntimeError("ssh-keyscan não encontrado")
    directory.mkdir(parents=True, exist_ok=True)
    host, user, _, _ = PROVIDERS[provider]
    result = subprocess.run([str(scan), "-T", "5", "-t", "ed25519", host],
                            capture_output=True, text=True, timeout=10)
    known_hosts = directory / f"{provider}.known_hosts"
    known_hosts.write_text(verified_host_key(provider, result.stdout), encoding="ascii")
    empty_config = directory / "ssh-empty-config"
    empty_config.write_text("", encoding="ascii")
    log = directory / f"{provider}.log"
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    args = [
        ssh, "-F", str(empty_config), "-T", "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=yes", "-o", f'UserKnownHostsFile="{known_hosts.as_posix()}"',
        "-o", "GlobalKnownHostsFile=none",
        "-o", "HostKeyAlgorithms=ssh-ed25519", "-o", "IdentitiesOnly=yes",
        "-o", "IdentityFile=none", "-o", "IdentityAgent=none", "-o", "ForwardAgent=no",
        "-o", "ConnectTimeout=8", "-o", "ExitOnForwardFailure=yes",
        "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=2",
        "-R", "80:127.0.0.1:4400", f"{user}@{host}",
    ]
    if provider == "serveo":
        args.append("--https-only")
    with log.open("wb") as handle:
        process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=handle,
                                   stderr=subprocess.STDOUT, creationflags=flags)
    keep = False
    try:
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline and app.poll() is None and process.poll() is None:
            with log.open("rb") as handle:
                handle.seek(max(0, log.stat().st_size - 65536))
                output = handle.read().decode("utf-8", errors="replace")
            for url in candidates(provider, output):
                if probe(url, provider) and process.poll() is None:
                    keep = True
                    return process, url
            time.sleep(1)
        raise RuntimeError("Túnel não passou na verificação HTTPS")
    finally:
        if not keep:
            stop(process)


def select(providers, directory, app):
    for provider in providers:
        if app.poll() is not None:
            break
        print(f"Verificando {provider}...", flush=True)
        try:
            process, url = start(provider, directory, app)
            return process, url, provider
        except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
            print(f"{provider} indisponível ({type(exc).__name__}).", flush=True)
    return None, None, None
