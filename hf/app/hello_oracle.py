"""Private, offline observation and independent evidence for the pinned hello read.

This module is deliberately absent from the public FastAPI routes. The observer
owns a disposable session and a private record. The evidence reader never
executes a tool and never accepts a worker verdict.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import datetime, timedelta, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException

from . import mcp_sandbox as lab

IDENTITY = "isolated-stdio-oracle"
REVISION = "c80b16a581ae8f4114bbc55850c64e7faef2600f"
SOURCE_SHA256 = "504ce3489a042e17f1dc1b662b72c88a9dc18a1c7f5d63e170f59658eb355210"
PROTOCOL = "2024-11-05"
SERVER = {"name": "hello-world-stdio", "version": "0.1.0"}
SCHEMA = {"type": "object", "properties": {}, "required": []}
TEXT = "Hello, stdio World!"
REF = "fixture://hello/response"
SDK = "1.12.4"
PYDANTIC = "2.13.5"


def _now():
    return datetime.now(timezone.utc)


def _digest(value):
    return (
        "sha256:"
        + hashlib.sha256(
            json.dumps(value, sort_keys=True, allow_nan=False).encode()
        ).hexdigest()
    )


def _valid(task, now):
    expected = {
        "type": "matrix.task.v1",
        "target_ref": "fixture://hello/stdio",
        "revision": REVISION,
        "transport": "stdio",
        "tool": "hello",
        "arguments": {},
        "capability": "mcp.hello.read",
        "verifier": IDENTITY,
        "sandbox_required": True,
        "max_tool_calls": 1,
        "max_tokens": 0,
        "max_mxu": 1,
    }
    try:
        issued = datetime.fromisoformat(task["issued_at"].replace("Z", "+00:00"))
        deadline = datetime.fromisoformat(task["deadline"].replace("Z", "+00:00"))
        fields = (
            "run_id",
            "plan_id",
            "step_id",
            "worker",
            "plan_digest",
            "tenant_id",
            "workspace_id",
            "effect_key",
        )
        return (
            all(isinstance(task[k], str) and task[k].strip() for k in fields)
            and task["worker"] != IDENTITY
            and task["task_id"] == task["step_id"]
            and task["effect_key"]
            == _digest(
                [task[k] for k in ("tenant_id", "workspace_id", "run_id", "step_id")]
            )
            and _digest({k: task.get(k) for k in expected}) == _digest(expected)
            and issued.utcoffset() is not None
            and issued <= now < deadline <= issued + timedelta(seconds=30)
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


async def _start(directory):
    # The only command. No client-supplied path, arguments, inherited token or host fallback.
    return await asyncio.create_subprocess_exec(
        "unshare",
        "--user",
        "--map-root-user",
        "--net",
        "--",
        sys.executable,
        "-I",
        "-B",
        "server_stdio.py",
        cwd=directory,
        env={
            "HOME": str(directory),
            "TMPDIR": str(directory),
            "LANG": "C.UTF-8",
            "PATH": os.defpath,
        },
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=65536,
    )


async def _request(session, method, params):
    reply = await lab._rpc(session, method, params)
    if (
        reply.get("jsonrpc") != "2.0"
        or type(reply.get("id")) is not int
        or reply["id"] != session.rpc_id
        or not isinstance(reply.get("result"), dict)
    ):
        raise ValueError("invalid stdio reply")
    return reply["result"]


async def _observe(directory, job, observation, stopped):
    proc = await _start(directory)
    session = lab.Session(
        id="verify_" + uuid4().hex,
        entity_id="hello",
        workdir=directory,
        start_command="pinned-hello",
        install_command=None,
        process=proc,
    )
    try:
        ready = await _request(
            session,
            "initialize",
            {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "matrixlab-observer", "version": "1.0"},
            },
        )
        if (
            ready.get("protocolVersion") != PROTOCOL
            or ready.get("serverInfo") != SERVER
            or not isinstance(ready.get("capabilities", {}).get("tools"), dict)
        ):
            raise ValueError("unexpected server")
        await lab._send_json(
            proc,
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        )
        listing = await _request(session, "tools/list", {})
        tools = listing.get("tools")
        if (
            listing.get("nextCursor") is not None
            or not isinstance(tools, list)
            or len(tools) != 1
            or tools[0].get("name") != "hello"
            or tools[0].get("inputSchema") != SCHEMA
        ):
            raise ValueError("unexpected schema")
        if stopped(job) is not False:
            observation["status"] = "cancelled"
            return
        observation["calls"] = 1
        result = await _request(
            session, "tools/call", {"name": "hello", "arguments": {}}
        )
        proc.stdin.close()
        if await proc.stdout.readline() or await proc.wait() != 0:
            raise ValueError("incomplete exchange")
        content = result.get("content")
        if (
            result.get("isError", False) is not False
            or "structuredContent" in result
            or not isinstance(content, list)
            or len(content) != 1
            or not isinstance(content[0], dict)
            or content[0].get("type") != "text"
            or not isinstance(content[0].get("text"), str)
        ):
            raise ValueError("missing text evidence")
        observation.update(
            status="observed",
            exact=content == [{"type": "text", "text": TEXT}],
            digest=_digest(content[0]["text"]),
        )
    finally:
        proc.stdin.close()
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.communicate()


class SessionObserver:
    """Trusted transport port for one admitted driver task. Owns the sole write handle."""

    def __init__(self, database: Path, checkout: Path, *, stopped, clock=_now):
        self.database = database
        self.source = checkout / "agents/hello_world/server_stdio.py"
        self.stopped = stopped
        self.clock = clock
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS observation(
                binding TEXT PRIMARY KEY, effect TEXT UNIQUE, job TEXT UNIQUE, data TEXT)""")

    async def capture(self, job, task):
        """Called only after Guardian and Treasury admission. Do not retry unknown outcomes."""
        if (
            not isinstance(job, str)
            or not job.strip()
            or not _valid(task, self.clock())
        ):
            raise PermissionError("outside the hello profile")
        fingerprint = _digest(task)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute(
                "INSERT INTO observation(binding,effect,job) VALUES(?,?,?)",
                (fingerprint, task["effect_key"], job),
            )
        record = {"status": "uncertain", "calls": 0}
        try:
            if self.stopped(job) is not False:
                record["status"] = "cancelled"
            else:
                source = self.source.read_bytes()
                if (
                    hashlib.sha256(source).hexdigest() != SOURCE_SHA256
                    or version("mcp") != SDK
                    or version("pydantic") != PYDANTIC
                ):
                    raise ValueError("fixture environment mismatch")
                with tempfile.TemporaryDirectory(prefix="lm010-") as tmp:
                    directory = Path(tmp)
                    (directory / "server_stdio.py").write_bytes(source)
                    deadline = datetime.fromisoformat(
                        task["deadline"].replace("Z", "+00:00")
                    )
                    timeout = min(15.0, (deadline - self.clock()).total_seconds())
                    await asyncio.wait_for(
                        _observe(directory, job, record, self.stopped), timeout=timeout
                    )
        except (
            OSError,
            ValueError,
            TypeError,
            AttributeError,
            RuntimeError,
            HTTPException,
            asyncio.TimeoutError,
            PackageNotFoundError,
            asyncio.IncompleteReadError,
        ):
            record["status"] = "uncertain"
        if self.stopped(job) is not False:
            record["status"] = "cancelled"
        elif not _valid(task, self.clock()):
            record["status"] = "uncertain"
        record["observed_at"] = self.clock().isoformat()
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute(
                "UPDATE observation SET data=? WHERE binding=?",
                (json.dumps(record), fingerprint),
            )
        if record["status"] == "uncertain" and record["calls"]:
            raise RuntimeError("unconfirmed tool outcome requires reconciliation")
        artifacts = []
        if record["status"] == "observed":
            # Never return arbitrary server output, even on a mismatch.
            artifacts = [{"ref": REF, "digest": record["digest"]}]
            if record["exact"]:
                artifacts[0]["text"] = TEXT
        status = {
            "observed": "completed",
            "uncertain": "failed",
            "cancelled": "cancelled",
        }[record["status"]]
        return {
            "run_id": job,
            "binding_digest": fingerprint,
            "status": status,
            "tool_calls": record["calls"],
            "tokens": 0,
            "artifacts": artifacts,
        }


