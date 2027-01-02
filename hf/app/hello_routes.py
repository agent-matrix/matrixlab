"""Opt-in loopback routes for the pinned hello observation and its independent check.

Off unless MATRIXLAB_HELLO_PILOT=1. Callers need the Space's own key and must
connect from loopback. The observer runs the one pinned, network-isolated call
and keeps its record in a private database. The oracle only reads that record
and never accepts a verdict from a worker. Results are calibration only.
"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import sys
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel

from . import hello_oracle as oracle
from . import mcp_sandbox as lab

LOOPBACK = frozenset({"127.0.0.1", "::1"})
PROBE = "import socket;s=socket.socket();s.settimeout(1);s.connect(('192.0.2.1',9))"


class Observe(BaseModel):
    job: str
    task: dict


class Verify(BaseModel):
    task: dict
    receipt: dict
    artifact: dict


def settings(env=None):
    """Return (checkout, database, stop file), or None when the pilot is off."""
    env = os.environ if env is None else env
    if env.get("MATRIXLAB_HELLO_PILOT") != "1":
        return None
    values = []
    for name in ("MATRIX_HELLO_ROOT", "MATRIXLAB_HELLO_DB", "MATRIXLAB_HELLO_STOP_FILE"):
        value = env.get(name, "").strip()
        if not value:
            raise RuntimeError(f"{name} is required when MATRIXLAB_HELLO_PILOT=1")
        values.append(Path(value))
    return tuple(values)


async def isolation() -> dict:
    """Start a throwaway process in the same sandbox as the tool and try to reach out."""
    report = {"provider": "unshare-user-net", "revision": oracle.REVISION,
              "network": "unknown", "probe": "failed"}
    try:
        process = await asyncio.create_subprocess_exec(
            "unshare", "--user", "--map-root-user", "--net", "--", sys.executable, "-I", "-c", PROBE,
            env={"PATH": os.defpath}, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE)
        _, stderr = await asyncio.wait_for(process.communicate(), 10)
    except (OSError, asyncio.TimeoutError):
        return report
    # Only a refused route inside a started namespace counts. A missing tool proves nothing.
    if process.returncode == 1 and b"Network is unreachable" in stderr:
        report.update(network="none", probe="blocked")
    elif process.returncode == 0:
        report.update(network="open", probe="connected")
    return report


def build(configured) -> APIRouter:
    checkout, database, stop_file = configured

    def stopped(_job) -> bool:
        return stop_file.exists()

    observer = oracle.SessionObserver(database, checkout, stopped=stopped)
    reader = oracle.HelloOracle(database, stopped=stopped)
    router = APIRouter(prefix="/hello", tags=["hello-pilot"])

    def trusted(request: Request, authorization: str | None) -> None:
        lab.require_token(authorization)
        if (request.client.host if request.client else "") not in LOOPBACK:
            raise HTTPException(status_code=401, detail="loopback only")

    @router.get("/isolation")
    async def isolation_report(request: Request, authorization: str | None = Header(default=None)):
        trusted(request, authorization)
        return await isolation()

    @router.post("/observe")
    async def observe(body: Observe, request: Request,
                      authorization: str | None = Header(default=None)):
        """Run the one admitted call. A replay is refused, never repeated."""
        trusted(request, authorization)
        try:
            return await observer.capture(body.job, body.task)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail="outside the hello profile") from exc
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail="already observed") from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail="outcome needs reconciliation") from exc

    @router.post("/verify")
    def verify(body: Verify, request: Request, authorization: str | None = Header(default=None)):
        """Judge the private observation. The caller's artifact is compared, never trusted."""
        trusted(request, authorization)
        try:
            return reader.verify(body.task, body.receipt, body.artifact)
        except (PermissionError, KeyError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="cannot verify this task") from exc

    return router


CONFIGURED = settings()
router = build(CONFIGURED) if CONFIGURED else None
