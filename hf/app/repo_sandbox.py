"""The real sandbox for Agent-Matrix systems: test a repository or a patch.

Same requests and answers as docs/contracts/sandbox-api.md. The token is always
needed, because this runs the repository's own code. Each run has its own
temporary folder and a clean environment, and is stopped at its time limit.
Runs share one container, so this is not a place for hostile code or secrets.

A run that could not take place is "error", never "passed".
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from app.mcp_sandbox import require_token

router = APIRouter(tags=["repository sandbox"])

MAX_SECONDS = 900
MAX_PARALLEL = 2
MAX_WAITING = 10
KEEP_RUNS = 50
MAX_OUTPUT = 200_000
REPOSITORY = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/?$")
BRANCH = re.compile(r"^(?!-)(?!.*\.\.)[\w./-]{1,200}$")
PROFILES = {
    "python-repair": ["python -m pip install -q -e . pytest", "python -m pytest -q"],
    "node-repair": ["npm ci", "npm test"],
    "ci-repair": ["python -m pip install -q ruff", "ruff check .", "ruff format --check ."],
    "docs-repair": ["python -m pip install -q mkdocs mkdocs-material", "mkdocs build --strict"],
}

_runs: OrderedDict[str, dict] = OrderedDict()
_slots = threading.Semaphore(MAX_PARALLEL)


class RepoRun(BaseModel):
    repo_url: str
    branch: str = "main"
    profile: str = "python-repair"
    commands: list[str] | None = Field(default=None, max_length=20)
    command: str | None = Field(default=None, max_length=4000)
    setup_script: str | None = Field(default=None, max_length=8000)
    timeout_seconds: int = Field(default=600, ge=10, le=MAX_SECONDS)
    background: bool = False  # answer at once; read the result with GET /runs/{run_id}


class PatchRun(RepoRun):
    patch: str = Field(min_length=1, max_length=2_000_000)


class _Failed(Exception):
    pass


def _step(command: str | list[str], folder: Path, env: dict, deadline: float, stdin: str | None = None) -> tuple[int, str, str]:
    left = deadline - time.monotonic()
    if left <= 0:
        return 124, "", "The time limit was reached."
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        process = subprocess.Popen(
            command if isinstance(command, list) else ["bash", "-c", command], cwd=folder, env=env,
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            stdout=out, stderr=err, start_new_session=True)
        late = False
        try:
            process.communicate(stdin.encode() if stdin is not None else None, timeout=left)
        except subprocess.TimeoutExpired:
            late = True
        try:
            os.killpg(process.pid, signal.SIGKILL)  # also anything left in the background
        except ProcessLookupError:
            pass
        process.wait()

        def tail(stream) -> str:
            size = stream.seek(0, 2)
            stream.seek(max(0, size - MAX_OUTPUT))
            return stream.read().decode("utf-8", "replace")
        text, errors = tail(out), tail(err)
    return (124, text, errors + "\nThe time limit was reached.") if late else (process.returncode, text, errors)


def _carry_out(run: dict, request: RepoRun, commands: list[str], patch: str | None) -> None:
    with _slots:
        run["status"], started = "running", time.monotonic()
        deadline = started + request.timeout_seconds
        base = Path(tempfile.mkdtemp(prefix="repo-run-"))
        out, err, code, status = [], [], 1, "error"
        try:
            home, code_folder = base / "home", base / "code"
            home.mkdir()
            env = {"PATH": f"{base}/venv/bin:/usr/local/bin:/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home),
                   "LANG": "C.UTF-8", "CI": "true", "GIT_TERMINAL_PROMPT": "0", "VIRTUAL_ENV": f"{base}/venv"}
            for name in ("HTTPS_PROXY", "SSL_CERT_FILE", "PIP_CERT", "GIT_SSL_CAINFO", "NODE_EXTRA_CA_CERTS"):
                if os.environ.get(name):
                    env[name] = os.environ[name]

            def prepare(what, command, folder, text=None):
                result, _, errors = _step(command, folder, env, deadline, text)
                if result:
                    raise _Failed(f"{what}\n{errors[-2000:]}")
            prepare("The repository or branch could not be downloaded.",
                    ["git", "clone", "-q", "--depth", "1", "--branch", request.branch, request.repo_url, str(code_folder)], base)
            if patch:
                prepare("The patch does not apply, so nothing was run.", ["git", "apply", "--whitespace=nowarn", "-"], code_folder, patch)
            prepare("Python could not be prepared.", ["/usr/local/bin/python3", "-m", "venv", str(base / "venv")]
                    if Path("/usr/local/bin/python3").exists() else ["python3", "-m", "venv", str(base / "venv")], base)
            for command in commands:
                code, text, errors = _step(command, code_folder, env, deadline)
                out.append(f"$ {command}\n{text}")
                err.append(errors)
                if code:
                    break
            status = "passed" if code == 0 else "failed"
        except _Failed as problem:
            err.append(str(problem))
        except Exception as problem:  # a run must always end with an answer
            err.append(f"The sandbox could not finish this run: {type(problem).__name__}")
        finally:
            shutil.rmtree(base, ignore_errors=True)
        run.update(status=status, exit_code=code, stdout="\n".join(out)[-MAX_OUTPUT:],
                   stderr="\n".join(e for e in err if e)[-MAX_OUTPUT:],
                   duration_ms=int((time.monotonic() - started) * 1000))


def _start(request: RepoRun, patch: str | None = None) -> dict:
    if not REPOSITORY.match(request.repo_url):
        raise HTTPException(400, "repo_url must be https://github.com/<owner>/<repository>")
    if not BRANCH.match(request.branch):
        raise HTTPException(400, "branch is not a valid branch name")
    commands = request.commands or ([request.command] if request.command else PROFILES.get(request.profile))
    if not commands:
        raise HTTPException(404, f"Unknown profile. Use one of: {', '.join(PROFILES)}, or send commands.")
    if request.setup_script:
        commands = [request.setup_script, *commands]
    if sum(r["status"] in ("waiting", "running") for r in _runs.values()) >= MAX_WAITING:
        raise HTTPException(429, "The sandbox is busy. Please try again in a few minutes.")
    run = {"run_id": "run_" + uuid.uuid4().hex, "status": "waiting", "exit_code": None, "stdout": "", "stderr": "",
           "duration_ms": 0, "artifacts": []}
    if patch:
        run["patched_files"] = list(dict.fromkeys(
            name for name in re.findall(r"(?m)^\+\+\+ (?:b/)?(.+?)\s*$", patch) if name != "/dev/null"))
    _runs[run["run_id"]] = run
    for old in [k for k, r in _runs.items() if r["status"] not in ("waiting", "running")][:max(0, len(_runs) - KEEP_RUNS)]:
        del _runs[old]
    if request.background:
        threading.Thread(target=_carry_out, args=(run, request, commands, patch), daemon=True).start()
    else:
        _carry_out(run, request, commands, patch)
    return run


@router.post("/repo/run")
def repo_run(body: RepoRun, authorization: str | None = Header(default=None)) -> dict:
    require_token(authorization)
    return _start(body)


@router.post("/repo/validate-patch")
def validate_patch(body: PatchRun, authorization: str | None = Header(default=None)) -> dict:
    require_token(authorization)
    return _start(body, body.patch)


@router.get("/capabilities")
def capabilities() -> dict:
    return {"service": "matrixlab", "profiles": sorted(PROFILES), "max_timeout_seconds": MAX_SECONDS}


@router.get("/runs/{run_id}/logs")
def logs(run_id: str, authorization: str | None = Header(default=None)) -> dict:
    require_token(authorization)
    if run_id not in _runs:
        raise HTTPException(404, "Unknown run")
    return {"stdout": _runs[run_id]["stdout"], "stderr": _runs[run_id]["stderr"]}


def find(run_id: str, authorization: str | None) -> dict | None:
    """A repository run, for GET /runs/{run_id}, which uploads use too."""
    if run_id not in _runs:
        return None
    require_token(authorization)
    return _runs[run_id]
