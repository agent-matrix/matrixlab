"""Minimal service for the hello pilot only: `uvicorn app.hello_app:app --host 127.0.0.1`."""
from fastapi import FastAPI

from . import hello_routes

app = FastAPI(title="MatrixLab hello pilot")
if hello_routes.router is not None:
    app.include_router(hello_routes.router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "pilot": hello_routes.router is not None}