class HelloOracle:
    """Matrix OS independent verifier. Supply a protected observer database read-only."""

    identity = IDENTITY

    def __init__(self, database: Path, *, stopped, clock=_now):
        self.uri = database.resolve().as_uri() + "?mode=ro"
        self.stopped = stopped
        self.clock = clock

    def _record(self, task, receipt, now):
        if not _valid(task, now) or receipt.get("binding_digest") != _digest(task):
            return {}
        try:
            with closing(sqlite3.connect(self.uri, uri=True)) as db:
                row = db.execute(
                    "SELECT data FROM observation WHERE binding=? AND effect=? AND job=?",
                    (receipt["binding_digest"], task["effect_key"], receipt["run_id"]),
                ).fetchone()
            if row and row[0]:
                data = json.loads(row[0])
                issued = datetime.fromisoformat(
                    task["issued_at"].replace("Z", "+00:00")
                )
                if issued <= datetime.fromisoformat(data["observed_at"]) <= now:
                    return data
        except (sqlite3.Error, TypeError, KeyError, ValueError):
            return {}
        return {}

    def verify(self, task, receipt, artifact):
        """Produce v2 evidence only from the scoped observation and exact artifact."""
        now = self.clock()
        data = self._record(task, receipt, now)
        job = receipt.get("run_id", "")
        status, verdict = "uncertain", "uncertain"
        if data.get("status") == "cancelled" or self.stopped(job) is not False:
            status = "cancelled"
        elif (
            data.get("status") == "observed"
            and data.get("calls") == 1
            and isinstance(artifact, dict)
            and artifact.get("ref") == REF
            and data.get("digest")
        ):
            matches = (
                data.get("exact") is True
                and data["digest"] == _digest(TEXT)
                and artifact.get("text") == TEXT
                and artifact.get("digest", data["digest"]) == data["digest"]
                and set(artifact) <= {"ref", "text", "digest"}
            )
            if matches:
                status, verdict = "passed", "pass"
            elif data.get("exact") is False or "text" in artifact:
                status, verdict = "failed", "fail"
        provenance = {
            key: task.get(key, "")
            for key in (
                "tenant_id",
                "workspace_id",
                "effect_key",
                "plan_digest",
                "revision",
            )
        }
        provenance.update(
            binding_digest=_digest(task),
            hive_run_id=job,
            transport="stdio",
            publication_eligible=False,
            ranking_eligible=False,
        )
        steps = []
        reviews = []
        if verdict in ("pass", "fail"):
            provenance.update(
                source_sha256=SOURCE_SHA256,
                protocol=PROTOCOL,
                sdk=SDK,
                pydantic=PYDANTIC,
                environment="isolated-hello",
                observed_at=data["observed_at"],
            )
            steps = [
                {
                    "step_id": task["step_id"],
                    "checks": [
                        {
                            "criterion": "Exact text Hello, stdio World!",
                            "verifier": IDENTITY,
                            "result": verdict,
                        }
                    ],
                    "artifacts": [{"ref": REF, "digest": data["digest"]}],
                }
            ]
            reviews = [{"reviewer": IDENTITY, "verdict": verdict}]
        return {
            "schema_version": "2.0",
            "run_id": task["run_id"],
            "plan_id": task["plan_id"],
            "created_at": now.isoformat(),
            "status": status,
            "verdict": verdict,
            "step_evidence": steps,
            "independent_reviews": reviews,
            "provenance": provenance,
        }
