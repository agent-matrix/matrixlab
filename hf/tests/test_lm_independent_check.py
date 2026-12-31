"""Isolated observation is required, even for an apparently successful worker."""

import asyncio
import hashlib
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import hello_oracle as oracle
from app import mcp_sandbox as lab

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)


def task():
    return {
        "run_id": "run",
        "plan_id": "plan",
        "step_id": "step",
        "task_id": "step",
        "plan_digest": "plan-digest",
        "tenant_id": "tenant",
        "workspace_id": "work",
        "worker": "driver",
        "effect_key": oracle._digest(["tenant", "work", "run", "step"]),
        "issued_at": NOW.isoformat(),
        "deadline": (NOW + timedelta(seconds=30)).isoformat(),
        "type": "matrix.task.v1",
        "target_ref": "fixture://hello/stdio",
        "revision": oracle.REVISION,
        "transport": "stdio",
        "tool": "hello",
        "arguments": {},
        "capability": "mcp.hello.read",
        "verifier": oracle.IDENTITY,
        "sandbox_required": True,
        "max_tool_calls": 1,
        "max_tokens": 0,
        "max_mxu": 1,
    }


@pytest.fixture
def ports(tmp_path):
    db = tmp_path / "proof.db"
    stopped = Mock(return_value=False)
    clock = Mock(return_value=NOW)
    root = Path(os.environ.get("MATRIX_HELLO_ROOT", str(tmp_path)))
    return (
        oracle.SessionObserver(db, root, stopped=stopped, clock=clock),
        oracle.HelloOracle(db, stopped=stopped, clock=clock),
    )


def receipt(binding):
    return {"run_id": "job", "binding_digest": oracle._digest(binding)}


def test_missing_record_and_worker_self_review(ports):
    _, reader = ports
    binding = task()
    fake = {
        "ref": oracle.REF,
        "text": oracle.TEXT,
        "status": "passed",
        "verdict": "pass",
    }
    assert reader.verify(binding, receipt(binding), fake)["verdict"] == "uncertain"
    binding["worker"] = oracle.IDENTITY
    assert reader.verify(binding, receipt(binding), fake)["step_evidence"] == []


def test_missing_checkout_cannot_verify(ports, tmp_path):
    observer, reader = ports
    observer.source = tmp_path / "absent"
    binding = task()
    report = asyncio.run(observer.capture("job", binding))
    assert report["tool_calls"] == 0 and report["status"] == "failed"
    assert reader.verify(binding, receipt(binding), {})["verdict"] == "uncertain"


@pytest.mark.parametrize(
    "change",
    [
        {"worker": oracle.IDENTITY},
        {"revision": "current"},
        {"tool": "write"},
        {"arguments": {"other": True}},
        {"sandbox_required": 1},
        {"max_tokens": True},
        {"tenant_id": "other"},
        {"task_id": "other"},
        {"deadline": NOW.isoformat()},
    ],
)
def test_bad_context_rejected_before_start(ports, change, monkeypatch):
    observer, _ = ports
    start = AsyncMock()
    monkeypatch.setattr(oracle, "_start", start)
    with pytest.raises(PermissionError):
        asyncio.run(observer.capture("job", dict(task(), **change)))
    start.assert_not_awaited()


