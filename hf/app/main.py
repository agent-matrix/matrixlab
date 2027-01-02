"""MatrixLab HF Space microservice for remote repo testing/debugging."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.sandbox import run_verification
from app import hello_routes
from app.ask import router as ask_router
from app.cli_session import router as cli_router
from app.mcp_sandbox import is_trusted, require_token, router as mcp_sandbox_router
from app.shell import router as shell_router
from app.repo_sandbox import find as find_repo_run, router as repo_router

app = FastAPI(title="MatrixLab HF Backend", version="1.2.0")
app.include_router(mcp_sandbox_router)
app.include_router(cli_router)
app.include_router(ask_router)
app.include_router(repo_router)
app.include_router(shell_router)
if hello_routes.router is not None:  # Off unless MATRIXLAB_HELLO_PILOT=1
    app.include_router(hello_routes.router)

BASE_DIR = Path(__file__).resolve().parent
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


@app.middleware("http")
async def always_current(request, call_next):
    """Browsers must ask whether a page or script changed, or they keep showing an old console after an update."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers.setdefault("Cache-Control", "no-cache")
    return response
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

# In-memory run store (zip verification)
runs: dict[str, dict] = {}

@app.get("/health")
async def health():
    return {"status": "ok", "service": "matrixlab", "version": "1.3.0"}


@app.get("/api/version")
async def api_version():
    """Report the REAL installed matrix-cli / matrix-python-sdk versions so the
    console header reflects what is actually deployed. Dependencies are unpinned
    (see requirements.txt), so this always shows the latest installed."""
    import importlib.metadata as _md
    import sys as _sys

    def _v(dist: str) -> str:
        try:
            return _md.version(dist)
        except Exception:
            return "unknown"

    return {
        "matrix_cli": _v("matrix-cli"),
        "matrix_sdk": _v("matrix-python-sdk"),
        "python": f"{_sys.version_info.major}.{_sys.version_info.minor}",
    }


# Existing ZIP verification UI/API --------------------------------------------

SPACE_INDEX = BASE_DIR / "static" / "space" / "index.html"


@app.get("/", response_class=HTMLResponse)
async def home():
    """MatrixLab Space — Matrix CLI Console + sandbox-enable button."""
    return FileResponse(str(SPACE_INDEX), media_type="text/html")


@app.get("/verify", response_class=HTMLResponse)
async def verify_home(request: Request):
    """Legacy ZIP-verification UI (moved from /)."""
    recent = sorted(runs.values(), key=lambda r: r.get("created", ""), reverse=True)[:20]
    return templates.TemplateResponse(
        request=request,
        name="home.html",
        context={"request": request, "runs": recent},
    )


@app.post("/upload", response_class=HTMLResponse)
async def upload(request: Request, file: UploadFile = File(...), authorization: str | None = Header(default=None)):
    if not file.filename or not file.filename.endswith(".zip"):
        return templates.TemplateResponse(
            request=request,
            name="home.html",
            context={"request": request, "runs": list(runs.values())[:20], "error": "Please upload a .zip file."},
        )

    zip_bytes = await file.read()
    if len(zip_bytes) > 50 * 1024 * 1024:
        return templates.TemplateResponse(
            request=request,
            name="home.html",
            context={"request": request, "runs": list(runs.values())[:20], "error": "File too large. Maximum 50MB."},
        )

    run_id = str(uuid.uuid4())[:8]
    result = run_verification(zip_bytes, run_tests=is_trusted(authorization))

    run_data = {
        "id": run_id,
        "filename": file.filename,
        "status": result.status,
        "language": result.detected_language,
        "framework": result.detected_framework,
        "files_count": result.files_count,
        "steps": [{"name": s.name, "status": s.status, "message": s.message, "logs": s.logs} for s in result.steps],
        "summary": result.summary,
        "created": datetime.now(timezone.utc).isoformat(),
    }
    runs[run_id] = run_data

    return templates.TemplateResponse(request=request, name="result.html", context={"request": request, "run": run_data})


@app.post("/runs")
async def api_create_run(file: UploadFile = File(...), authorization: str | None = Header(default=None)):
    zip_bytes = await file.read()
    if len(zip_bytes) > 50 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File too large. Maximum 50MB.")

    run_id = str(uuid.uuid4())[:8]
    result = run_verification(zip_bytes, run_tests=is_trusted(authorization))

    run_data = {
        "id": run_id,
        "filename": file.filename or "project.zip",
        "status": result.status,
        "language": result.detected_language,
        "framework": result.detected_framework,
        "files_count": result.files_count,
        "steps": [{"name": s.name, "status": s.status, "message": s.message, "logs": s.logs} for s in result.steps],
        "summary": result.summary,
        "created": datetime.now(timezone.utc).isoformat(),
    }
    runs[run_id] = run_data
    return run_data


@app.get("/runs")
async def api_list_runs(authorization: str | None = Header(default=None)):
    require_token(authorization)
    recent = sorted(runs.values(), key=lambda r: r.get("created", ""), reverse=True)[:50]
    return {"runs": recent, "total": len(runs)}


@app.get("/runs/{run_id}")
async def api_get_run(run_id: str, authorization: str | None = Header(default=None)):
    repo_run = find_repo_run(run_id, authorization)
    if repo_run:
        return repo_run
    if run_id not in runs:
        raise HTTPException(status_code=404, detail="Run not found")
    return runs[run_id]
