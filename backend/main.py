"""CloudPilot's local control API."""

import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import db
from .config import load_settings
from .schemas import HealthResponse, Incident, IncidentList, IncidentReport, ServiceList


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    path = load_settings().db_path
    db.init_db(path)
    db.resolve_interrupted_jobs(path, job="investigation")
    application.state.db_path = path
    yield


app = FastAPI(title="CloudPilot", version="1", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_methods=["GET"],
)
router = APIRouter(prefix="/api/v1", responses={503: {"description": "Database unavailable"}})


@app.exception_handler(sqlite3.Error)
async def database_unavailable(request: Request, error: sqlite3.Error) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": "Database unavailable"})


@app.get("/health")
def health() -> HealthResponse:
    return HealthResponse(status="healthy")


@router.get("/services")
def services(request: Request) -> ServiceList:
    return ServiceList(items=db.list_service_statuses(request.app.state.db_path))


@router.get("/incidents")
def incidents(request: Request) -> IncidentList:
    return IncidentList(items=db.list_recent_incidents(request.app.state.db_path))


@router.get("/incidents/{id}", responses={404: {"description": "Incident not found"}})
def incident(id: str, request: Request) -> Incident:
    result = db.get_incident(request.app.state.db_path, id)
    if result is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return result


@router.get("/incidents/{id}/report", responses={404: {"description": "Incident not found"}})
def incident_report(id: str, request: Request) -> IncidentReport:
    report = db.get_incident_report(request.app.state.db_path, id)
    if report is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return report


app.include_router(router)