@pytest.mark.parametrize(
    "scenario",
    ["pass", "wrong", "missing_isolation", "cancelled", "bad_schema", "interrupted"],
)
def test_observation_and_teardown(ports, monkeypatch, scenario):
    if not os.getenv("MATRIX_HELLO_ROOT"):
        pytest.skip("set MATRIX_HELLO_ROOT to the pinned local hello checkout")
    observer, reader = ports
    binding = task()
    start = oracle._start
    request = oracle._request
    children = []
    folders = []

    async def launch(directory):
        folders.append(directory)
        if scenario == "missing_isolation":
            raise OSError("no namespaces")
        process = await start(directory)
        children.append(process)
        return process

    async def intercept(session, method, params):
        result = await request(session, method, params)
        if method == "tools/list" and scenario == "bad_schema":
            result["tools"][0]["inputSchema"]["properties"] = {"write": {}}
        if method == "tools/call":
            if scenario == "interrupted":
                raise RuntimeError("no response")
            if scenario == "wrong":
                result["content"][0]["text"] = "wrong greeting"
        return result

    monkeypatch.setattr(oracle, "_start", launch)
    monkeypatch.setattr(oracle, "_request", intercept)
    if scenario == "cancelled":
        observer.stopped.side_effect = [False, True, True, True]
    if scenario == "interrupted":
        with pytest.raises(RuntimeError, match="reconciliation"):
            asyncio.run(observer.capture("job", binding))
        report = {"artifacts": []}
    else:
        report = asyncio.run(observer.capture("job", binding))
    assert len(folders) == 1 and not folders[0].exists()
    for process in children:
        assert process.returncode is not None and process.stdin.is_closing()
        with pytest.raises(ChildProcessError):
            os.waitpid(process.pid, os.WNOHANG)
    with pytest.raises(sqlite3.IntegrityError):
        asyncio.run(observer.capture("again", binding))
    artifact = (report["artifacts"] or [{}])[0]
    proof = reader.verify(binding, receipt(binding), artifact)
    assert proof["verdict"] == {"pass": "pass", "wrong": "fail"}.get(
        scenario, "uncertain"
    )
    assert not proof["provenance"]["publication_eligible"]
    assert "wrong greeting" not in json.dumps(proof)
    if scenario == "cancelled":
        assert proof["status"] == "cancelled" and report["tool_calls"] == 0
    if scenario == "wrong":
        assert children[0].returncode == 0
    if scenario != "pass":
        return
    assert proof["step_evidence"][0]["checks"] and report["tool_calls"] == 1
    assert (
        reader.verify(binding, receipt(binding), dict(artifact, text="corrupt"))[
            "verdict"
        ]
        == "fail"
    )
    assert (
        reader.verify(binding, dict(receipt(binding), run_id="other"), artifact)[
            "verdict"
        ]
        == "uncertain"
    )
    assert reader.verify(binding, receipt(binding), {})["verdict"] == "uncertain"
    assert (
        reader.verify(
            dict(binding, worker=reader.identity), receipt(binding), artifact
        )["verdict"]
        == "uncertain"
    )
    os_contracts = pytest.importorskip("matrix_os.contracts")
    from matrix_os.finalize_v2 import assess

    os_contracts.validate("evidence-bundle-v2", proof)
    assert assess(binding, receipt(binding), artifact, proof, NOW) == "pass"
    corrupt = dict(artifact, text="corrupt")
    assert (
        assess(
            binding,
            receipt(binding),
            corrupt,
            reader.verify(binding, receipt(binding), corrupt),
            NOW,
        )
        == "fail"
    )
    observer.stopped.return_value = True
    cancelled = reader.verify(binding, receipt(binding), artifact)
    assert cancelled["status"] == "cancelled"
    assert assess(binding, receipt(binding), artifact, cancelled, NOW) == "uncertain"
    proof["step_evidence"][0]["checks"] = []
    with pytest.raises(ValueError):
        assess(binding, receipt(binding), artifact, proof, NOW)


def test_http_lifecycle_is_separate_from_verification(tmp_path, monkeypatch):
    key = "fixture-only"
    monkeypatch.setattr(lab, "TOKEN_SHA256", hashlib.sha256(key.encode()).hexdigest())
    monkeypatch.setattr(lab, "BASE_WORKDIR", tmp_path)
    monkeypatch.setattr(lab, "sessions", {})

    async def start(session_id, _req):
        session = lab.sessions[session_id]
        session.status = "running"
        session.tools = [{"name": "hello", "inputSchema": oracle.SCHEMA}]

    monkeypatch.setattr(lab, "_run_session", start)
    monkeypatch.setattr(
        lab, "_rpc", AsyncMock(return_value={"result": {"content": []}})
    )
    app = FastAPI()
    app.include_router(lab.router)
    with TestClient(app, headers={"Authorization": "Bearer " + key}) as client:
        result = client.post(
            "/mcp/sessions",
            json={"entity_id": "hello", "start_command": "python server.py"},
        )
        assert result.status_code == 200
        sid = result.json()["session_id"]
        url = "/mcp/sessions/" + sid
        try:
            assert client.get(url + "/tools").json()["tools"][0]["name"] == "hello"
            assert client.post(
                url + "/tools/call", json={"name": "hello", "arguments": {}}
            ).json() == {"content": []}
        finally:
            assert client.delete(url).json()["status"] == "deleted"
        assert not lab.sessions[sid].workdir.exists()
