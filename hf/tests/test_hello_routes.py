"""The opt-in hello pilot routes: off by default, keyed, loopback only, one call."""
import asyncio
import hashlib
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import hello_oracle as oracle
from app import hello_routes
from app import mcp_sandbox as lab

KEY = "k" * 32
AUTH = {"Authorization": f"Bearer {KEY}"}
HELLO = os.environ.get("MATRIX_HELLO_ROOT")


def task():
    now = datetime.now(timezone.utc)
    return {
        "run_id": "run", "plan_id": "plan", "step_id": "step", "task_id": "step",
        "plan_digest": "plan-digest", "tenant_id": "tenant", "workspace_id": "work",
        "worker": "driver", "effect_key": oracle._digest(["tenant", "work", "run", "step"]),
        "issued_at": now.isoformat(), "deadline": (now + timedelta(seconds=25)).isoformat(),
        "type": "matrix.task.v1", "target_ref": "fixture://hello/stdio",
        "revision": oracle.REVISION, "transport": "stdio", "tool": "hello", "arguments": {},
        "capability": "mcp.hello.read", "verifier": oracle.IDENTITY, "sandbox_required": True,
        "max_tool_calls": 1, "max_tokens": 0, "max_mxu": 1,
    }


def client_for(tmp_path, monkeypatch, host="127.0.0.1", root=None):
    monkeypatch.setattr(lab, "TOKEN_SHA256", hashlib.sha256(KEY.encode()).hexdigest())
    configured = hello_routes.settings({
        "MATRIXLAB_HELLO_PILOT": "1", "MATRIX_HELLO_ROOT": str(root or tmp_path),
        "MATRIXLAB_HELLO_DB": str(tmp_path / "observations.db"),
        "MATRIXLAB_HELLO_STOP_FILE": str(tmp_path / "STOP")})
    app = FastAPI()
    app.include_router(hello_routes.build(configured))
    return TestClient(app, client=(host, 50000))


def test_off_by_default_and_settings_fail_loudly():
    assert hello_routes.settings({}) is None
    assert hello_routes.settings({"MATRIXLAB_HELLO_PILOT": "yes"}) is None
    with pytest.raises(RuntimeError):
        hello_routes.settings({"MATRIXLAB_HELLO_PILOT": "1"})


def test_requires_key_and_loopback(tmp_path, monkeypatch):
    client = client_for(tmp_path, monkeypatch)
    body = {"job": "job", "task": task()}
    assert client.post("/hello/observe", json=body).status_code == 401
    wrong = {"Authorization": "Bearer " + "x" * 32}
    assert client.post("/hello/observe", json=body, headers=wrong).status_code == 401
    assert client.get("/hello/isolation").status_code == 401
    remote = client_for(tmp_path, monkeypatch, host="10.0.0.9")
    assert remote.post("/hello/observe", json=body, headers=AUTH).status_code == 401
    assert remote.get("/hello/isolation", headers=AUTH).status_code == 401


def test_refuses_anything_outside_the_profile(tmp_path, monkeypatch):
    client = client_for(tmp_path, monkeypatch)
    other = dict(task(), tool="shell")
    assert client.post("/hello/observe", json={"job": "job", "task": other},
                       headers=AUTH).status_code == 403
    late = dict(task(), deadline=(datetime.now(timezone.utc) + timedelta(seconds=90)).isoformat())
    assert client.post("/hello/observe", json={"job": "job", "task": late},
                       headers=AUTH).status_code == 403
    # Nothing was observed, so nothing can be verified as a pass.
    binding = task()
    body = {"task": binding, "receipt": {"run_id": "job", "binding_digest": oracle._digest(binding)},
            "artifact": {"ref": oracle.REF, "text": oracle.TEXT}}
    proof = client.post("/hello/verify", json=body, headers=AUTH).json()
    assert proof["verdict"] == "uncertain"


def test_isolation_probe_reports_a_blocked_network():
    report = asyncio.run(hello_routes.isolation())
    assert report["revision"] == oracle.REVISION
    if report["probe"] == "failed":
        pytest.skip("user and network namespaces are unavailable here")
    assert (report["network"], report["probe"]) == ("none", "blocked")


@pytest.mark.skipif(not HELLO, reason="MATRIX_HELLO_ROOT is not set")
def test_observe_once_then_verify_from_the_private_record(tmp_path, monkeypatch):
    client = client_for(tmp_path, monkeypatch, root=Path(HELLO))
    binding = task()
    receipt = client.post("/hello/observe", json={"job": "job", "task": binding},
                          headers=AUTH).json()
    assert (receipt["status"], receipt["tool_calls"], receipt["tokens"]) == ("completed", 1, 0)
    artifact = receipt["artifacts"][0]
    assert artifact == {"ref": oracle.REF, "digest": oracle._digest(oracle.TEXT),
                        "text": oracle.TEXT}
    # A replay is refused instead of calling the tool again.
    assert client.post("/hello/observe", json={"job": "job", "task": binding},
                       headers=AUTH).status_code == 409
    slim = {"run_id": receipt["run_id"], "binding_digest": receipt["binding_digest"]}
    proof = client.post("/hello/verify", json={"task": binding, "receipt": slim,
                                               "artifact": artifact}, headers=AUTH).json()
    assert (proof["status"], proof["verdict"]) == ("passed", "pass")
    assert proof["provenance"]["publication_eligible"] is False
    assert proof["independent_reviews"] == [{"reviewer": oracle.IDENTITY, "verdict": "pass"}]
    # A worker that claims another text does not get a pass.
    forged = dict(artifact, text="Hello, forged World!")
    bad = client.post("/hello/verify", json={"task": binding, "receipt": slim,
                                             "artifact": forged}, headers=AUTH).json()
    assert bad["verdict"] != "pass"
    # The stop file turns later verification into a cancellation.
    (tmp_path / "STOP").write_text("stop")
    stopped = client.post("/hello/verify", json={"task": binding, "receipt": slim,
                                                 "artifact": artifact}, headers=AUTH).json()
    assert stopped["status"] == "cancelled"
