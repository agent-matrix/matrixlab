"""Cross-repository acceptance with one call, a real local workflow and a private oracle."""

import asyncio
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@contextmanager
def _runtime(tmp_path):
    from matrix_os.adapters import HttpRuntime

    class Sequenced(HttpRuntime):
        def _headers(self):
            return {
                **super()._headers(),
                "X-Matrix-Event-ID": "receipt",
                "X-Matrix-Expected-Seq": "1",
            }

    with subprocess.Popen(
        [os.environ["MATRIX_RUNTIME_BRIDGE"], str(tmp_path)],
        text=True,
        stdout=subprocess.PIPE,
        stdin=subprocess.PIPE,
        env={"HOME": str(tmp_path), "TMPDIR": str(tmp_path)},
    ) as server:
        try:
            url, token = server.stdout.readline().strip().split()
            assert url.startswith("http://127.0.0.1:")
            yield Sequenced("runtime", url, token)
        finally:
            server.stdin.close()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()


def test_single_admission_independent_verification(tmp_path):
    if not os.getenv("MATRIX_RUNTIME_BRIDGE") or not os.getenv("MATRIX_HELLO_ROOT"):
        pytest.skip("see docs/hello-oracle.md for the pinned offline pilot")
    import matrix_os
    from app.hello_oracle import HelloOracle, SessionObserver
    from guardian.grant_binding import GrantAuthority
    from matrix_architect.authorized import CompileScope
    from matrix_hive_driver.driver.bound import BoundDriver, Lease
    from matrix_os.cognitive_kernel_v2 import CognitiveKernelV2
    from matrix_os.config import Config
    from matrix_os.maintenance_v2 import MaintenanceCoordinator
    from matrix_os.util import digest
    from src.core.reservations import Reservation

    fixture = (
        Path(matrix_os.__file__).resolve().parents[1] / "tests/fixtures/hello.json"
    )
    plan = json.loads(fixture.read_text())["plan-ir-v2"]
    guard = GrantAuthority(
        tmp_path / "guardian.db",
        "tenant",
        "work",
        "test",
        Mock(return_value=False),
        Mock(return_value=True),
    )
    paused = guard.evaluate(plan)
    assert paused["decision"] == "require_human_approval"
    grant = guard.approve(paused["grant_id"], plan, reviewer="fixture-operator")
    budget = Reservation(tmp_path / "treasury.db", "tenant", "work", "logical", "one")
    records = []
    scope = CompileScope(
        "tenant", "work", "test", grant["grant_id"], guard.inspect, records.append
    )
    leases = {}
    stops = set()
    observation = tmp_path / "independent.db"
    observer = SessionObserver(
        observation, Path(os.environ["MATRIX_HELLO_ROOT"]), stopped=stops.__contains__
    )
    calls = []

    def execute(job, task, mapped):
        assert (
            len(mapped["nodes"]) == 1 and mapped["nodes"][0]["tool"] == "mcp.hello.read"
        )
        report = asyncio.run(observer.capture(job, task))
        calls.append(report["tool_calls"])
        return report

    def verify(task, graph):
        assert scope.verify(plan, graph, records[0]) == task["graph_digest"]
        return guard.authorize(task, budget=budget.inspect()["grant"])

    def authorize(task):
        assert verify(task, run.work_graph) == budget.check(task)
        leases[task["run_id"]] = Lease(
            task, grant, run.budget_grant, verify, budget.claim
        )
        return digest(task)

    def driver():
        return BoundDriver(
            tmp_path / "hive.db",
            tenant="tenant",
            workspace="work",
            identity="fixture-driver",
            resolve=leases.__getitem__,
            execute=execute,
            stop=stops.add,
        )

    def coordinator():
        return MaintenanceCoordinator(
            kernel,
            tmp_path / "os.db",
            tenant_id="tenant",
            workspace_id="work",
            verifier=HelloOracle(observation, stopped=stops.__contains__),
            authorize=authorize,
        )

    with _runtime(tmp_path) as runtime:
        kernel = CognitiveKernelV2(
            Config(),
            context=Mock(),
            ai=Mock(plan=Mock(return_value=plan)),
            guardian=Mock(
                evaluate=Mock(return_value=grant), reasons=Mock(return_value=[])
            ),
            treasury=budget,
            architect=scope,
            runtime=runtime,
            executor=driver(),
        )
        run = kernel.prepare(plan["goal"])
        budget.attach(run.run_id)
        submitted = coordinator().submit(run)
        job = submitted["receipt"]["run_id"]
        workflow = submitted["workflow_id"]
        assert len({workflow, job, run.run_id}) == 3
        runtime.transition(
            workflow,
            "running",
            event_type="hive_submitted",
            checkpoint=job,
            payload={"hive_run_id": job},
        )

    with _runtime(tmp_path) as runtime:
        kernel.runtime = runtime
        kernel.executor = driver()
        assert runtime.get("/v1/workflows/" + workflow)["checkpoint"] == job
        assert (
            kernel.executor.lookup(submitted["binding"]["effect_key"])
            == submitted["receipt"]
        )
        for _ in range(2):
            finished = coordinator().resume(run.run_id)
            assert (
                finished["stage"] == "completed"
                and finished["result"]["verdict"] == "pass"
            )
            assert finished["result"]["settlement"] == budget.settle(
                submitted["binding"],
                tool_calls=kernel.executor.status(job)["tool_calls"],
                tokens=0,
            )
        assert not coordinator().calibration_status(run.run_id)["publication_eligible"]
        assert calls == [1]
