"""A real shell in the private sandbox, for the Terminal page of Matrix OS or an AI agent.

The token is always needed. Each shell has its own temporary folder, which is
deleted when it closes, and never sees this Space's own variables.

  POST /shell {cols, rows}            -> {id}
  GET  /shell/{id}/output?after=N     -> bytes from position N; waits up to `wait` seconds for some
  POST /shell/{id}/input {data}       POST /shell/{id}/resize {cols, rows}       POST /shell/{id}/close
"""
from __future__ import annotations

import fcntl
import os
import pty
import secrets
import shutil
import signal
import struct
import subprocess
import tempfile
import termios
import threading
import time
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException, Response
from pydantic import BaseModel, Field

from app.mcp_sandbox import require_token

router = APIRouter(prefix="/shell", tags=["shell"])

MAX_SHELLS = 6
BUFFER = 256 * 1024
UNREAD_SECONDS = 180   # nobody is reading the output any more
IDLE_SECONDS = 1800    # nothing typed and nothing printed
LONGEST_SECONDS = 4 * 3600
WELCOME = """\
Welcome to MatrixLab, the sandbox of Agent-Matrix.
Python, Node.js, git and the matrix command are installed.
This folder is temporary: it is deleted when you disconnect.
"""


class Size(BaseModel):
    cols: int = Field(default=80, ge=10, le=500)
    rows: int = Field(default=24, ge=3, le=300)


class Text(BaseModel):
    data: str = Field(max_length=100_000)


class Shell:
    def __init__(self, size: Size):
        self.id = secrets.token_urlsafe(24)
        self.home = Path(tempfile.mkdtemp(prefix="shell-"))
        self.changed = threading.Condition()
        self.data, self.start, self.closed = bytearray(WELCOME.replace("\n", "\r\n").encode()), 0, False
        self.opened = self.read_at = self.active_at = time.monotonic()
        self.fd, terminal = pty.openpty()
        self.resize(size)
        env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": str(self.home),
               "TMPDIR": str(self.home), "MATRIX_HOME": str(self.home / ".matrix"), "TERM": "xterm-256color",
               "LANG": "C.UTF-8", "SHELL": "/bin/bash", "PS1": r"\[\e[32m\]matrixlab\[\e[0m\]:\w\$ "}
        for name in ("HTTPS_PROXY", "SSL_CERT_FILE", "PIP_CERT", "GIT_SSL_CAINFO", "NODE_EXTRA_CA_CERTS"):
            if os.environ.get(name):
                env[name] = os.environ[name]
        self.process = subprocess.Popen(
            # setsid --ctty gives the shell its own terminal, so Ctrl-C and job control work
            ["setsid", "--ctty", "bash", "--norc", "--noprofile", "-i"],
            cwd=self.home, env=env, stdin=terminal, stdout=terminal, stderr=terminal)
        os.close(terminal)
        threading.Thread(target=self._pump, daemon=True).start()
        threading.Thread(target=self._watch, daemon=True).start()

    def _pump(self) -> None:
        while True:
            try:
                chunk = os.read(self.fd, 32_768)
            except OSError:  # the shell has ended
                chunk = b""
            if not chunk:
                break
            with self.changed:
                self.active_at = time.monotonic()
                self.data += chunk
                extra = len(self.data) - BUFFER
                if extra > 0:
                    del self.data[:extra]
                    self.start += extra
                self.changed.notify_all()
        self.close()

    def _watch(self) -> None:
        while not self.closed:
            now = time.monotonic()
            if (now - self.read_at > UNREAD_SECONDS or now - self.active_at > IDLE_SECONDS
                    or now - self.opened > LONGEST_SECONDS):
                self.close()
            time.sleep(2)

    def close(self) -> None:
        with self.changed:
            if self.closed:
                return
            self.closed = True
            self.changed.notify_all()
        self._stop_everything()
        shutil.rmtree(self.home, ignore_errors=True)

    def _stop_everything(self) -> None:
        """Every program of this shell, also those left in the background."""
        mark = f"HOME={self.home}".encode()
        for _ in range(3):
            found = False
            for entry in Path("/proc").glob("[0-9]*"):
                try:
                    if mark in (entry / "environ").read_bytes().split(b"\0"):
                        os.kill(int(entry.name), signal.SIGKILL)
                        found = True
                except (OSError, ValueError):
                    continue
            if not found:
                break
            time.sleep(0.05)
        try:
            self.process.wait(5)
        except subprocess.TimeoutExpired:
            pass

    def output(self, after: int, wait: float) -> tuple[int, bytes]:
        end = time.monotonic() + wait
        with self.changed:
            self.read_at = time.monotonic()
            while after >= self.start + len(self.data) and not self.closed and time.monotonic() < end:
                self.changed.wait(max(0.01, end - time.monotonic()))
            self.read_at = time.monotonic()
            after = max(after, self.start)
            return after, bytes(self.data[after - self.start:])

    def write(self, text: str) -> None:
        self.active_at = time.monotonic()
        data = text.encode()
        while data:
            data = data[os.write(self.fd, data):]

    def resize(self, size: Size) -> None:
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", size.rows, size.cols, 0, 0))


_shells: dict[str, Shell] = {}
_lock = threading.Lock()


def _get(shell_id: str) -> Shell:
    shell = _shells.get(shell_id)
    if shell is None:
        raise HTTPException(410, "This shell is closed.")
    return shell


@router.post("")
def open_shell(size: Size, authorization: str | None = Header(default=None)) -> dict:
    require_token(authorization)
    with _lock:
        for key in [k for k, s in _shells.items() if s.closed and time.monotonic() - s.read_at > 60]:
            del _shells[key]
        if sum(not s.closed for s in _shells.values()) >= MAX_SHELLS:
            raise HTTPException(429, f"{MAX_SHELLS} shells are open already. Close one first.")
        shell = Shell(size)
        _shells[shell.id] = shell
    return {"id": shell.id}


@router.get("/{shell_id}/output")
def output(shell_id: str, after: int = 0, wait: float = 4, authorization: str | None = Header(default=None)) -> Response:
    require_token(authorization)
    shell = _get(shell_id)
    position, data = shell.output(max(0, after), min(max(wait, 0), 20))
    if shell.closed and not data:
        raise HTTPException(410, "This shell is closed.")
    return Response(data, media_type="application/octet-stream",
                    headers={"X-Position": str(position), "Cache-Control": "no-store"})


@router.post("/{shell_id}/input")
def write(shell_id: str, body: Text, authorization: str | None = Header(default=None)) -> dict:
    require_token(authorization)
    shell = _get(shell_id)
    try:
        if shell.closed:
            raise OSError
        shell.write(body.data)
    except OSError:
        raise HTTPException(410, "This shell is closed.") from None
    return {"ok": True}


@router.post("/{shell_id}/resize")
def resize(shell_id: str, body: Size, authorization: str | None = Header(default=None)) -> dict:
    require_token(authorization)
    shell = _get(shell_id)
    if not shell.closed:
        shell.resize(body)
    return {"ok": True}


@router.post("/{shell_id}/close")
def close(shell_id: str, authorization: str | None = Header(default=None)) -> dict:
    require_token(authorization)
    _get(shell_id).close()
    return {"ok": True}
