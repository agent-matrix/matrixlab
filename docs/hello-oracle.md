# Verify one isolated hello exchange

MatrixLab's web page and catalog testability classifier remain unchanged. The new offline adapter has no HTTP registration. Its input is one already admitted hello task. A separate observer owns the stdio pipes, so verification spends no second tool allowance.

## Trust boundary

1. A trusted operator supplies the pinned checkout and a private SQLite file to `SessionObserver`. Keep its write capability away from the driver and the MCP subprocess. Call `capture(job_id, task)` only after admission. The observer records the effect before opening the session. A lost observation requires reconciliation.
2. The observer requires a matching source digest, SDK, dependency version, protocol, server identity, tool name and schema. It starts the pinned source in a fresh user and network namespace with no inherited secrets. It closes the stream, reaps the process and discards the directory. There is no host fallback.
3. Give OS a separate `HelloOracle` with read access to that ledger and a trusted cancellation check. It compares the independently observed reply to the fixed greeting, the receipt, the task binding and the returned artifact. No API accepts evidence from a worker. A wrong text with a clean exit fails. Missing, stale, unbound or interrupted observations cannot pass.
4. The integration uses separate Python ports and a read-only database connection in one trusted test process. Production separation of principals and storage permissions is an operator responsibility. Do not expose this fixture adapter as a public executor.
5. The result is calibration only. Publication and ranking remain disabled. Remove the fixture ports on rollback, preserve the journal for review and withdraw affected evidence.

## Offline review

Use Linux with unprivileged user and network namespaces and Python 3.12. Install `mcp==1.12.4`, `pydantic==2.13.5`, FastAPI, httpx, jsonschema, PyYAML and pytest in a dedicated environment. Use the existing web application dependencies for its broader tests.

| Component | Revision |
|---|---|
| Matrix OS | `02880eb2e4d20caffa37be8c1275608104854a6e` |
| hello-mcp | `28c4056f5d7e9f6f38e5289cdd933419ce76cd00` |
| Guardian | `7345e317f0fe24b870d1835492fd34cfef824eb5` |
| Treasury | `d01e54453076052d29fd9416231919da4f777714` |
| Architect | `f2af1a52f6fe87e6a9c455f6cf09a9e5f151b4d2` |
| Runtime | `e649ed4645247ca2d96be21a0bd1640583626a16` |
| Hive driver | `1a2818bfe16b7176f7265a109d285ded2dae273a` |

Set `MATRIX_HELLO_ROOT` to the hello checkout and include the OS root on `PYTHONPATH`. Run `python -m pytest -q hf/tests/test_lm_independent_check.py`. The HTTP lifecycle test uses an in-process session double and always deletes its session. The stdio cases use the actual pinned subprocess and inject errors at the observer boundary.

For the joint case, build the [loopback test bridge](https://github.com/agent-matrix/matrix-hive-driver/blob/1a2818bfe16b7176f7265a109d285ded2dae273a/docs/hello-dispatch.md) and set `MATRIX_RUNTIME_BRIDGE` to that binary. Include the Guardian and Hive driver source directories and the Architect and Treasury checkout roots on `PYTHONPATH`. Set `NO_PROXY=127.0.0.1,localhost`. Run `python -m pytest -q hf/tests/test_lm_pilot.py`. The test uses a fixed synthetic plan, operator admission and simulated attestation, a real stdio invocation, two fresh Runtime processes and one settlement. A skip is not integration evidence.

## Opt-in loopback routes

`hf/app/hello_routes.py` serves the observer and the oracle when `MATRIXLAB_HELLO_PILOT=1`. Set `MATRIX_HELLO_ROOT`, `MATRIXLAB_HELLO_DB` and `MATRIXLAB_HELLO_STOP_FILE` too. Callers need `MATRIX_LAB_KEY` and must connect from loopback, so a public Space cannot serve these routes.

- `GET /hello/isolation` starts a throwaway process in the same namespaces and reports whether the network was blocked.
- `POST /hello/observe` makes the one admitted call. A replay returns 409.
- `POST /hello/verify` judges the private record. It compares the caller's artifact and never accepts a worker's verdict.

The observer and the oracle share one process here, so they are separate from the worker but not from each other. Results stay calibration only. Run just these routes with `uvicorn app.hello_app:app --host 127.0.0.1`.
